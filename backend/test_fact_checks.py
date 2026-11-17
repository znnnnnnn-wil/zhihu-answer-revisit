from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import checks, llm, workflow
from backend.analysis import AnalysisResponse, Finding
from backend.fact_check import FactCheck, Occurrence
from backend.main import create_app


class FactCheckLifecycleTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(llm.os.environ, {
            "ZHIHU_LLM_BASE_URL": "https://model.test",
            "ZHIHU_LLM_API_KEY": "fixture", "ZHIHU_LLM_MODEL": "fixture"}))
        self.classify = stack.enter_context(patch.object(checks, "_is_tutorial"))
        self.version = stack.enter_context(patch.object(workflow.ArticleWorkflow, "analyze",
            return_value=AnalysisResponse(insufficientEvidence=True)))
        self.facts = stack.enter_context(patch.object(checks, "check_facts", return_value=([], False)))
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        app = create_app(Path(directory) / "test.sqlite3")
        self.client = stack.enter_context(TestClient(app))
        self.manager = app.state.check_manager
        stack.enter_context(patch.object(self.manager._executor, "submit",
            side_effect=lambda fn, *args: fn(*args)))
        self.payload = {"sourceUrl": "https://zhuanlan.zhihu.com/p/123",
            "title": "某场比赛赛果", "segments": [{"id": "1", "text": "主队以三比一获胜。"}],
            "checkFacts": True, "automatic": True}

    def test_news_bypasses_tutorial_filter_and_includes_title(self):
        response = self.client.post("/api/checks", json=self.payload)
        self.assertEqual(response.status_code, 200)
        state = response.json()
        self.assertEqual((state["phase"], state["factChecks"]), ("completed", []))
        self.assertTrue(state["insufficientEvidence"])
        self.classify.assert_not_called()
        segments = [segment for batch in self.facts.call_args.args[0] for segment in batch]
        self.assertEqual([segment.id for segment in segments], ["revisit-title", "1"])
        self.assertEqual(segments[0].text, self.payload["title"])
        reused = self.client.post("/api/checks", json=self.payload).json()
        self.assertEqual(reused["id"], state["id"])
        self.facts.assert_called_once()

    def test_fact_failure_reports_incomplete_coverage(self):
        self.facts.side_effect = HTTPException(502, "fixture")
        state = self.client.post("/api/checks", json=self.payload).json()
        self.assertEqual((state["phase"], state["factChecks"]), ("completed", []))
        self.assertTrue(state["factCoverageLimited"])

    def test_cancelled_fact_result_is_discarded(self):
        def stop(*args, **kwargs):
            identity = next(iter(self.manager._jobs))
            self.manager.stop(identity)
            return [], False
        self.facts.side_effect = stop
        state = self.client.post("/api/checks", json=self.payload).json()
        self.assertEqual(state["phase"], "stopped")
        self.assertIsNone(state["factChecks"])

    def test_title_id_is_reserved_only_for_fact_requests(self):
        self.payload["segments"][0]["id"] = "revisit-title"
        self.assertEqual(self.client.post("/api/checks", json=self.payload).status_code, 422)
        self.payload.update(checkFacts=False, automatic=False)
        state = self.client.post("/api/checks", json=self.payload).json()
        self.assertEqual(state["phase"], "completed")
        self.assertIsNone(state["factChecks"])
        self.facts.assert_not_called()

    def test_confirmed_duplicate_replaces_version_card_and_retains_locations(self):
        finding = Finding(segmentId="1", quote="主队以三比一获胜", summary="旧提醒",
            affectedVersions="2026", suggestion="核对比分", evidenceUrl="https://lolesports.com/")
        self.version.return_value = AnalysisResponse(findings=[finding])
        fact = FactCheck(id="fact", statement="赛果", verdict="contradicted", explanation="新的核查结论",
            occurrences=[Occurrence(segmentId="1", quote=finding.quote)],
            replacesFindingIds=[finding.id])
        self.facts.return_value = [fact], False
        state = self.client.post("/api/checks", json=self.payload).json()
        self.assertEqual(state["findings"], [])
        self.assertEqual(state["factChecks"][0]["occurrences"], [{"segmentId": "1", "quote": finding.quote}])
        self.assertNotIn("replacesFindingIds", state["factChecks"][0])
        self.assertEqual(self.facts.call_args.kwargs["known_findings"], [finding])
