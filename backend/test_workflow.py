from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import checks, workflow
from backend import analysis, llm, research, review
from backend.analysis import AnalysisRequest, AnalysisResponse, Finding, Segment
from backend.grounding import EvidenceRecord
from backend.evidence import Evidence
from backend.main import create_app
from backend.review import ReviewDecision


URL = "https://docs.python.org/patch/1.8"
RECORD = EvidenceRecord(id="E1", url=URL, excerpt="PC 1.8: cooldown changed from 10 to 6 seconds.", origin="fetched")


def finding(segment="0", **changes):
    return Finding(segmentId=segment, quote="cooldown 10", summary="冷却已变为6秒", affectedVersions="PC 1.8+",
                   suggestion="等待6秒", evidenceUrl=URL, **changes)


def decision(findings):
    return ReviewDecision.model_validate({"groups": [{"subject": "冲刺", "aspect": "冷却时间", "change": "10变6",
        "scope": "PC 1.8+", "summary": "PC 1.8 缩短冲刺冷却", "affectedVersions": "PC 1.8+",
        "suggestion": "PC 1.8 起，等待 6 秒后再使用冲刺。",
        "findingIds": [item.id for item in findings], "citations": [{"evidenceId": "E1", "quote": RECORD.excerpt}]}]})


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.research = stack.enter_context(patch.object(workflow, "ResearchAgent")).return_value
        self.research.collect.return_value = [RECORD]
        self.research.exhausted = False
        self.analyze = stack.enter_context(patch.object(workflow, "analyze_segments", return_value=AnalysisResponse()))
        self.review = stack.enter_context(patch.object(workflow, "review_findings", return_value=ReviewDecision()))

    def test_analysis_uses_server_records_without_repeating_old_search_pipeline(self):
        flow = workflow.ArticleWorkflow(lambda: True)
        request = AnalysisRequest(sourceUrl="https://zhuanlan.zhihu.com/p/123", segments=[Segment(id="0", text="cooldown 10")])
        flow.analyze(request)
        self.assertEqual(self.analyze.call_args.kwargs["prepared_records"], [RECORD])
        self.assertEqual(list(flow.records.values()), [RECORD])

    def test_cancelled_research_does_not_start_analysis_model(self):
        active = [True]
        flow = workflow.ArticleWorkflow(lambda: active[0])
        self.research.collect.side_effect = lambda *args, **kwargs: (active.__setitem__(0, False), [RECORD])[1]
        flow.analyze(AnalysisRequest(sourceUrl="https://zhuanlan.zhihu.com/p/123", quote="cooldown 10"))
        self.analyze.assert_not_called()

    def flow(self):
        flow = workflow.ArticleWorkflow(lambda: True)
        flow.records[RECORD.id] = RECORD
        return flow

    def test_review_failure_preserves_original_results_with_visible_fallback(self):
        findings = [finding(), finding("24")]
        self.review.side_effect = HTTPException(502, "unavailable")
        groups, note = self.flow().finish(findings, [])
        self.assertEqual(groups, [])
        self.assertIn("保留逐处提醒", note)
        self.assertEqual(len(findings), 2)

    def test_review_can_request_one_supplement_then_reevaluate(self):
        findings = [finding(), finding("24")]
        followup = {"findingIds": [findings[0].id], "query": "PC 1.8 cooldown",
                    "hosts": ["docs.python.org"], "reason": "补充适用平台"}
        self.review.side_effect = [ReviewDecision.model_validate({"followups": [followup]}), decision(findings)]
        groups, note = self.flow().finish(findings, [Segment(id="0", text="cooldown 10")])
        self.assertEqual(len(groups), 1)
        self.assertIsNone(note)
        self.assertEqual(self.review.call_count, 2)
        self.research.collect.assert_called_once()

    def test_exhausted_research_reports_partial_review_only_if_findings_remain(self):
        self.research.exhausted = True
        findings = [finding(), finding("24")]
        self.review.return_value = decision(findings)
        groups, note = self.flow().finish(findings, [])
        self.assertEqual(len(groups), 1)
        self.assertIsNone(note)

        groups, note = self.flow().finish([*findings, finding("25")], [])
        self.assertEqual(len(groups), 1)
        self.assertIn("部分提醒未能完成归并复核", note)

    def test_invalid_followup_or_repeated_request_cannot_start_unbounded_work(self):
        findings = [finding(), finding("24")]
        followup = {"findingIds": ["invented"], "query": "PC 1.8 cooldown",
                    "hosts": ["docs.python.org"], "reason": "scope"}
        self.review.return_value = ReviewDecision.model_validate({"followups": [followup]})
        groups, note = self.flow().finish(findings, [])
        self.assertEqual(groups, [])
        self.assertTrue(note)
        self.research.collect.assert_not_called()
        followup["findingIds"] = [findings[0].id]
        self.review.return_value = ReviewDecision.model_validate({"followups": [followup]})
        self.flow().finish(findings, [])
        self.research.collect.assert_called_once()

    def test_cancelled_review_does_not_publish_groups(self):
        active = [True]
        flow = workflow.ArticleWorkflow(lambda: active[0])
        flow.records[RECORD.id] = RECORD
        findings = [finding(), finding("24")]
        self.review.side_effect = lambda *args, **kwargs: (active.__setitem__(0, False), decision(findings))[1]
        self.assertEqual(flow.finish(findings, []), ([], None))
        self.research.collect.assert_not_called()

    def test_context_overflow_is_explained_without_silently_truncating(self):
        groups, note = self.flow().finish([finding(), finding("24")], [Segment(id=str(i), text="x" * 6000) for i in range(14)])
        self.assertEqual(groups, [])
        self.assertIn("超出归并复核范围", note)
        self.review.assert_not_called()

    def test_followup_keeps_target_locations_before_large_neighbors(self):
        findings = [finding("1"), finding("3")]
        followups = [type("Followup", (), {"findingIds": [item.id for item in findings]})()]
        segments = [Segment(id=str(i), text="x" * 6000) for i in range(4)]
        selected = workflow.segments_for_followup(segments, findings, followups)
        self.assertEqual([item.id for item in selected], ["1", "3"])

    def test_supplement_overflow_is_reported_before_second_review(self):
        findings = [finding(), finding("24")]
        self.review.return_value = ReviewDecision.model_validate({"followups": [{"findingIds": [findings[0].id],
            "query": "PC version", "hosts": ["docs.python.org"], "reason": "缺少范围"}]})
        self.research.collect.return_value = [RECORD.model_copy(update={"id": f"E{i}", "excerpt": "x" * 3000}) for i in range(20)]
        groups, note = self.flow().finish(findings, [Segment(id=str(i), text="x" * 6000) for i in range(4)])
        self.assertEqual(groups, [])
        self.assertIn("超出归并复核范围", note)
        self.review.assert_called_once()

    def test_full_check_groups_across_batches_and_retains_all_locations(self):
        self.analyze.side_effect = lambda request, **kwargs: AnalysisResponse(
            findings=[finding(request.segments[0].id)], evidenceRecords=[RECORD])
        self.review.side_effect = lambda findings, *_args, **kwargs: decision(findings)
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "checks.sqlite")
            with TestClient(app) as client, patch.object(checks, "_is_tutorial", return_value=True):
                manager = app.state.check_manager
                with patch.object(manager._executor, "submit", side_effect=lambda fn, *args: fn(*args)):
                    state = client.post("/api/checks", json={"sourceUrl": "https://zhuanlan.zhihu.com/p/123", "title": "某游戏PC版1.8攻略",
                        "segments": [{"id": str(i), "text": "cooldown 10"} for i in range(25)]}).json()
        self.assertEqual(state["phase"], "completed")
        self.assertEqual(state["checked"], 25)
        self.assertEqual(len(state["findings"]), 2)
        self.assertEqual(state["groups"][0]["findingIds"], [item["id"] for item in state["findings"]])
        self.assertEqual(self.research.collect.call_count, 2)
        self.assertEqual(self.research.collect.call_args.kwargs["title"], "某游戏PC版1.8攻略")
        self.assertEqual(self.analyze.call_args.args[0].title, "某游戏PC版1.8攻略")
        self.assertEqual(self.review.call_args.kwargs["title"], "某游戏PC版1.8攻略")


