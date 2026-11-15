import unittest
from unittest.mock import patch

from backend import analysis, llm
from backend.evidence import Evidence
from backend.grounding import make_record, quote_exists


class GroundingTests(unittest.TestCase):
    def test_same_quote_different_problems_have_distinct_server_identities(self):
        common = dict(segmentId="p1", quote="冲刺", summary="冷却变化", affectedVersions="PC 1.8",
                      suggestion="等待6秒", evidenceUrl="https://example.com/update")
        first = analysis.Finding(**common)
        second = analysis.Finding(**{**common, "summary": "体力变化", "suggestion": "消耗15体力"})
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(first.id, analysis.Finding(**{**common, "id": "model-invented"}).id)

    def test_snapshot_identity_includes_content_and_provenance(self):
        item = Evidence(url="https://example.com/update", excerpt="冷却从10秒改为6秒")
        fetched = make_record(item, "fetched")
        self.assertEqual(fetched, make_record(item, "fetched"))
        self.assertNotEqual(fetched.id, make_record(item, "provided").id)
        self.assertNotEqual(fetched.id, make_record(item.model_copy(update={"excerpt": "另一条变化"}), "fetched").id)

    def test_quote_matching_allows_whitespace_but_not_rephrasing(self):
        self.assertTrue(quote_exists("cooldown 10 to 6", "PC 1.8: cooldown\n10\tto 6 seconds"))
        self.assertFalse(quote_exists("stamina 20 to 15", "cooldown 10 to 6"))
        self.assertFalse(quote_exists("  ", "cooldown 10 to 6"))

    def test_analysis_preserves_two_issues_at_same_location_and_private_snapshots(self):
        value = dict(segmentId="p1", quote="冲刺", summary="冷却变化", affectedVersions="PC 1.8",
                     suggestion="等待6秒", evidenceUrl="https://example.com/update")
        request = analysis.AnalysisRequest(sourceUrl="https://zhuanlan.zhihu.com/p/123",
            segments=[analysis.Segment(id="p1", text="冲刺冷却10秒，消耗20体力")],
            evidence=[Evidence(url=value["evidenceUrl"], excerpt="PC 1.8: cooldown 10 to 6")])
        with patch.object(llm, "model_settings", return_value=("url", "key", "model")), \
             patch.dict(analysis.os.environ, {}, clear=True), \
             patch.object(llm, "model_response", return_value=analysis.AnalysisResponse(findings=[
                 analysis.Finding(**value), analysis.Finding(**value),
                 analysis.Finding(**{**value, "summary": "体力变化", "suggestion": "消耗15体力"}),
             ])):
            result = analysis.analyze_segments(request)
        self.assertEqual(len(result.findings), 2)
        self.assertEqual(result.evidenceRecords[0].origin, "provided")
        self.assertNotIn("evidenceRecords", result.model_dump())


if __name__ == "__main__":
    unittest.main()
