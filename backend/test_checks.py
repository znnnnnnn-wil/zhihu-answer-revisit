from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Event
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import article_check, checks, llm, workflow
from backend.analysis import AnalysisResponse, Finding, analyze_segments
from backend.evidence import Evidence
from backend.grounding import EvidenceRecord, make_record
from backend.main import create_app


def payload(count=1, text="print(1)", **changes):
    return {"sourceUrl": "https://zhuanlan.zhihu.com/p/123", "title": "安装教程",
            "segments": [{"id": str(index), "text": text} for index in range(count)], **changes}


def finding(segment_id):
    return Finding(segmentId=segment_id, quote="print(1)", summary="版本变化", affectedVersions="2+",
                   suggestion="使用新版接口", evidenceUrl="https://docs.python.org/3/")


class CheckTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(llm.os.environ, {
            "ZHIHU_LLM_BASE_URL": "https://model.test", "ZHIHU_LLM_API_KEY": "fixture", "ZHIHU_LLM_MODEL": "fixture"}))
        self.classify = stack.enter_context(patch.object(llm, "complete_json", return_value={"isTutorial": True}))
        self.analyze = stack.enter_context(patch.object(workflow, "analyze_segments", return_value=AnalysisResponse(message="覆盖说明")))
        self.research = stack.enter_context(patch.object(workflow, "ResearchAgent")).return_value
        self.research.collect.side_effect = lambda _segments, seeds, **_context: seeds
        self.directory = stack.enter_context(tempfile.TemporaryDirectory())
        self.app = create_app(Path(self.directory) / "checks.sqlite3")
        self.client = stack.enter_context(TestClient(self.app))
        self.manager = self.app.state.check_manager
        stack.enter_context(patch.object(self.manager._executor, "submit", side_effect=lambda fn, *args: fn(*args)))

    def start(self, data, owner=None):
        headers = {"X-Revisit-Owner": owner} if owner else {}
        response = self.client.post("/api/checks", json=data, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("no-store", response.headers["cache-control"])
        return response.json()

    def start_text(self, data):
        from time import monotonic, sleep

        with ThreadPoolExecutor(max_workers=1) as executor, patch.object(self.manager, "_executor", executor):
            state = self.start(data)
            deadline = monotonic() + 3
            while state["phase"] not in checks.FINISHED and monotonic() < deadline:
                sleep(0.005)
                state = self.client.get("/api/checks/" + state["id"]).json()
            self.assertIn(state["phase"], checks.FINISHED)
            return state

    def test_open_sources_review_model_and_utf16_location(self):
        quote = "driver.find_element_by_id('submit')"
        body = "🐍 Selenium 安装教程\n\n" + quote + "\n\nresult_list.append(combined)"
        source = Evidence(url="https://www.selenium.dev/releases/4.3", excerpt="Older locator methods were removed.")
        search = patch.object(article_check, "search_one", return_value=[source])
        fetch = patch.object(article_check, "fetch_reference", return_value=None)
        self.search = search.start()
        self.fetch = fetch.start()
        self.addCleanup(search.stop)
        self.addCleanup(fetch.stop)
        verdict = {"candidate": 0, "sourceId": make_record(source, "search").id,
                   "summary": "旧元素定位方法已移除", "affectedVersions": "Selenium 4.3+",
                   "suggestion": "使用 driver.find_element(By.ID, 'submit')，导入 By。"}
        self.classify.side_effect = [
            {"isTutorial": True, "suspects": [{"quote": quote, "question": "Selenium find_element_by_id removed version"}]},
            {"findings": [verdict], "insufficientEvidence": False},
        ]
        with patch.dict(llm.os.environ, {"ZHIHU_REVIEW_LLM_MODEL": "reviewer", "ZHIHU_ACCESS_SECRET": "fixture"}):
            state = self.start_text({**payload(0), "text": body})
        self.assertEqual(state["phase"], "completed")
        self.assertEqual(state["groups"], [])
        self.assertEqual(len(state["findings"]), 1)
        finding = state["findings"][0]
        self.assertEqual((finding["quote"], finding["offset"]), (quote, body.index(quote) + 1))
        self.assertEqual(finding["evidenceUrl"], str(source.url))
        self.assertEqual([call.args[2] for call in self.classify.call_args_list], ["fixture", "reviewer"])
        self.assertEqual(self.classify.call_args.args[4]["text"], body)
        self.assertTrue(self.search.call_args.kwargs["open_search"])
        self.assertTrue(self.fetch.call_args.kwargs["public"])

    def test_missing_or_invented_source_does_not_create_marker(self):
        self.classify.side_effect = [
            {"isTutorial": True, "suspects": [{"quote": "print(1)", "question": "version boundary"}]},
            {"findings": [{"candidate": 0, "sourceId": "unavailable", "summary": "变化",
                           "affectedVersions": "2.0", "suggestion": "升级改法"}], "insufficientEvidence": False},
        ]
        state = self.start_text({**payload(0), "text": "print(1)", "automatic": False})
        self.assertEqual(state["phase"], "completed")
        self.assertTrue(state["insufficientEvidence"])
        self.assertEqual(state["findings"], [])

    def test_non_tutorial_and_strict_decision(self):
        for decision, phase in ((False, "skipped"), ("false", "failed")):
            with self.subTest(decision=decision):
                self.classify.return_value = {"isTutorial": decision}
                state = self.start(payload(title=str(decision)))
                self.assertEqual(state["phase"], phase)
                self.analyze.assert_not_called()

    def test_manual_bypasses_classifier_and_retains_coverage(self):
        candidate = Finding(segmentId="0", quote="from collections import Iterable", summary="旧导入路径已移除",
                            affectedVersions="Python 3.10+", suggestion="从 collections.abc 导入 Iterable",
                            evidenceUrl="https://docs.python.org/3.10/whatsnew/3.10.html#removed")
        record = EvidenceRecord(id="python310", url=candidate.evidenceUrl,
                                excerpt="Removed deprecated aliases to Collections Abstract Base Classes from the collections module. Iterable is available as collections.abc.Iterable.",
                                origin="fetched")
        self.research.collect.side_effect = None
        self.research.collect.return_value = [record]
        self.analyze.return_value = AnalysisResponse(findings=[candidate], message="覆盖说明")
        self.classify.return_value = {"verdicts": [
            {"findingId": candidate.id, "verdict": "confirmed", "fragmentIds": [1],
             "actual": "collections.Iterable", "expected": "collections.abc.Iterable"},
        ]}
        data = payload(text=candidate.quote, automatic=False, omittedCharacters=42)
        state = self.start(data)
        self.assertEqual((state["phase"], state["checked"], state["total"]), ("completed", 1, 1))
        self.assertEqual(len(state["findings"]), 1)
        self.assertIn("覆盖说明", state["message"])
        self.assertIn("42", state["message"])
        self.classify.assert_called_once()
        self.assertIn("findings", self.classify.call_args.args[4])
        self.assertNotEqual(state["id"], self.start(data)["id"])

    def test_review_keeps_only_the_incorrect_map_example(self):
        origin = "https://docs.python.org/3/whatsnew/3.0.html"
        quotes = {
            "block-18": ">>> map(add,numbers)\n[1, 2, 3, 4, 5]",
            "block-23": "将所有的结果返回一个 map 对象，这个对象是个迭代器。",
            "block-25": ">>> list(map(lambda x,y: x + y,list1,list2))\n[6, 8, 10, 12]",
            "block-31": ">>> list(filter(lambda x: x > 0,numbers))\n[1, 2, 3]",
        }
        candidates = [Finding(segmentId=key, quote=quote, summary="需要核对 Python 3 返回值",
                              affectedVersions="Python 3", suggestion="使用 list() 转换", evidenceUrl=origin)
                      for key, quote in quotes.items()]
        self.research.collect.side_effect = None
        self.research.collect.return_value = [
            EvidenceRecord(id="python3", url=origin, excerpt="map() and filter() return iterators.", origin="fetched"),
        ]
        self.analyze.side_effect = analyze_segments

        def model(_base, _key, _name, _prompt, request, **_options):
            if "findings" not in request:
                return {"findings": [item.model_dump(mode="json") for item in candidates]}
            self.assertEqual([item["id"] for item in request["findings"]], ["F1", "F2", "F3", "F4"])
            self.assertEqual(request["evidence"][0]["fragments"][0]["text"], "map() and filter() return iterators.")
            verdicts = [
                {"findingId": "F1", "verdict": "confirmed", "fragmentIds": [1],
                 "actual": "list", "expected": "iterator"},
                *[{"findingId": alias, "verdict": "dismissed", "fragmentIds": []} for alias in ("F2", "F3", "F4")],
            ]
            if false_confirm:
                verdicts[1].update(verdict="confirmed", fragmentIds=[1], actual="ＩＴＥＲＡＴＯＲ", expected="iterator")
            return {"verdicts": verdicts}

        self.classify.side_effect = model
        data = payload(sourceUrl="https://zhuanlan.zhihu.com/p/42913527", automatic=False,
                       segments=[{"id": key, "text": quote} for key, quote in quotes.items()])
        for false_confirm in (False, True):
            with self.subTest(false_confirm=false_confirm):
                self.classify.reset_mock()
                state = self.start(data)
                self.assertEqual(state["phase"], "completed")
                self.assertEqual([item["segmentId"] for item in state["findings"]], ["block-18"])
                self.assertEqual([item["quote"] for item in state["findings"]], [quotes["block-18"]])
                self.assertEqual((state["groups"], state["unverifiedVersionFindings"]), ([], []))
                self.assertEqual(self.classify.call_count, 2)

    def test_return_type_evidence_cannot_confirm_a_performance_claim(self):
        candidate = Finding(
            segmentId="0", quote="这些函数在 Python3 中也优化了它们的性能。",
            summary="运行速度没有提升", affectedVersions="Python 3",
            suggestion="删除性能提升的说法", evidenceUrl="https://docs.python.org/3/whatsnew/3.0.html",
        )
        record = EvidenceRecord(id="python3", url=candidate.evidenceUrl,
                                excerpt="map() and filter() return iterators.", origin="fetched")
        self.research.collect.side_effect = None
        self.research.collect.return_value = [record]
        self.analyze.return_value = AnalysisResponse(findings=[candidate])
        self.classify.return_value = {"verdicts": [{
            "findingId": "F1", "verdict": "confirmed", "fragmentIds": [1],
            "actual": "speed improvement", "expected": "no speed improvement",
        }]}
        state = self.start(payload(text=candidate.quote, automatic=False))
        self.assertEqual(state["phase"], "completed")
        self.assertEqual((state["findings"], state["groups"]), ([], []))
        self.assertEqual([item["id"] for item in state["unverifiedVersionFindings"]], [candidate.id])

    def test_timeout_keeps_candidates_out_of_confirmed_findings(self):
        candidate = finding("0")
        record = EvidenceRecord(id="fixture", url=candidate.evidenceUrl, excerpt="Official migration guidance.", origin="fetched")
        self.research.collect.side_effect = None
        self.research.collect.return_value = [record]
        self.analyze.return_value = AnalysisResponse(findings=[candidate])
        self.classify.side_effect = TimeoutError("fixture model read timeout")
        state = self.start(payload(automatic=False))
        self.assertEqual(state["phase"], "completed")
        self.assertEqual((state["findings"], state["groups"]), ([], []))
        self.assertEqual([item["id"] for item in state["unverifiedVersionFindings"]], [candidate.id])
        self.assertTrue(state["reviewMessage"])

    def test_automatic_reuses_query_variants_but_not_changed_content(self):
        first = self.start(payload())
        second = self.start(payload(sourceUrl="https://zhuanlan.zhihu.com/p/123?utm=2#section"))
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.classify.call_count, 1)
        self.assertNotEqual(first["id"], self.start(payload(text="print(2)"))["id"])

    def test_batches_respect_both_limits(self):
        for count, text in ((16, "x" * 6000), (50, "x")):
            self.analyze.reset_mock()
            state = self.start(payload(count, text, automatic=False))
            self.assertEqual(state["checked"], count)
            for call in self.analyze.call_args_list:
                segments = call.args[0].segments
                self.assertLessEqual(len(segments), 24)
                self.assertLessEqual(sum(len(item.text) for item in segments), 16000)

    def test_completion_distinguishes_no_findings_from_insufficient_evidence(self):
        self.analyze.side_effect = analyze_segments
        self.classify.return_value = {"findings": []}
        data = payload(automatic=False)
        without_evidence = self.start(data)
        self.assertEqual((without_evidence["phase"], without_evidence["findings"]), ("completed", []))
        self.assertTrue(without_evidence["insufficientEvidence"])
        self.classify.assert_not_called()

        data["evidence"] = [{"url": "https://docs.python.org/3/", "excerpt": "Python 3 documentation"}]
        with_snippet_only = self.start(data)
        self.assertTrue(with_snippet_only["insufficientEvidence"])
        self.research.collect.side_effect = None
        self.research.collect.return_value = [EvidenceRecord(
            id="python", url=data["evidence"][0]["url"], origin="fetched", excerpt="print is a built-in function.")]
        with_evidence = self.start(data)
        self.assertEqual((with_evidence["phase"], with_evidence["findings"]), ("completed", []))
        self.assertFalse(with_evidence["insufficientEvidence"])

        self.classify.return_value = {"findings": [finding("missing").model_dump(mode="json")]}
        rejected = self.start(data | {"title": "无法定位的候选提醒"})
        self.assertEqual((rejected["phase"], rejected["findings"]), ("completed", []))
        self.assertTrue(rejected["insufficientEvidence"])

    def test_completion_preserves_insufficient_evidence_from_earlier_batch(self):
        self.analyze.side_effect = [AnalysisResponse(insufficientEvidence=True), AnalysisResponse()]
        state = self.start(payload(25, automatic=False))
        self.assertEqual((state["phase"], state["checked"]), ("completed", 25))
        self.assertTrue(state["insufficientEvidence"])

    def test_later_batch_uses_library_references_from_earlier_body(self):
        data = payload(count=25, text="A paragraph between code samples.", automatic=False)
        data["segments"][0]["text"] = "import pandas as pd\ndf = pd.DataFrame({'a': [1]})"
        data["segments"][-1]["text"] = "df = df.append(other)"
        self.analyze.side_effect = analyze_segments
        self.research.collect.side_effect = lambda _segments, seeds, **_context: [
            make_record(item, "fetched") for item in seeds
        ]

        def model(_base, _key, _name, _prompt, request, **_options):
            if "findings" in request:
                return {"verdicts": [{"findingId": request["findings"][0]["id"],
                                      "verdict": "confirmed", "fragmentIds": [1],
                                      "actual": "Pandas supports DataFrame.append()",
                                      "expected": "Pandas 2.0 removed the deprecated Series.append() and DataFrame.append() methods"}]}
            self.assertEqual([part["id"] for part in request["segments"]], ["24"])
            self.assertIn("df = pd.DataFrame", request["articleContext"])
            evidence = request["evidence"][0]
            self.assertIn("pandas.pydata.org", evidence["url"])
            return {"findings": [finding("24").model_dump(mode="json") | {
                "quote": "df = df.append(other)",
                "evidenceUrl": evidence["url"],
            }]}

        self.classify.side_effect = model
        with patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": ""}):
            state = self.start(data)
        self.assertEqual((state["phase"], state["checked"]), ("completed", 25))
        self.assertEqual([row["segmentId"] for row in state["findings"]], ["24"])
        self.assertEqual(self.classify.call_count, 2)

    def test_pandas_references_do_not_hide_later_pydantic_context(self):
        data = payload(count=25, text="A paragraph between code samples.", automatic=False)
        for index in range(9):
            data["segments"][index]["text"] = f"DataFrame example {index} " + "x" * 495
        data["segments"][23]["text"] = "from pydantic import BaseSettings"
        quote = "class AppSettings(BaseSettings): pass"
        data["segments"][24]["text"] = quote
        self.analyze.side_effect = analyze_segments
        self.research.collect.side_effect = lambda _segments, seeds, **_context: [
            make_record(item, "fetched") for item in seeds
        ]

        def model(_base, _key, _name, _prompt, request, **_options):
            if "findings" in request:
                finding_id = request["findings"][0]["id"]
                source_url = request["findings"][0]["evidenceUrl"]
                source = next(item for item in request["evidence"] if item["url"] == source_url)
                return {"verdicts": [{"findingId": finding_id, "verdict": "confirmed",
                                      "fragmentIds": [source["fragments"][0]["id"]],
                                      "actual": "from pydantic import BaseSettings",
                                      "expected": "from pydantic_settings"}]}
            if len(request["segments"]) > 1:
                return {"findings": []}
            self.assertIn("from pydantic import BaseSettings", request["articleContext"])
            evidence = request["evidence"][0]
            self.assertIn("basesettings-has-moved", evidence["url"])
            return {"findings": [finding("24").model_dump(mode="json") | {
                "quote": quote,
                "evidenceUrl": evidence["url"],
            }]}

        self.classify.side_effect = model
        with patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": ""}):
            state = self.start(data)
        self.assertEqual((state["phase"], state["checked"]), ("completed", 25))
        self.assertEqual([row["quote"] for row in state["findings"]], [quote])

    def test_long_article_uses_length_and_continues_after_a_failed_window(self):
        article = "a" * 16010 + "\n\n" + "b" * 16010 + "\n\n" + "c" * 20000
        self.classify.side_effect = [
            {"isTutorial": True, "suspects": []},
            TimeoutError("provider timed out"),
            {"isTutorial": True, "suspects": []},
        ]
        state = self.start_text({**payload(0), "text": article, "automatic": False})
        self.assertEqual((state["phase"], state["checked"], state["total"]), ("completed", 2, 3))
        self.assertTrue(state["incomplete"])
        self.assertIn("部分正文", state["message"])
        self.assertEqual("".join(call.args[4]["text"] for call in self.classify.call_args_list), article)
        self.assertTrue(all(len(call.args[4]["text"]) <= 32000 for call in self.classify.call_args_list))

    def test_owner_scopes_automatic_reuse_and_validates_header(self):
        first = self.start(payload(), "a" * 32)
        self.assertEqual(first["id"], self.start(payload(), "a" * 32)["id"])
        self.assertNotEqual(first["id"], self.start(payload(), "b" * 128)["id"])
        self.assertNotIn("a" * 32, str(first))
        for length in (31, 129):
            response = self.client.post("/api/checks", json=payload(), headers={"X-Revisit-Owner": "a" * length})
            self.assertEqual(response.status_code, 422)

    def test_running_reuse_and_cancel_before_analysis(self):
        entered, release = Event(), Event()
        def classify(*args, **kwargs):
            entered.set()
            release.wait(2)
            return {"isTutorial": True}
        self.classify.side_effect = classify
        with ThreadPoolExecutor(max_workers=2) as executor, patch.object(self.manager, "_executor", executor):
            try:
                first = self.start(payload())
                self.assertTrue(entered.wait(2))
                self.assertEqual(first["id"], self.start(payload())["id"])
                self.assertEqual(self.client.delete("/api/checks/" + first["id"]).json()["phase"], "stopped")
            finally:
                release.set()
        self.analyze.assert_not_called()

    def test_poll_and_stop_do_not_publish_unreviewed_batches(self):
        entered, release = Event(), Event()
        def analyze(request, **_context):
            if request.segments[0].id == "0":
                return AnalysisResponse(findings=[finding("0")])
            entered.set()
            release.wait(2)
            return AnalysisResponse(findings=[finding("24")])
        self.analyze.side_effect = analyze
        with ThreadPoolExecutor(max_workers=2) as executor, patch.object(self.manager, "_executor", executor):
            try:
                state = self.start(payload(49, automatic=False))
                self.assertTrue(entered.wait(2))
                running = self.client.get("/api/checks/" + state["id"]).json()
                self.assertEqual((running["phase"], running["checked"]), ("checking", 24))
                self.assertEqual((running["findings"], running["unverifiedVersionFindings"]), ([], []))
                stopped = self.client.delete("/api/checks/" + state["id"]).json()
                self.assertEqual((stopped["phase"], stopped["checked"]), ("stopped", 24))
                self.assertEqual((stopped["findings"], stopped["unverifiedVersionFindings"]), ([], []))
            finally:
                release.set()
        final = self.client.get("/api/checks/" + state["id"]).json()
        self.assertEqual(final, stopped)
        self.assertEqual(self.analyze.call_count, 2)

    def test_input_validation(self):
        invalid = [payload(sourceUrl="https://example.com/p/123"), payload(title="x" * 501),
                   payload(0), payload(1001), payload(17, "x" * 6000), payload(text=" "),
                   payload(segments=[{"id": "same", "text": "a"}, {"id": "same", "text": "b"}])]
        for data in invalid:
            with self.subTest(data=str(data)[:80]):
                self.assertEqual(self.client.post("/api/checks", json=data).status_code, 422)
        self.assertEqual(self.client.get("/api/checks/unknown").status_code, 404)

    def test_expiry_capacity_and_failed_retry(self):
        with patch.object(self.manager, "_ttl", -1):
            state = self.start(payload())
            self.assertEqual(self.client.get("/api/checks/" + state["id"]).status_code, 404)
        with patch.object(self.manager, "_capacity", 1):
            first = self.start(payload())
            self.assertNotEqual(first["id"], self.start(payload(text="next"))["id"])
        self.classify.side_effect = ValueError("fixture secret must stay private")
        failed = self.start(payload(text="retry"))
        self.assertEqual(failed["phase"], "failed")
        self.assertNotIn("fixture secret", failed["message"])
        self.assertNotEqual(failed["id"], self.start(payload(text="retry"))["id"])

    def test_running_capacity_stays_bounded_after_stop(self):
        with patch.object(self.manager, "_capacity", 1), patch.object(self.manager._executor, "submit"):
            state = self.start(payload())
            self.client.delete("/api/checks/" + state["id"])
            response = self.client.post("/api/checks", json=payload(text="different"))
            self.assertEqual(response.status_code, 429)


    def test_classifier_reports_same_safe_provider_errors_as_analysis(self):
        for code, message in ((401, "模型鉴权失败"), (429, "请求频率受限")):
            with self.subTest(code=code):
                self.classify.side_effect = HTTPError("https://model.test", code, "fixture secret", None, None)
                state = self.start(payload(title=str(code)))
                self.assertEqual(state["phase"], "failed")
                self.assertIn(message, state["message"])
                self.assertNotIn("fixture secret", state["message"])
        self.analyze.assert_not_called()


