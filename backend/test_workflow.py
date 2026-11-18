from contextlib import ExitStack
import unittest
from unittest.mock import patch


from backend import workflow
from backend import analysis, llm, research, review
from backend.analysis import AnalysisRequest, AnalysisResponse, Finding, Segment
from backend.grounding import EvidenceRecord
from backend.evidence import Evidence, PANDAS_APPEND_URL
from backend.review import ReviewDecision


URL = "https://docs.python.org/patch/1.8"
RECORD = EvidenceRecord(id="E1", url=URL, excerpt="PC 1.8: cooldown changed from 10 to 6 seconds.", origin="fetched")
SUPPLEMENT = RECORD.model_copy(update={"id": "E2", "excerpt": "PC 1.8: this cooldown change applies to sprint."})


def finding(segment="0", **changes):
    return Finding(segmentId=segment, quote="cooldown 10", summary="冷却已变为6秒", affectedVersions="PC 1.8+",
                   suggestion="等待6秒", evidenceUrl=URL, **changes)


def confirmed(*findings, actual="10", expected="6"):
    return [{"findingId": item.id, "verdict": "confirmed", "fragmentIds": [1],
             "actual": actual, "expected": expected, "suggestionFragmentIds": [1]} for item in findings]


def segments_for(findings):
    return [Segment(id=item.segmentId, text=item.quote) for item in findings]


