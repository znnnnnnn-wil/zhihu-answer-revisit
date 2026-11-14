from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Event
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import checks
from backend.analysis import AnalysisResponse, Finding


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
        with checks._lock:
            checks._jobs.clear()
            checks._pending.clear()
        stack.enter_context(patch.dict(checks.llm.os.environ, {
            "ZHIHU_LLM_BASE_URL": "https://model.test", "ZHIHU_LLM_API_KEY": "fixture", "ZHIHU_LLM_MODEL": "fixture"}))
        self.classify = stack.enter_context(patch.object(checks.llm, "complete_json", return_value={"isTutorial": True}))
        self.analyze = stack.enter_context(patch.object(checks, "analyze_segments", return_value=AnalysisResponse(message="覆盖说明")))
        stack.enter_context(patch.object(checks._executor, "submit", side_effect=lambda fn, *args: fn(*args)))
        app = FastAPI()
        app.include_router(checks.router)
        self.client = stack.enter_context(TestClient(app))

    def start(self, data, owner=None):
        headers = {"X-Revisit-Owner": owner} if owner else {}
        response = self.client.post("/api/checks", json=data, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("no-store", response.headers["cache-control"])
        return response.json()

    def test_non_tutorial_and_strict_decision(self):
        for decision, phase in ((False, "skipped"), ("false", "failed")):
            with self.subTest(decision=decision):
                self.classify.return_value = {"isTutorial": decision}
                state = self.start(payload(title=str(decision)))
                self.assertEqual(state["phase"], phase)
                self.analyze.assert_not_called()

    def test_manual_bypasses_classifier_and_retains_coverage(self):
        self.analyze.return_value = AnalysisResponse(findings=[finding("0")], message="覆盖说明")
        state = self.start(payload(automatic=False, omittedCharacters=42))
        self.assertEqual((state["phase"], state["checked"], state["total"]), ("completed", 1, 1))
        self.assertEqual(len(state["findings"]), 1)
        self.assertIn("覆盖说明", state["message"])
        self.assertIn("42", state["message"])
        self.classify.assert_not_called()
        self.assertNotEqual(state["id"], self.start(payload(automatic=False))["id"])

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
        with ThreadPoolExecutor(max_workers=2) as executor, patch.object(checks, "_executor", executor):
            try:
                first = self.start(payload())
                self.assertTrue(entered.wait(2))
                self.assertEqual(first["id"], self.start(payload())["id"])
                self.assertEqual(self.client.delete("/api/checks/" + first["id"]).json()["phase"], "stopped")
            finally:
                release.set()
        self.analyze.assert_not_called()

    def test_stop_preserves_finished_batch_and_discards_late_result(self):
        entered, release = Event(), Event()
        def analyze(request):
            if request.segments[0].id == "0":
                return AnalysisResponse(findings=[finding("0")])
            entered.set()
            release.wait(2)
            return AnalysisResponse(findings=[finding("24")])
        self.analyze.side_effect = analyze
        with ThreadPoolExecutor(max_workers=2) as executor, patch.object(checks, "_executor", executor):
            try:
                state = self.start(payload(49, automatic=False))
                self.assertTrue(entered.wait(2))
                stopped = self.client.delete("/api/checks/" + state["id"]).json()
                self.assertEqual((stopped["phase"], stopped["checked"]), ("stopped", 24))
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
        with patch.object(checks, "_ttl", -1):
            state = self.start(payload())
            self.assertEqual(self.client.get("/api/checks/" + state["id"]).status_code, 404)
        with patch.object(checks, "_capacity", 1):
            first = self.start(payload())
            self.assertNotEqual(first["id"], self.start(payload(text="next"))["id"])
        self.classify.side_effect = ValueError("fixture secret must stay private")
        failed = self.start(payload(text="retry"))
        self.assertEqual(failed["phase"], "failed")
        self.assertNotIn("fixture secret", failed["message"])
        self.assertNotEqual(failed["id"], self.start(payload(text="retry"))["id"])

    def test_running_capacity_stays_bounded_after_stop(self):
        with patch.object(checks, "_capacity", 1), patch.object(checks._executor, "submit"):
            state = self.start(payload())
            self.client.delete("/api/checks/" + state["id"])
            response = self.client.post("/api/checks", json=payload(text="different"))
            self.assertEqual(response.status_code, 429)


if __name__ == "__main__":
    unittest.main()
