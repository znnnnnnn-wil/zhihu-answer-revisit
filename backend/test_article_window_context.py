import unittest

from backend import article_check, test_checks


class ArticleWindowContextTests(unittest.TestCase):
    def test_check_uses_neighboring_text_without_adding_neighboring_quotes(self):
        quote = "start = time.clock()"
        suspect = {"quote": quote, "question": "Python time.clock removal"}
        boundary_context = "\n\n以下示例适用于 Python 3.7\nimport time\n\n"
        first_window = "🐍 现在的写法\n" + "a" * 18_000 + "\n" + quote + boundary_context
        second_window = quote + "\n" + "b" * 16_000
        body = first_window + second_window
        scan_inputs = []
        review_inputs = []

        def respond(_base, _key, _model, _prompt, data, **_kwargs):
            if "candidates" not in data:
                scan_inputs.append(data)
                return {"isTutorial": True, "suspects": [suspect]}

            review_inputs.append(data)
            findings = []
            for candidate in data["candidates"]:
                if candidate["before"].endswith(boundary_context):
                    continue
                findings.append({
                    "candidate": candidate["candidate"], "needsUpdate": True,
                    "sourceId": candidate["sources"][0]["id"],
                    "summary": "time.clock() 已移除", "affectedVersions": "Python 3.8+",
                    "suggestion": "改用 time.perf_counter()",
                })
            return {"findings": findings, "insufficientEvidence": False}

        checks = test_checks.CheckTests()
        self.addCleanup(checks.doCleanups)
        checks.setUp()
        checks.classify.side_effect = respond
        state = checks.start({**test_checks.payload(0, automatic=False), "text": body})

        self.assertEqual((state["phase"], state["checked"], state["total"]), ("completed", 2, 2))
        self.assertFalse(state["incomplete"])
        self.assertFalse(state["insufficientEvidence"])
        self.assertEqual(state["unlocatedCandidates"], 0)
        self.assertEqual([item["offset"] for item in state["findings"]],
                         [len(first_window[:first_window.index(quote)].encode("utf-16-le")) // 2])
        self.assertEqual([item["text"] for item in scan_inputs], [first_window, second_window])
        self.assertEqual(scan_inputs[0]["followingContext"], second_window[:article_check.ARTICLE_CONTEXT])
        self.assertEqual(scan_inputs[1]["articleOpening"], body[:article_check.ARTICLE_CONTEXT])
        self.assertEqual(scan_inputs[1]["previousContext"], first_window[-article_check.ARTICLE_CONTEXT:])
        self.assertNotIn("followingContext", scan_inputs[1])
        self.assertEqual([len(item["candidates"]) for item in review_inputs], [1, 1])
        self.assertEqual(review_inputs[1]["previousContext"], scan_inputs[1]["previousContext"])
        self.assertTrue(review_inputs[1]["candidates"][0]["before"].endswith(boundary_context))
        self.assertEqual(review_inputs[1]["candidates"][0]["position"], 0)
        self.assertTrue(review_inputs[0]["candidates"][0]["after"].startswith(boundary_context + quote))
