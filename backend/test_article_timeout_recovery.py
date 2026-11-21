import unittest
from unittest.mock import patch

from backend import article_check, llm, test_checks
from backend.evidence import Evidence


class ArticleTimeoutRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.checks = test_checks.CheckTests()
        self.addCleanup(self.checks.doCleanups)
        self.checks.setUp()
        self.checks.search.return_value = [Evidence(
            url="https://example.org/release", excerpt="The legacy methods were removed in 2.0."
        )]
        env = patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": "fixture"})
        env.start()
        self.addCleanup(env.stop)

    @staticmethod
    def reviewed(rows):
        return {"findings": [{
            "candidate": row["candidate"], "needsUpdate": True, "sourceId": row["sources"][0]["id"],
            "summary": "方法已移除", "affectedVersions": "2.0+", "suggestion": "使用新方法",
        } for row in rows], "insufficientEvidence": False}

    def test_scan_timeout_splits_at_heading_and_retry_skips_completed_half(self):
        before, after = "legacy.before()", "legacy.after()"
        first = "🐍 Legacy tutorial\n\n" + "a" * 14_500 + f"\n\n{before}\n\n"
        second = f"54. Exercise\n\n{after}\n\n" + "b" * 15_000
        body = first + second
        scans = []
        review_context = []

        def respond(_base, _key, _name, _prompt, data, **options):
            if "candidates" in data:
                self.assertNotIn("enable_thinking", options)
                review_context.append(data.get("previousContext"))
                return self.reviewed(data["candidates"])
            window = data["text"]
            scans.append(window)
            if window == body or (window == second and scans.count(second) == 1):
                raise TimeoutError("scan timeout")
            quote = before if window == first else after
            return {"isTutorial": True, "suspects": [{"quote": quote, "question": "legacy removal"}]}

        self.checks.classify.side_effect = respond
        payload = {**test_checks.payload(0), "text": body}
        with patch.dict(llm.os.environ, {
            "ZHIHU_LLM_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "ZHIHU_LLM_MODEL": "deepseek-v4.1-flash",
        }):
            partial = self.checks.start(payload, "a" * 32)
            final = self.checks.start(payload, "a" * 32)

        self.assertEqual(scans, [body, first, second, second])
        self.assertEqual((partial["phase"], partial["checked"], partial["total"]), ("completed", 1, 2))
        self.assertTrue(partial["incomplete"])
        self.assertEqual(partial["retryableWindows"], 1)
        self.assertIn("初筛超时", partial["message"])
        self.assertEqual((final["phase"], final["checked"], final["total"]), ("completed", 2, 2))
        self.assertFalse(final["incomplete"])
        self.assertEqual(final["retryableWindows"], 0)
        self.assertEqual(final["findings"][0], partial["findings"][0])
        self.assertEqual([item["offset"] for item in final["findings"]],
                         [len(body[:body.index(quote)].encode("utf-16-le")) // 2 for quote in (before, after)])
        self.assertEqual(review_context, [None, first[-article_check.ARTICLE_CONTEXT:]])

    def test_scan_limit_retries_both_halves_without_changing_short_scan(self):
        first = "Legacy tutorial\n\n" + "a" * 14_500 + "\n\n"
        second = "54. Exercise\n\n" + "b" * 15_000
        scans = []

        def respond(_base, _key, _name, _prompt, data, **options):
            self.assertNotIn("enable_thinking", options)
            text = data["text"]
            scans.append(text)
            suspects = [{"quote": "Legacy tutorial", "question": "legacy"}] * article_check.SCAN_LIMIT
            return {"isTutorial": True, "suspects": suspects if text == first + second else []}

        self.checks.classify.side_effect = respond
        result = self.checks.start({**test_checks.payload(0, automatic=False), "text": first + second})
        short = self.checks.start({**test_checks.payload(0, automatic=False), "text": "Short example"})
        self.assertEqual(scans, [first + second, first, second, "Short example"])
        self.assertEqual((result["phase"], result["checked"], result["total"]), ("completed", 2, 2))
        self.assertFalse(result["incomplete"])
        self.assertEqual((short["checked"], short["total"]), (1, 1))

    def test_long_review_continues_after_batch_timeout_and_preserves_later_findings(self):
        quotes = [f"legacy.method_{index}()" for index in range(8)]
        body = "Legacy tutorial\n\n" + "a" * 25_000 + "\n\n" + "\n\n".join(quotes)
        batches = []

        def respond(_base, _key, _name, _prompt, data, **options):
            if "candidates" not in data:
                return {"isTutorial": True, "suspects": [{"quote": quote, "question": "legacy removal"}
                                                          for quote in quotes]}
            self.assertNotIn("text", data)
            self.assertTrue(data["articleOpening"].startswith("Legacy tutorial"))
            rows = data["candidates"]
            batches.append([row["quote"] for row in rows])
            if len(batches) == 1:
                raise TimeoutError("review timeout")
            return self.reviewed(rows)

        self.checks.classify.side_effect = respond
        state = self.checks.start({**test_checks.payload(0, automatic=False), "text": body})
        self.assertEqual(batches, [quotes[:4], quotes[4:]])
        self.assertIn("复核超时", state["message"])
        self.assertTrue(state["incomplete"])
        self.assertEqual([item["quote"] for item in state["findings"]], quotes[4:])
