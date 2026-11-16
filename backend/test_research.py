import unittest
from unittest.mock import patch

from fastapi import HTTPException

from backend import research
from backend.analysis import Segment
from backend.evidence import Evidence
from backend.grounding import make_record


URL = "https://docs.python.org/3/whatsnew/3.10.html"
SEED = make_record(Evidence(url=URL, excerpt="reader text"), "provided")
FETCHED = make_record(Evidence(url=URL, excerpt="actual downloaded text"), "fetched")
SEGMENTS = [Segment(id="step", text="collections.Iterable")]


def plan(query="", **changes):
    return research.ResearchPlan(queries=[{"query": query, "hosts": ["docs.python.org"]}] if query else [], **changes)


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.fetch = patch.object(research, "fetch_reference", return_value=FETCHED).start()
        self.search = patch.object(research, "search_evidence", return_value=([], False)).start()
        self.model = patch.object(research.llm, "model_response", return_value=plan(done=True)).start()
        self.addCleanup(patch.stopall)

    def agent(self, **changes):
        return research.ResearchAgent(settings=("base", "key", "model"), **changes)

    def test_without_search_secret_reads_seed_and_cached_fetch_beats_reader_text(self):
        agent = self.agent()
        self.assertEqual(agent.collect(SEGMENTS, [SEED]), [FETCHED])
        self.assertEqual(agent.collect(SEGMENTS, [SEED]), [FETCHED])
        self.fetch.assert_called_once()
        self.model.assert_not_called()
        self.search.assert_not_called()

    def test_model_can_continue_from_search_feedback_then_stop(self):
        result = Evidence(url=URL, excerpt="search excerpt")
        self.model.side_effect = [plan("collections Iterable removed"), plan(done=True)]
        self.search.return_value = ([result], False)
        agent = self.agent(secret="fixture")
        self.assertEqual(agent.collect(SEGMENTS, []), [FETCHED])
        second_payload = self.model.call_args.args[-1]
        self.assertEqual(second_payload["evidence"][0]["origin"], "fetched")
        self.assertEqual(agent.planner_count, 2)
        self.assertEqual(self.search.call_count, 1)
        self.assertTrue(all(call.kwargs["timeout"] <= 10 for call in self.model.call_args_list))

    def test_done_plan_and_review_followup_are_forwarded(self):
        agent = self.agent(secret="fixture")
        followup = {"findingIds": ["F1"], "query": "PC 1.8 sprint cooldown", "hosts": ["game.example"], "reason": "平台不明"}
        agent.collect(SEGMENTS, [], [followup])
        self.assertEqual(self.model.call_args.args[-1]["followups"], [followup])
        self.model.assert_called_once()

    def test_model_can_select_known_source_id_for_reading(self):
        # Read failure is cached across rounds; it never becomes a fabricated fetched record.
        self.fetch.return_value = None
        self.model.return_value = plan(readEvidenceIds=[SEED.id, "invented"], done=True)
        agent = self.agent(secret="fixture")
        self.assertEqual(agent.collect(SEGMENTS, [SEED]), [SEED])
        self.fetch.assert_called_once()
        self.assertTrue(agent.failed)

    def test_followup_can_reselect_fetched_source_with_targeted_hint(self):
        relevant = make_record(Evidence(url=URL, excerpt="collections.Iterable was removed"), "fetched")
        self.fetch.side_effect = [FETCHED, relevant]
        self.model.return_value = plan(done=True)
        agent = self.agent(secret="fixture")
        self.assertEqual(agent.collect(SEGMENTS, [SEED]), [FETCHED])
        self.model.return_value = plan(readEvidenceIds=[FETCHED.id], done=True)
        followup = {"findingIds": ["F1"], "query": "collections.Iterable removed",
                    "hosts": ["docs.python.org"], "reason": "缺少移除原句"}

        self.assertEqual(agent.collect(SEGMENTS, [], [followup]), [relevant])
        self.assertEqual(agent.read_count, 2)
        self.assertFalse(agent.exhausted)
        item, hint = self.fetch.call_args.args
        self.assertTrue(hint.startswith(followup["query"]))
        self.assertTrue(item.excerpt.startswith(followup["query"]))
        self.assertNotIn("actual downloaded text", item.excerpt)

    def test_failed_followup_keeps_fetched_evidence_and_does_not_repeat_same_read(self):
        self.fetch.side_effect = [FETCHED, None]
        self.model.return_value = plan(done=True)
        agent = self.agent(secret="fixture")
        agent.collect(SEGMENTS, [SEED])
        self.model.return_value = plan(readEvidenceIds=[FETCHED.id], done=True)
        followup = {"findingIds": ["F1"], "query": "collections.Iterable removed",
                    "hosts": ["docs.python.org"], "reason": "缺少原句"}
        for _ in range(2):
            self.assertEqual(agent.collect(SEGMENTS, [], [followup]), [FETCHED])
        self.assertEqual(self.fetch.call_count, 2)
        self.assertTrue(agent.failed)

    def test_followup_reread_still_obeys_shared_read_limit(self):
        self.model.return_value = plan(done=True)
        agent = self.agent(secret="fixture", max_reads=1)
        agent.collect(SEGMENTS, [SEED])
        self.model.return_value = plan(readEvidenceIds=[FETCHED.id], done=True)
        followup = {"findingIds": ["F1"], "query": "collections.Iterable removed",
                    "hosts": ["docs.python.org"], "reason": "缺少原句"}
        self.assertEqual(agent.collect(SEGMENTS, [], [followup]), [FETCHED])
        self.assertEqual(self.fetch.call_count, 1)
        self.assertTrue(agent.exhausted)

    def test_search_and_planner_limits_are_shared_across_batches(self):
        self.model.side_effect = [plan(f"query {index}") for index in range(10)]
        agent = self.agent(secret="fixture")
        for _ in range(4):
            agent.collect(SEGMENTS, [])
        self.assertEqual(self.model.call_count, 6)
        self.assertEqual(self.search.call_count, 4)
        self.assertTrue(agent.exhausted)

    def test_query_cache_and_read_budget_include_failures(self):
        self.fetch.return_value = None
        self.model.return_value = plan("same query")
        agent = self.agent(secret="fixture", max_reads=1)
        seeds = [SEED, make_record(Evidence(url=URL + "?other", excerpt="other"), "search")]
        agent.collect(SEGMENTS, seeds)
        agent.collect(SEGMENTS, seeds)
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(self.search.call_count, 1)
        self.assertTrue(agent.exhausted)

    def test_reader_text_cannot_override_server_search_or_builtin_snapshot(self):
        self.fetch.return_value = None
        self.model.return_value = plan("query", done=True)
        server = make_record(Evidence(url=URL, excerpt="server search"), "search")
        self.search.return_value = ([Evidence(url=URL, excerpt=server.excerpt)], False)
        agent = self.agent(secret="fixture")
        self.assertEqual(agent.collect(SEGMENTS, [SEED]), [server])
        self.assertEqual(agent.collect(SEGMENTS, [SEED]), [server])
        builtin = make_record(Evidence(url=URL, excerpt="curated summary"), "builtin")
        self.assertEqual(agent.collect(SEGMENTS, [SEED, builtin]), [builtin])

    def test_cancellation_before_or_during_call_stops_further_external_work(self):
        active = [False]
        agent = self.agent(secret="fixture", active=lambda: active[0])
        agent.collect(SEGMENTS, [SEED])
        self.fetch.assert_not_called()
        self.model.assert_not_called()
        self.assertTrue(agent.stopped)
        active[0] = True
        agent = self.agent(secret="fixture", active=lambda: active[0])
        self.fetch.side_effect = lambda *args: (active.__setitem__(0, False), FETCHED)[1]
        self.assertEqual(agent.collect(SEGMENTS, [SEED]), [SEED])
        self.model.assert_not_called()
        self.assertTrue(agent.stopped)

    def test_untrusted_queries_and_expired_deadline_do_not_call_tools(self):
        self.model.return_value = research.ResearchPlan(queries=[{"query": "query", "hosts": ["untrusted.example"]}], done=True)
        self.agent(secret="fixture").collect(SEGMENTS, [])
        self.search.assert_not_called()
        self.model.reset_mock()
        agent = self.agent(secret="fixture", deadline_seconds=0)
        agent.collect(SEGMENTS, [SEED])
        self.fetch.assert_not_called()
        self.model.assert_not_called()
        self.assertTrue(agent.exhausted)

    def test_search_or_model_failure_preserves_existing_records(self):
        self.fetch.return_value = None
        self.search.side_effect = OSError("unavailable")
        self.model.return_value = plan("query", done=True)
        agent = self.agent(secret="fixture")
        self.assertEqual(agent.collect(SEGMENTS, [SEED]), [SEED])
        self.assertTrue(agent.failed)
        self.model.side_effect = HTTPException(502, "unavailable")
        agent = self.agent(secret="fixture")
        self.assertEqual(agent.collect(SEGMENTS, [SEED]), [SEED])
        self.assertTrue(agent.failed)


if __name__ == "__main__":
    unittest.main()