def decision(findings):
    return ReviewDecision.model_validate({"verdicts": confirmed(*findings),
        "groups": [{"subject": "冲刺", "aspect": "冷却时间", "change": "10变6",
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

    def test_review_failure_keeps_candidates_pending(self):
        findings = [finding(), finding("24")]
        self.review.side_effect = llm.ModelTimeout()
        result = self.flow().finish(findings, segments_for(findings))
        self.assertEqual((result.findings, result.groups), ([], []))
        self.assertEqual(result.pending, findings)
        self.assertTrue(result.message)

    def test_review_can_request_one_supplement_then_reevaluate(self):
        accepted, unresolved = finding(), finding("24")
        findings = [accepted, unresolved]
        followup = {"findingIds": [unresolved.id], "query": "PC 1.8 cooldown",
                    "hosts": ["docs.python.org"], "reason": "补充适用平台"}
        self.review.side_effect = [
            ReviewDecision.model_validate({"verdicts": confirmed(accepted), "followups": [followup]}),
            ReviewDecision.model_validate({"verdicts": confirmed(unresolved)}),
        ]
        self.research.collect.return_value = [SUPPLEMENT]
        result = self.flow().finish(findings, segments_for(findings))
        self.assertEqual(result.findings, findings)
        self.assertEqual(result.pending, [])
        self.assertIsNone(result.message)
        self.assertEqual(self.review.call_count, 2)
        self.assertIn(unresolved, self.review.call_args.args[0])
        self.research.collect.assert_called_once()

    def test_supplement_timeout_retains_previously_confirmed_findings_and_group(self):
        accepted = [finding(), finding("24")]
        unresolved = finding("25")
        findings = [*accepted, unresolved]
        first = decision(accepted).model_dump()
        first["followups"] = [{"findingIds": [unresolved.id], "query": "PC 1.8 cooldown",
                              "hosts": ["docs.python.org"], "reason": "补充适用平台"}]
        self.review.side_effect = [ReviewDecision.model_validate(first), llm.ModelTimeout()]
        self.research.collect.return_value = [SUPPLEMENT]
        result = self.flow().finish(findings, segments_for(findings))
        self.assertEqual(result.findings, accepted)
        self.assertEqual(result.pending, [unresolved])
        self.assertEqual(result.groups[0].findingIds, [item.id for item in accepted])
        self.assertTrue(result.message)

    def test_supplement_withdraws_explicitly_dismissed_finding_and_its_previous_group(self):
        accepted = [finding(), finding("24")]
        unresolved = finding("25")
        findings = [*accepted, unresolved]
        first = decision(accepted).model_dump()
        first["followups"] = [{"findingIds": [unresolved.id], "query": "PC 1.8 cooldown",
                               "hosts": ["docs.python.org"], "reason": "补充适用平台"}]
        second = {"verdicts": [
            {"findingId": accepted[0].id, "verdict": "dismissed", "fragmentIds": []},
            *confirmed(unresolved),
        ]}
        self.review.side_effect = [ReviewDecision.model_validate(first), ReviewDecision.model_validate(second)]
        self.research.collect.return_value = [SUPPLEMENT]
        result = self.flow().finish(findings, segments_for(findings))
        self.assertEqual(result.findings, [accepted[1], unresolved])
        self.assertEqual(result.groups, [])
        self.assertEqual(result.pending, [])
        self.assertIsNone(result.message)

    def test_supplement_keeps_previous_group_when_its_member_verdicts_are_omitted(self):
        accepted = [finding(), finding("24")]
        unresolved = finding("25")
        findings = [*accepted, unresolved]
        first = decision(accepted).model_dump()
        first["followups"] = [{"findingIds": [unresolved.id], "query": "PC 1.8 cooldown",
                               "hosts": ["docs.python.org"], "reason": "补充适用平台"}]
        self.review.side_effect = [
            ReviewDecision.model_validate(first),
            ReviewDecision.model_validate({"verdicts": confirmed(unresolved)}),
        ]
        self.research.collect.return_value = [SUPPLEMENT]
        result = self.flow().finish(findings, segments_for(findings))
        self.assertEqual(result.findings, findings)
        self.assertEqual(result.groups[0].findingIds, [item.id for item in accepted])
        self.assertEqual(result.pending, [])
        self.assertIsNone(result.message)

    def test_supported_change_does_not_publish_an_unchecked_fix(self):
        quote = "df.append(rows)"
        candidate = finding().model_copy(update={"quote": quote, "evidenceUrl": Evidence(url=PANDAS_APPEND_URL, excerpt="pandas").url,
                                                 "suggestion": "pd.concat([df, rows], ignore_index=True)"})
        record = EvidenceRecord(id="pandas", url=PANDAS_APPEND_URL, origin="fetched",
                                excerpt="DataFrame.append() was removed; use concat() instead.")
        flow = self.flow()
        flow.records = {record.id: record}
        for suggestion, references, allowed in (
            (candidate.suggestion, [1], False), ("pd.concat([df, rows])", [], False),
            ("pd.concat([df, rows])", [99], False), ("pd.concat([df, rows])", [1], True),
        ):
            with self.subTest(suggestion=suggestion, references=references):
                item = candidate.model_copy(update={"suggestion": suggestion})
                verdict = confirmed(item, actual=quote, expected="was removed")[0]
                verdict["suggestionFragmentIds"] = references
                self.review.return_value = ReviewDecision.model_validate({"verdicts": [verdict]})
                result = flow.finish([item], segments_for([item]))
                self.assertEqual(result.findings[0].quote, quote)
                self.assertEqual(result.findings[0].suggestion,
                                 suggestion if allowed else "具体改法尚未核实，请查看下方官方文档。")

    def test_no_second_review_when_supplement_does_not_add_source_text(self):
        candidate = finding()
        self.review.return_value = ReviewDecision.model_validate({"followups": [{"findingIds": [candidate.id],
            "query": "PC 1.8 cooldown", "hosts": ["docs.python.org"], "reason": "补充适用平台"}]})
        result = self.flow().finish([candidate], segments_for([candidate]))
        self.assertEqual(result.pending, [candidate])
        self.research.collect.assert_called_once()
        self.review.assert_called_once()

    def test_exhausted_research_reports_partial_review_only_if_candidates_remain(self):
        self.research.exhausted = True
        findings = [finding(), finding("24")]
        self.review.return_value = decision(findings)
        result = self.flow().finish(findings, segments_for(findings))
        self.assertEqual(len(result.groups), 1)
        self.assertIsNone(result.message)

        unresolved = finding("25")
        candidates = [*findings, unresolved]
        result = self.flow().finish(candidates, segments_for(candidates))
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(result.pending, [unresolved])
        self.assertTrue(result.message)

    def test_invalid_followup_or_repeated_request_cannot_start_unbounded_work(self):
        findings = [finding(), finding("24")]
        followup = {"findingIds": ["invented"], "query": "PC 1.8 cooldown",
                    "hosts": ["docs.python.org"], "reason": "scope"}
        self.review.return_value = ReviewDecision.model_validate({"followups": [followup]})
        result = self.flow().finish(findings, segments_for(findings))
        self.assertEqual(result.groups, [])
        self.assertTrue(result.message)
        self.research.collect.assert_not_called()
        followup["findingIds"] = [findings[0].id]
        self.review.return_value = ReviewDecision.model_validate({"followups": [followup]})
        self.flow().finish(findings, segments_for(findings))
        self.research.collect.assert_called_once()

    def test_cancelled_review_does_not_publish_groups(self):
        active = [True]
        flow = workflow.ArticleWorkflow(lambda: active[0])
        flow.records[RECORD.id] = RECORD
        findings = [finding(), finding("24")]
        self.review.side_effect = lambda *args, **kwargs: (active.__setitem__(0, False), decision(findings))[1]
        result = flow.finish(findings, segments_for(findings))
        self.assertEqual((result.findings, result.groups), ([], []))
        self.research.collect.assert_not_called()

    def test_context_overflow_is_explained_without_silently_truncating(self):
        findings = [finding(), finding("24")]
        segments = [*segments_for(findings), *[Segment(id=f"extra-{i}", text="x" * 6000) for i in range(14)]]
        result = self.flow().finish(findings, segments)
        self.assertEqual((result.findings, result.groups), ([], []))
        self.assertEqual(result.pending, findings)
        self.assertTrue(result.message)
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
        line = "This update documents sprint cooldown for PC." * 40
        excerpt = line + "\n" + line.replace("PC", "console") + "\n" + line.replace("PC", "mobile")
        self.research.collect.return_value = [
            RECORD.model_copy(update={"id": f"supplement-{i}", "excerpt": excerpt}) for i in range(8)
        ]
        result = self.flow().finish(findings, segments_for(findings))
        self.assertEqual((result.findings, result.groups), ([], []))
        self.assertEqual(result.pending, findings)
        self.assertTrue(result.message)
        self.assertEqual(self.review.call_count, 1)