class WorkflowRoundTripTests(unittest.TestCase):
    def test_real_orchestration_from_search_to_serialized_group(self):
        findings = [finding(), finding("1")]
        calls = []

        def complete(_base, _key, _model, _prompt, data, **kwargs):
            calls.append(data)
            self.assertEqual(data["title"], "某游戏PC版1.8攻略")
            if "trustedHosts" in data:
                return {"queries": [{"query": "PC 1.8 sprint cooldown", "hosts": ["docs.python.org"]}], "done": True}
            if "findings" in data:
                return decision(findings).model_dump(mode="json")
            self.assertEqual(data["evidence"][0]["origin"], "fetched")
            return {"findings": [item.model_dump(mode="json") for item in findings]}

        with tempfile.TemporaryDirectory() as directory, patch.dict(llm.os.environ, {
            "ZHIHU_LLM_BASE_URL": "https://model.test", "ZHIHU_LLM_API_KEY": "fixture",
            "ZHIHU_LLM_MODEL": "fixture", "ZHIHU_ACCESS_SECRET": "fixture-search"}, clear=True), \
             patch.object(llm, "complete_json", side_effect=complete), \
             patch.object(research, "search_evidence", return_value=([Evidence(url=URL, excerpt="search snippet")], False)) as search, \
             patch.object(research, "fetch_reference", return_value=RECORD) as fetch:
            app = create_app(Path(directory) / "checks.sqlite")
            with TestClient(app) as client:
                with patch.object(app.state.check_manager._executor, "submit", side_effect=lambda fn, *args: fn(*args)):
                    response = client.post("/api/checks", json={"sourceUrl": "https://zhuanlan.zhihu.com/p/123",
                        "title": "某游戏PC版1.8攻略", "automatic": False,
                        "segments": [{"id": item.segmentId, "text": item.quote} for item in findings]})
                self.assertEqual(response.status_code, 200, response.text)
                state = response.json()
        self.assertEqual(state["phase"], "completed")
        self.assertEqual(state["groups"][0]["findingIds"], [item.id for item in findings])
        self.assertEqual(state["groups"][0]["suggestion"], "PC 1.8 起，等待 6 秒后再使用冲刺。")
        self.assertEqual(len(state["findings"]), 2)
        self.assertEqual(len(calls), 3)
        search.assert_called_once()
        fetch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
