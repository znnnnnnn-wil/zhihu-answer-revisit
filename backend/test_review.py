import unittest
from unittest.mock import patch

from fastapi import HTTPException

from backend import llm, review
from backend.analysis import Finding, Segment
from backend.grounding import EvidenceRecord


URL = "https://game.example/patch/1.8"
TEXT = "PC 1.8: sprint cooldown changed from 10 to 6 seconds. Stamina cost changed from 20 to 15."


def finding(identity, quote=None, **changes):
    quote = quote or {"F1": "cooldown 10", "F2": "wait 10", "F3": "stamina 20"}.get(identity, "same quote")
    return Finding(segmentId="step", quote=quote, summary="旧数值 " + identity, affectedVersions="PC 1.8+",
                   suggestion="更新冷却时间", evidenceUrl=URL, **changes)


def record(identity="E1", origin="fetched", **changes):
    return EvidenceRecord(id=identity, url=URL, excerpt=TEXT, origin=origin, **changes)


def group(members=None, citations=None, **changes):
    ids = {key: finding(key).id for key in ("F1", "F2", "F3")}
    members = [ids.get(key, key) for key in (members or ["F1", "F2"])]
    return {"subject": "冲刺", "aspect": "冷却", "change": "10秒变为6秒", "scope": "PC 1.8+",
            "summary": "PC 1.8 缩短冲刺冷却", "affectedVersions": "PC 1.8+", "findingIds": members,
            "citations": citations or [{"evidenceId": "E1", "quote": "PC 1.8: sprint cooldown changed from 10 to 6 seconds."}],
            **changes}


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.findings = [finding("F1"), finding("F2", "wait 10"), finding("F3", "stamina 20")]

    def validate(self, groups, records=None, findings=None):
        decision = review.ReviewDecision.model_validate({"groups": groups})
        return review.validate_groups(decision, findings or self.findings, records or [record()])

    def test_group_preserves_member_identity_and_leaves_other_problem_alone(self):
        groups = self.validate([group()])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].findingIds, [item.id for item in self.findings[:2]])
        self.assertEqual([item.quote for item in self.findings], ["cooldown 10", "wait 10", "stamina 20"])
        self.assertEqual(groups[0].id, self.validate([group(["F2", "F1"])])[0].id)

    def test_same_original_quote_can_have_distinct_problem_ids(self):
        findings = [finding("F1", "same quote"), finding("F2", "same quote"), finding("F3", "same quote"), finding("F4", "same quote")]
        groups = self.validate([group([item.id for item in findings[:2]]),
                                group([item.id for item in findings[2:]], aspect="体力", change="20变15")], findings=findings)
        self.assertEqual(len(groups), 2)
        self.assertNotEqual(groups[0].id, groups[1].id)

    def test_unknown_and_duplicate_members_reject_whole_proposal(self):
        self.assertEqual(self.validate([group(["F1", "unknown"])]), [])
        self.assertEqual(self.validate([group(["F1", "F1"])]), [])
        self.assertEqual(self.validate([group(), group(["F2", "F3"])]), [])

    def test_valid_group_suggestion_is_trimmed_without_replacing_member_suggestions(self):
        original_suggestions = [item.suggestion for item in self.findings]
        groups = self.validate([group(suggestion=" \n PC 1.8 起，等待 6 秒后再使用冲刺。  ")])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].suggestion, "PC 1.8 起，等待 6 秒后再使用冲刺。")
        self.assertEqual([item.suggestion for item in self.findings], original_suggestions)

    def test_confirmation_identity_uses_official_attribute_across_model_wording_and_members(self):
        evidence = record(passages=[TEXT])
        selector = {"evidenceId": "E1", "quote": "sprint cooldown"}
        first = self.validate([group(confirmationIdentity=selector)], [evidence])[0]
        changed = [finding("F1").model_copy(update={"summary": "新的说明", "suggestion": "新的改法"}),
                   finding("F4", "wait ten seconds"), finding("F5", "cooldown is ten")]
        proposal = group([item.id for item in changed], subject="Sprint skill", aspect="cooldown duration",
                         change="10 to 6 seconds", scope="PC v1.8 onwards", summary="Another heading",
                         suggestion="Another fix", confirmationIdentity={"evidenceId": "E1", "quote": "sprint\n cooldown"},
                         citations=[{"evidenceId": "E1", "quote": TEXT}])
        second = self.validate([proposal], [evidence], changed)[0]
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(first.confirmationKey, second.confirmationKey)

    def test_confirmation_identity_keeps_different_attributes_in_one_official_sentence_separate(self):
        evidence = record(passages=[TEXT])
        cooldown = group(citations=[{"evidenceId": "E1", "quote": TEXT}],
                         confirmationIdentity={"evidenceId": "E1", "quote": "sprint cooldown"})
        stamina = group(citations=[{"evidenceId": "E1", "quote": TEXT}],
                        confirmationIdentity={"evidenceId": "E1", "quote": "Stamina cost"})
        first = self.validate([cooldown], [evidence])[0]
        second = self.validate([stamina], [evidence])[0]
        self.assertNotEqual(first.confirmationKey, second.confirmationKey)

    def test_invalid_confirmation_selector_preserves_group_with_conservative_identity(self):
        evidence = record(passages=[TEXT])
        baseline = self.validate([group()], [evidence])[0]
        for selector in (None, {}, {"evidenceId": "E1", "quote": "invented cooldown"},
                         {"evidenceId": "unknown", "quote": "sprint cooldown"},
                         {"evidenceId": "E1", "quote": "Stamina cost"},
                         {"evidenceId": "E1", "quote": "x" * 2001}):
            with self.subTest(selector=selector):
                groups = self.validate([group(confirmationIdentity=selector)], [evidence])
                self.assertEqual(len(groups), 1)
                self.assertEqual(groups[0].confirmationKey, baseline.confirmationKey)
        selector = {"evidenceId": "E1", "quote": "sprint cooldown"}
        canonical = self.validate([group(confirmationIdentity=selector)], [evidence])[0]
        self.assertNotEqual(canonical.confirmationKey, baseline.confirmationKey)
        legacy = self.validate([group(confirmationIdentity=selector)])[0]
        self.assertEqual(legacy.confirmationKey, baseline.confirmationKey)

    def test_optional_invalid_suggestion_does_not_discard_a_valid_group(self):
        for suggestion in (None, " \n ", [], {"fix": "等待 6 秒"}, 42, "x" * 2501):
            with self.subTest(suggestion_type=type(suggestion)):
                groups = self.validate([group(suggestion=suggestion)])
                self.assertEqual(len(groups), 1)
                self.assertIsNone(groups[0].suggestion)

    def test_only_fetched_text_can_establish_group(self):
        for origin in ("provided", "builtin", "search"):
            with self.subTest(origin=origin):
                self.assertEqual(self.validate([group()], [record(origin=origin)]), [])

    def test_unresolved_followup_cannot_also_establish_a_group(self):
        decision = review.ReviewDecision.model_validate({"groups": [group()], "followups": [
            {"findingIds": [self.findings[0].id], "query": "PC or mobile", "hosts": ["game.example"],
             "reason": "适用平台尚未确认"}]})
        self.assertEqual(review.validate_groups(decision, self.findings, [record()]), [])

    def test_quote_presence_normalizes_only_whitespace(self):
        proposal = group(citations=[{"evidenceId": "E1", "quote": "PC 1.8:\n sprint cooldown changed from 10 to 6 seconds."}])
        self.assertEqual(len(self.validate([proposal])), 1)
        for citation in ({"evidenceId": "unknown", "quote": TEXT}, {"evidenceId": "E1", "quote": "cooldown changed from 10 to 5"}):
            self.assertEqual(self.validate([group(citations=[citation])]), [])

    def test_citation_must_match_one_body_passage(self):
        title = "PC 1.8 Balance Changes"
        cooldown = "Sprint cooldown changed from 10 to 6 seconds."
        stamina = "Stamina cost changed from 20 to 15."
        evidence = record(passages=[cooldown, stamina]).model_copy(update={
            "excerpt": "\n".join((title, cooldown, stamina)),
        })
        proposal = group(citations=[{"evidenceId": "E1", "quote": cooldown}])
        self.assertEqual(len(self.validate([proposal], [evidence])), 1)
        for quote in (title, f"{cooldown}\n{stamina}"):
            with self.subTest(quote=quote):
                proposal = group(citations=[{"evidenceId": "E1", "quote": quote}])
                self.assertEqual(self.validate([proposal], [evidence]), [])

    def test_oversized_quote_does_not_discard_other_group(self):
        findings = [*self.findings, finding("F4", "stamina cost 20")]
        oversized = group([item.id for item in findings[2:]],
                          citations=[{"evidenceId": "E1", "quote": "x" * 2001}])
        groups = self.validate([oversized, group()], findings=findings)
        self.assertEqual([item.findingIds for item in groups], [[item.id for item in findings[:2]]])

    def test_every_member_requires_matching_source_citation(self):
        other = "https://game.example/console/1.8"
        findings = [self.findings[0], self.findings[1].model_copy(update={"evidenceUrl": other})]
        self.assertEqual(self.validate([group()], findings=findings), [])

    def test_review_model_reads_member_context_and_can_request_specific_followup(self):
        response = {"groups": [group()], "followups": [{"findingIds": [self.findings[2].id], "query": "PC 1.8 sprint stamina",
                                                       "hosts": ["game.example"], "reason": "缺少体力公告上下文"}]}
        with patch.object(llm, "model_response", return_value=review.ReviewDecision.model_validate(response)) as model:
            decision = review.review_findings(self.findings, [record()], [Segment(id="step", text="all context"),
                                                                           Segment(id="other", text="unrelated")],
                                              settings=("base", "key", "model"))
        payload = model.call_args.args[-1]
        self.assertEqual(payload["segments"], [{"id": "step", "text": "all context"},
                                              {"id": "other", "text": "unrelated"}])
        self.assertEqual(decision.followups[0].findingIds, [self.findings[2].id])
        self.assertEqual(len(review.validate_groups(decision, self.findings, [record()])), 1)

    def test_conflicting_snapshot_identity_cannot_supply_group_evidence(self):
        conflicting = record().model_copy(update={"excerpt": "different snapshot"})
        self.assertEqual(self.validate([group()], [record(), conflicting]), [])
        self.assertEqual(len(self.validate([group()], [record(), record()])), 1)

    def test_model_failure_is_visible_to_orchestrator_for_fallback(self):
        with patch.object(llm, "model_response", side_effect=HTTPException(502, "unavailable")):
            with self.assertRaises(HTTPException):
                review.review_findings(self.findings, [record()], [], settings=("base", "key", "model"))

    def test_budget_overflow_and_empty_input_skip_model(self):
        with patch.object(llm, "model_response") as model:
            self.assertEqual(review.review_findings([], [record()], []).groups, [])
            self.assertEqual(review.review_findings(self.findings * 30, [record()], []).groups, [])
            huge = [record().model_copy(update={"excerpt": "x" * 80001})]
            segments = [Segment(id=str(index), text="x" * 6000) for index in range(14)]
            self.assertEqual(review.review_findings(self.findings, huge, segments).groups, [])
            model.assert_not_called()

    def test_singleton_reads_user_environment_and_numbered_source_body(self):
        evidence = record(passages=["sprint.cooldown\nSprint cooldown changed from 10 to 6 seconds."])
        decision = review.ReviewDecision(verdicts=[review.FindingVerdict(
            findingId=self.findings[0].id, verdict="confirmed", fragmentIds=[1], actual="10", expected="6")])
        segments = [Segment(id="step", text="click sprint; cooldown 10")]
        with patch.object(llm, "model_response", return_value=decision) as model:
            result = review.review_findings(self.findings[:1], [evidence], segments, settings=("base", "key", "model"),
                                            target_environment="PC 1.8")
        payload = model.call_args.args[-1]
        self.assertEqual(payload["targetEnvironment"], "PC 1.8")
        self.assertEqual(payload["findings"][0]["summary"], self.findings[0].summary)
        self.assertEqual(payload["findings"][0]["suggestion"], self.findings[0].suggestion)
        self.assertEqual(payload["evidence"][0]["fragments"], [
            {"id": 1, "text": "Sprint cooldown changed from 10 to 6 seconds."}])
        confirmed, pending, citations = review.validate_findings(result, self.findings[:1], [evidence], segments)
        self.assertEqual(confirmed, self.findings[:1])
        self.assertEqual(pending, [])
        self.assertEqual(citations[self.findings[0].id][0].quote, "Sprint cooldown changed from 10 to 6 seconds.")

    def test_short_request_ids_restore_verdicts_groups_and_followups(self):
        response = review.ReviewDecision.model_validate({
            "verdicts": [{"findingId": "F1", "verdict": "confirmed", "fragmentIds": [1],
                          "actual": "10", "expected": "6"}],
            "groups": [{**group(), "findingIds": ["F1", "F2"]}],
            "followups": [{"findingIds": ["F3"], "query": "PC scope", "hosts": ["game.example"],
                          "reason": "缺少平台说明"}],
        })
        with patch.object(llm, "model_response", return_value=response) as model:
            result = review.review_findings(self.findings, [record()], [], settings=("base", "key", "model"))
        self.assertEqual([item["id"] for item in model.call_args.args[-1]["findings"]], ["F1", "F2", "F3"])
        self.assertEqual(result.verdicts[0].findingId, self.findings[0].id)
        self.assertEqual(result.groups[0].findingIds, [item.id for item in self.findings[:2]])
        self.assertEqual(result.followups[0].findingIds, [self.findings[2].id])

    def test_invalid_or_unresolved_verdict_keeps_candidate_pending(self):
        item = self.findings[0]
        segments = [Segment(id="step", text="cooldown 10")]
        valid = {"findingId": item.id, "verdict": "confirmed", "fragmentIds": [1], "actual": "10", "expected": "6"}
        wrong_source = EvidenceRecord(id="E2", url="https://game.example/console/1.8", excerpt=TEXT, origin="fetched")
        followup = {"findingIds": [item.id], "query": "PC 1.8", "reason": "无法判断版本范围", "hosts": ["game.example"]}
        cases = [
            ({"verdicts": []}, [record()], segments),
            ({"verdicts": [valid, {**valid, "verdict": "dismissed", "fragmentIds": []}]}, [record()], segments),
            ({"verdicts": [valid, {**valid, "verdict": "unexpected"}]}, [record()], segments),
            ({"verdicts": [{**valid, "fragmentIds": [True]}]}, [record()], segments),
            ({"verdicts": [{**valid, "fragmentIds": [1, 5]}]}, [record()], segments),
            ({"verdicts": [{**valid, "expected": "no performance improvement"}]}, [record()], segments),
            ({"verdicts": [valid]}, [record(origin="search"), wrong_source], segments),
            ({"verdicts": [valid]}, [record(passages=[])], segments),
            ({"verdicts": [valid]}, [record()], [Segment(id="not-step", text="cooldown 10")]),
            ({"verdicts": [valid], "followups": [followup]}, [record()], segments),
        ]
        for response, records, original in cases:
            with self.subTest(response=response, records=records, original=original):
                decision = review.ReviewDecision.model_validate(response)
                self.assertEqual(review.validate_findings(decision, [item], records, original), ([], [item], {}))

    def test_only_confirmed_members_can_supply_group_citations(self):
        first, second, correct = self.findings
        segments = [Segment(id="step", text="cooldown 10, wait 10, stamina 20")]
        evidence = record(passages=["Sprint cooldown changed from 10 to 6 seconds."])
        decision = review.ReviewDecision.model_validate({
            "verdicts": [
                {"findingId": first.id, "verdict": "confirmed", "fragmentIds": [1], "actual": "10", "expected": "6"},
                {"findingId": second.id, "verdict": "confirmed", "fragmentIds": [1], "actual": "10", "expected": "6"},
                {"findingId": correct.id, "verdict": "dismissed", "fragmentIds": []},
            ],
            "groups": [group(citations=[{"evidenceId": "invented", "quote": "invented"}]), group(["F2", "F3"])],
        })
        confirmed, pending, citations = review.validate_findings(decision, self.findings, [evidence], segments)
        self.assertEqual(confirmed, [first, second])
        self.assertEqual(pending, [])
        groups = review.validate_groups(decision, confirmed, [evidence], support_by_finding_id=citations)
        self.assertEqual([item.findingIds for item in groups], [[first.id, second.id]])
        self.assertEqual([item.quote for item in groups[0].citations], ["Sprint cooldown changed from 10 to 6 seconds."])


if __name__ == "__main__":
    unittest.main()