class CheckLifecycleTests(unittest.TestCase):
    def test_app_instances_and_restarted_lifespan_have_independent_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            first_app = create_app(Path(directory) / "first.sqlite3")
            second_app = create_app(Path(directory) / "second.sqlite3")
            self.assertFalse(hasattr(first_app.state, "check_manager"))
            with TestClient(first_app) as first, TestClient(second_app) as second:
                first_manager = first_app.state.check_manager
                second_manager = second_app.state.check_manager
                self.assertIsNot(first_manager, second_manager)
                with patch.object(first_manager._executor, "submit"), patch.object(second_manager._executor, "submit"):
                    first_state = first.post("/api/checks", json=payload()).json()
                    second_state = second.post("/api/checks", json=payload()).json()
                    self.assertNotEqual(first_state["id"], second_state["id"])
                    self.assertEqual(second.get("/api/checks/" + first_state["id"]).status_code, 404)
                    self.assertEqual(second.delete("/api/checks/" + first_state["id"]).status_code, 404)
                    self.assertEqual(first.get("/api/checks/" + first_state["id"]).status_code, 200)
            for manager in (first_manager, second_manager):
                with self.assertRaises(RuntimeError):
                    manager._executor.submit(lambda: None)
            with TestClient(first_app) as restarted:
                self.assertIsNot(first_app.state.check_manager, first_manager)
                self.assertEqual(restarted.get("/api/checks/" + first_state["id"]).status_code, 404)

    def test_close_stops_running_jobs_cancels_queue_and_releases_executor(self):
        manager = checks.CheckManager(max_workers=1)
        entered, release, closing = Event(), Event(), Event()
        def classify(request):
            entered.set()
            release.wait(2)
            return True
        original_shutdown = manager._executor.shutdown
        def shutdown(**kwargs):
            closing.set()
            return original_shutdown(**kwargs)
        with patch.object(checks, "_is_tutorial", side_effect=classify) as classifier, \
             patch.object(workflow, "analyze_segments") as analyze, \
             patch.object(manager._executor, "shutdown", side_effect=shutdown) as close_pool:
            with ThreadPoolExecutor(max_workers=1) as closer:
                try:
                    running = manager.start(checks.CheckRequest(**payload()))
                    self.assertTrue(entered.wait(2))
                    queued = manager.start(checks.CheckRequest(**payload(title="queued")))
                    closed = closer.submit(manager.close)
                    self.assertTrue(closing.wait(2))
                    self.assertEqual(manager.get(running.id).phase, "stopped")
                    self.assertEqual(manager.get(queued.id).phase, "stopped")
                    with self.assertRaises(HTTPException) as error:
                        manager.start(checks.CheckRequest(**payload(title="late")))
                    self.assertEqual(error.exception.status_code, 503)
                finally:
                    release.set()
                closed.result(timeout=2)
            manager.close()
            close_pool.assert_called_once_with(wait=True, cancel_futures=True)
            self.assertEqual(classifier.call_count, 1)
            analyze.assert_not_called()
            self.assertFalse(manager._pending)
        with self.assertRaises(RuntimeError):
            manager._executor.submit(lambda: None)


if __name__ == "__main__":
    unittest.main()
