from contextlib import ExitStack
from threading import Event
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from backend import fact_check
from backend.analysis import Finding, Segment
from backend.grounding import EvidenceRecord


def claim(segment_id="body", quote="BLG以3:0击败GEN", **changes):
    return {"statement": "2026全球总决赛决赛BLG以3:0击败GEN", "subject": "BLG与GEN决赛",
            "property": "比赛比分", "value": "BLG 3:0 GEN", "scope": "2026全球总决赛决赛",
            "query": "2026全球总决赛BLG GEN决赛官方赛果", "publiclyVerifiable": True,
            "occurrences": [{"segmentId": segment_id, "quote": quote}], **changes}


SOURCE = EvidenceRecord(id="e-score", url="https://lolesports.com/en-US/leagues/worlds",
                        excerpt="2026 Final: GEN 1 - 3 BLG", origin="fetched")


def verdict(**changes):
    return {"verdict": "contradicted", "explanation": "实际比分为BLG 3:1 GEN。",
            "publiclyVerifiable": True, "allOccurrencesMatch": True, "sourcesAgree": True,
            "sourceMatchesSubject": True,
            "evidenceId": SOURCE.id, "evidenceFragmentIds": [1], **changes}


class FactCheckTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(fact_check.llm, "model_settings", return_value=("base", "key", "model")))
        self.complete = stack.enter_context(patch.object(fact_check.llm, "complete_json"))
        self.sources = stack.enter_context(patch.object(fact_check, "collect_fact_sources", return_value=[SOURCE]))
        self.batches = [[Segment(id="body", text="BLG以3:0击败GEN。今晚我和女儿吃了饭。")]]

    def run_check(self, **kwargs):
        return fact_check.check_facts(self.batches, title="赛后讨论", **kwargs)

    def test_only_contradicted_public_fact_retains_evidence_and_exact_location(self):
        self.complete.side_effect = [{"claims": [claim(), claim(
            quote="今晚我和女儿吃了饭", publiclyVerifiable=False)]}, verdict()]
        checks, limited = self.run_check()
        self.assertFalse(limited)
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0].verdict, "contradicted")
        self.assertEqual(checks[0].occurrences[0].quote, "BLG以3:0击败GEN")
        self.assertEqual(checks[0].evidenceQuote, SOURCE.excerpt)
        self.assertEqual(self.sources.call_args.args[0], claim()["query"])

    def test_code_assignment_cannot_add_an_unstated_inplace_or_deprecation_claim(self):
        self.batches = [[Segment(id="body", text="df = df.append(new_rows, ignore_index=True)")]]
        unsupported = [
            claim(quote=self.batches[0][0].text, statement="append默认原地修改原始DataFrame",
                  directlySupportedByOriginal=False),
            claim(quote=self.batches[0][0].text, statement="append自1.4起弃用", property="弃用版本",
                  directlySupportedByOriginal=False),
        ]
        self.complete.return_value = {"claims": unsupported}
        checks, limited = self.run_check()
        self.assertEqual((checks, limited), ([], False))
        self.sources.assert_not_called()

    def test_source_cannot_turn_an_unstated_code_behavior_into_an_author_claim(self):
        quote = "df = df.append(new_rows, ignore_index=True)"
        self.batches = [[Segment(id="body", text=quote)]]
        candidate = claim(quote=quote, statement="append默认原地修改原始DataFrame")
        self.complete.side_effect = [{"claims": [candidate]}, verdict(directlySupportedByOriginal=False),
                                     {"asserted": False}]
        checks, limited = self.run_check()
        self.assertEqual((checks, limited), ([], False))
        self.sources.assert_called_once()

    def test_conflicting_original_judgments_do_not_drop_a_claim_the_evidence_refutes(self):
        text = "This year, Chinese athletes won 41 gold medals in Paris."
        self.batches = [[Segment(id="body", text=text)]]
        candidate = claim(quote=text, statement="China won 41 gold medals at Paris 2024",
                          subject="China", property="Gold medals", value=41, scope="Paris 2024")
        official = EvidenceRecord(id="medal-tally", url="https://www.olympic.cn/medal-tally",
                                  excerpt="中国体育代表团在巴黎奥运会上获得40枚金牌。", origin="fetched")
        self.sources.return_value = [official]
        self.complete.side_effect = [
            {"claims": [candidate]},
            verdict(directlySupportedByOriginal=False, evidenceId=official.id,
                    explanation="中国体育代表团获得40枚金牌。"),
            {"asserted": True},
        ]
        checks, limited = fact_check.check_facts(self.batches, title="2024 巴黎奥运会")
        self.assertFalse(limited)
        self.assertEqual([item.verdict for item in checks], ["contradicted"])
        self.assertEqual(checks[0].evidenceQuote, official.excerpt)
        self.assertEqual(self.complete.call_args.args[3], fact_check.ORIGINAL_PROMPT)
        self.assertNotIn("evidence", self.complete.call_args.args[4])

    def test_numeric_medal_claim_values_reach_source_lookup_and_review(self):
        text = "This year, Chinese athletes won 40 gold medals, 27 silver medals, and 24 bronze medals."
        self.batches = [[Segment(id="china-medals", text=text)]]
        counts = (("gold", 40), ("silver", 27), ("bronze", 24))
        candidates = [claim("china-medals", text, statement=f"China won {count} {kind} medals at Paris 2024",
                            subject="China", property=f"{kind} medals", value=count, scope="Paris 2024",
                            query=f"Paris 2024 China {kind} medals") for kind, count in counts]
        official = EvidenceRecord(id="olympic-medals", url="https://olympics.com/paris-2024/medals",
                                  excerpt="China won 40 gold, 27 silver and 24 bronze medals.", origin="fetched")
        self.sources.side_effect = lambda query, *_args, **_options: [official] if "gold" in query else []
        reviewed = []

        def complete(_base, _key, _model, prompt, payload, **_options):
            if prompt == fact_check.EXTRACT_PROMPT:
                return {"claims": candidates}
            reviewed.append(payload["statement"])
            return verdict(verdict="supported", evidenceId=official.id,
                           explanation="与官方奖牌统计一致。")

        self.complete.side_effect = complete
        checks, limited = fact_check.check_facts(self.batches, title="2024 巴黎奥运会")
        self.assertFalse(limited)
        self.assertEqual([item.verdict for item in checks], ["supported"] * 3)
        self.assertCountEqual(reviewed, [candidate["statement"] for candidate in candidates])
        self.assertEqual(self.sources.call_count, 3)
        self.assertEqual([fact_check.Claim.model_validate(candidate).value for candidate in candidates],
                         ["40", "27", "24"])

    def test_numeric_claim_value_normalization_keeps_invalid_types_rejected(self):
        self.assertEqual(fact_check.Claim.model_validate(claim(value=2.5)).value, "2.5")
        self.assertEqual(fact_check.Claim.model_validate(claim(value=False)).value, "false")
        for invalid in ([], {}, float("inf"), float("-inf"), float("nan")):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValidationError):
                    fact_check.Claim.model_validate(claim(value=invalid))

    def test_supported_claim_uses_same_original_location(self):
        self.batches[0][0].text = "BLG以3:1击败GEN"
        self.complete.side_effect = [{"claims": [claim(value="BLG 3:1 GEN", quote="BLG以3:1击败GEN",
                                                     statement="2026全球总决赛决赛BLG以3:1击败GEN")]},
                                     verdict(verdict="supported", explanation="与官方赛果一致。")]
        checks, _ = self.run_check()
        self.assertEqual(checks[0].verdict, "supported")
        self.assertEqual(checks[0].explanation, "与官方赛果一致。")

    def test_worlds_score_uses_team_order_and_requires_the_same_season(self):
        official = SOURCE.model_copy(update={
            "excerpt": "Worlds 2026 Final Trailer",
            "passages": ["GEN\n1\n3\nBLG\nWorlds • Finals\nBo5"],
        })
        with patch.object(fact_check, "fetch_reference", return_value=official) as fetch:
            self.assert_direct_score(fetch)
        different_season = official.model_copy(update={"excerpt": "Worlds 2025 Final Trailer"})
        self.sources.return_value = [different_season]
        line = self.batches[0][0].text
        self.complete.side_effect = [{"claims": [claim(quote=line, statement=line)]},
                                     verdict(verdict="unverified", evidenceId=None, evidenceFragmentIds=[])]
        with patch.object(fact_check, "fetch_reference", return_value=different_season):
            answers, _ = self.run_check()
        self.assertEqual([item.verdict for item in answers], ["unverified"])

    def assert_direct_score(self, fetch):
        for claimed, expected in (("3:1", "supported"), ("3:0", "contradicted")):
            with self.subTest(claimed=claimed):
                line = f"BLG在2026年英雄联盟全球总决赛决赛以{claimed}击败GEN。"
                self.batches[0][0].text = line
                self.complete.reset_mock()
                self.complete.return_value = {"claims": [claim(
                    quote=f"{claimed}击败GEN", statement=f"2026全球总决赛决赛BLG以{claimed}的比分击败GEN")]}
                answers, limited = self.run_check()
                self.assertEqual([item.verdict for item in answers], [expected])
                self.assertFalse(limited)
                self.complete.assert_called_once()  # 提取后按官方比分比较，无需模型判断比分顺序
        self.assertEqual(fetch.call_count, 2)
        self.sources.assert_not_called()

    def test_article_score_uses_team_order_with_regional_labels_and_separate_event_context(self):
        official = SOURCE.model_copy(update={"excerpt": "Worlds 2026 Final Trailer",
                                            "passages": ["GEN\n1\n3\nBLG\nWorlds • Finals\nBo5"]})
        for score, outcome in (("3:1", "supported"), ("3:0", "contradicted")):
            with self.subTest(score=score):
                quote = f"中国 LPL 赛区 BLG 战队以 {score} 击败韩国 LCK 赛区 GEN 战队"
                self.batches[0][0].text = ("背景：《英雄联盟》2026 全球总决赛冠亚军决赛正式落下帷幕，"
                                          f"{quote}，夺得 S16 全球总决赛冠军。")
                model_claim = claim(quote=quote, statement=f"BLG 战队以 {score} 击败 GEN 战队")
                self.complete.return_value = {"claims": [model_claim]}
                with patch.object(fact_check, "fetch_reference", return_value=official):
                    checks, limited = self.run_check()
                self.assertEqual([item.verdict for item in checks], [outcome])
                self.assertFalse(limited)
        self.sources.assert_not_called()

    def test_article_score_does_not_use_another_fact_or_a_hypothetical_score(self):
        score_line = "《英雄联盟》2026 全球总决赛冠亚军决赛落幕，BLG 战队以 3:1 击败 GEN 战队，夺得冠军。"
        score_quote = "BLG 战队以 3:1 击败 GEN 战队"
        for text, quote, statement in ((score_line, "夺得冠军", "BLG夺得冠军"),
                                       ("网传" + score_line, score_quote, "BLG以3:1击败GEN"),
                                       (score_line.replace("，夺得冠军", "的说法是假的"), score_quote, "BLG以3:1击败GEN"),
                                       (score_line, score_quote, "BLG在2025年英雄联盟全球总决赛决赛以3:1击败GEN")):
            with self.subTest(text=text, statement=statement):
                self.batches[0][0].text = text
                self.complete.side_effect = [{"claims": [claim(quote=quote, statement=statement)]},
                                             verdict(verdict="unverified", evidenceId=None, evidenceFragmentIds=[])]
                with patch.object(fact_check, "fetch_reference", return_value=None) as fetch:
                    checks, _ = self.run_check()
                if text != score_line:
                    fetch.assert_not_called()
                self.assertEqual([item.verdict for item in checks], ["unverified"])

    def test_grounded_scores_are_retained_when_extraction_times_out(self):
        self.batches = [[Segment(id="one", text="《英雄联盟》2026 全球总决赛冠亚军决赛结束，BLG以3:1击败GEN。"),
                         Segment(id="two", text="BLG在2026年英雄联盟全球总决赛决赛以3:1击败GEN。"),
                         Segment(id="wrong", text="《英雄联盟》2026 全球总决赛冠亚军决赛结束，BLG以3:0击败GEN。")]]
        official = SOURCE.model_copy(update={"excerpt": "Worlds 2026 Final Trailer",
                                            "passages": ["GEN\n1\n3\nBLG\nWorlds • Finals\nBo5"]})
        self.complete.side_effect = TimeoutError()
        with patch.object(fact_check, "fetch_reference", return_value=official) as fetch:
            with self.assertLogs("backend.fact_check", level="WARNING"):
                checks, limited = self.run_check()
        self.assertTrue(limited)
        fetch.assert_called_once()
        self.assertEqual([item.verdict for item in checks], ["supported", "contradicted"])
        self.assertEqual([part.segmentId for part in checks[0].occurrences], ["one", "two"])
        self.assertEqual([part.segmentId for part in checks[1].occurrences], ["wrong"])
        self.sources.assert_not_called()

    def test_verified_score_suppresses_conflicting_duplicate_but_preserves_history_claim(self):
        body = ("背景：《英雄联盟》2026 全球总决赛冠亚军决赛正式落下帷幕，\n"
                "中国 LPL 赛区 BLG 战队以 3:1 击败韩国 LCK 赛区 GEN 战队，夺得 S16 全球总决赛冠军。")
        heading = "1、S16 总决赛 BLG 3:1 击败 GEN，如何评价这场比赛？"
        self.batches = [[Segment(id="head", text=heading), Segment(id="body", text=body)]]
        duplicate = claim(statement="BLG 以 3:1 击败 GEN 夺得《英雄联盟》S16 全球总决赛冠军",
                          occurrences=[{"segmentId": "head", "quote": heading}, {"segmentId": "body", "quote": body}])
        history = claim(statement="BLG 以 3:1 击败 GEN 并夺得队史首冠", subject="history", quote=body)
        official = SOURCE.model_copy(update={"excerpt": "Worlds 2026", "passages": ["GEN\n1\n3\nBLG\nWorlds • Finals\nBo5"]})
        self.complete.side_effect = lambda _base, _key, _model, prompt, payload, **_options: (
            {"claims": [duplicate, history]} if prompt == fact_check.EXTRACT_PROMPT else
            verdict(verdict="unverified", evidenceId=None, evidenceFragmentIds=[])
            if payload["statement"] == history["statement"] else verdict())
        with patch.object(fact_check, "fetch_reference", return_value=official):
            checks, _ = self.run_check()
        self.assertEqual([item.verdict for item in checks], ["supported", "unverified"])
        self.assertEqual(checks[-1].statement, history["statement"])
        self.assertEqual([part.segmentId for part in checks[0].occurrences], ["body", "head"])

    def test_fetched_fragment_is_required_and_conflicts_remain_unverified(self):
        other = SOURCE.model_copy(update={"id": "other", "url": "https://example.com/details"})
        self.sources.return_value = [SOURCE, other]
        for change in ({"evidenceFragmentIds": [], "evidenceQuote": SOURCE.excerpt},
                       {"evidenceFragmentIds": [1, 999]}, {"evidenceFragmentIds": [1, 2]},
                       {"sourcesAgree": False}, {"sourceMatchesSubject": False}, {"evidenceId": "unknown"}):
            with self.subTest(change=change):
                self.complete.side_effect = [{"claims": [claim()]}, verdict(**change)]
                checks, limited = self.run_check()
                self.assertEqual(checks[0].verdict, "unverified")
                self.assertIsNone(checks[0].evidenceUrl)
                self.assertIsNone(checks[0].evidenceQuotes)
                self.assertTrue(limited)

    def test_pandas_return_value_citations_use_separate_unchanged_source_fragments(self):
        text = "The append method returns a new DataFrame."
        self.batches = [[Segment(id="body", text=text)]]
        candidate = claim(quote=text, statement=text, subject="DataFrame.append", property="returns",
                          value="new DataFrame", scope="pandas 1.5.3")
        first = "Append rows of other to the end of caller, returning a new object."
        second = "A new DataFrame consisting of the rows of caller and the rows of other."
        source = EvidenceRecord(id="pandas-return", origin="fetched",
                                url="https://pandas.pydata.org/pandas-docs/version/1.5.3/reference/api/pandas.DataFrame.append.html",
                                excerpt="pandas 1.5.3 documentation", passages=[f"{first}\nParameters\nReturns\n{second}"])
        self.sources.return_value = [source]
        for requested, expected in (([1], [first]), ([4, 1], [first, second])):
            with self.subTest(requested=requested):
                self.complete.side_effect = [
                    {"claims": [candidate]},
                    verdict(verdict="supported", evidenceId=source.id, evidenceFragmentIds=requested,
                            evidenceQuote=f"{first}\n{second}", explanation="旧版文档说明返回新对象。"),
                ]
                checks, limited = self.run_check()
                self.assertFalse(limited)
                self.assertEqual(checks[0].verdict, "supported")
                self.assertEqual(checks[0].evidenceUrl, source.url)
                self.assertEqual(checks[0].evidenceQuote, first)
                self.assertEqual(checks[0].evidenceQuotes, expected)
                fragments = self.complete.call_args.args[4]["evidence"][0]["fragments"]
                self.assertEqual(fragments[0], {"id": 1, "text": first})
                self.assertEqual(fragments[3], {"id": 4, "text": second})

    def test_directory_api_label_alone_cannot_certify_a_dataframe_definition(self):
        text = "DataFrame stores two-dimensional table data."
        self.batches = [[Segment(id="body", text=text)]]
        self.sources.return_value = [EvidenceRecord(id="directory", origin="fetched",
            url="https://pandas.pydata.org/pandas-docs/version/2.0/reference/frame.html",
            excerpt="DataFrame reference", passages=["pandas.DataFrame\npandas.DataFrame#"])]
        self.complete.side_effect = [{"claims": [claim(quote=text, statement=text,
            subject="pandas.DataFrame", property="purpose", value="two-dimensional table data")]}]
        checks, _ = self.run_check()
        self.assertEqual([item.verdict for item in checks], ["unverified"])
        self.assertIsNone(checks[0].evidenceQuote)
        self.complete.assert_called_once()

    def test_search_snippet_cannot_be_used_as_a_confirmed_source(self):
        self.sources.return_value = [SOURCE.model_copy(update={"origin": "search"})]
        self.complete.side_effect = [{"claims": [claim()]}]
        checks, _ = self.run_check()
        self.assertEqual(checks[0].verdict, "unverified")
        self.assertEqual(self.complete.call_count, 1)

    def test_unknown_and_ambiguous_original_quotes_are_rejected(self):
        self.batches[0][0].text = "BLG以3:0击败GEN；BLG以3:0击败GEN"
        self.complete.return_value = {"claims": [claim(), claim(segment_id="unknown"),
                                               claim(quote="not present")]}
        checks, limited = self.run_check()
        self.assertEqual(checks, [])
        self.assertTrue(limited)
        self.sources.assert_not_called()

    def test_same_fact_across_title_and_body_merges_but_different_attribute_stays_separate(self):
        self.batches = [[Segment(id="revisit-title", text="BLG以3:0击败GEN")], self.batches[0]]
        self.batches[1][0].text += "决赛耗时3小时。"
        duration = claim(property="比赛用时", value="3小时", statement="决赛耗时3小时", quote="决赛耗时3小时")
        self.complete.side_effect = [{"claims": [claim(segment_id="revisit-title")]},
                                     {"claims": [claim(), duration]}, verdict(), verdict()]
        checks, _ = self.run_check()
        self.assertEqual(len(checks), 2)
        self.assertEqual([part.segmentId for part in checks[0].occurrences], ["revisit-title", "body"])
        self.assertNotEqual(checks[0].id, checks[1].id)

    def test_semantically_mismatched_occurrences_are_never_confirmed_together(self):
        self.batches = [[Segment(id="one", text="claim one"), Segment(id="two", text="claim two")]]
        mixed = claim(occurrences=[{"segmentId": "one", "quote": "claim one"},
                                   {"segmentId": "two", "quote": "claim two"}])
        self.complete.side_effect = [{"claims": [mixed]}, verdict(allOccurrencesMatch=False)]
        checks, limited = self.run_check()
        self.assertTrue(limited)
        self.assertEqual([item.verdict for item in checks], ["unverified", "unverified"])
        self.assertEqual([len(item.occurrences) for item in checks], [1, 1])

    def test_no_claims_skips_research_and_private_verdict_is_discarded(self):
        self.complete.return_value = {"claims": []}
        self.assertEqual(self.run_check(), ([], False))
        self.sources.assert_not_called()
        self.complete.side_effect = [{"claims": [claim()]}, verdict(publiclyVerifiable=False)]
        self.assertEqual(self.run_check(), ([], False))

    def test_stop_and_provider_failure_report_incomplete_coverage(self):
        self.assertEqual(fact_check.check_facts(self.batches, title="", active=lambda: False), ([], True))
        self.complete.assert_not_called()
        self.complete.side_effect = HTTPException(502, "temporary")
        self.assertEqual(self.run_check(), ([], True))

    def test_extraction_timeout_retries_once_and_retains_source_checked_result(self):
        self.complete.side_effect = [TimeoutError(), {"claims": [claim()]}, verdict()]
        with self.assertLogs("backend.fact_check", level="WARNING") as logged:
            checks, limited = self.run_check()
        self.assertEqual([item.verdict for item in checks], ["contradicted"])
        self.assertFalse(limited)
        self.assertIn("timed out", logged.output[0])
        self.assertEqual([call.kwargs["timeout"] for call in self.complete.call_args_list[:2]], [15, 25])
        self.assertEqual([call.args[4]["maxClaims"] for call in self.complete.call_args_list[:2]], [12, 4])

    def test_extraction_retry_still_times_out_and_reports_incomplete_coverage(self):
        self.complete.side_effect = TimeoutError()
        with self.assertLogs("backend.fact_check", level="WARNING"):
            self.assertEqual(self.run_check(), ([], True))
        self.assertEqual(self.complete.call_count, 2)
        self.sources.assert_not_called()

    def test_later_batches_leave_time_to_verify_claims_after_a_retry(self):
        self.batches.extend([[Segment(id="two", text="第二段")], [Segment(id="three", text="第三段")]])
        clock = [0]

        def complete(_base, _key, _model, prompt, _payload, *, timeout):
            if prompt != fact_check.EXTRACT_PROMPT:
                return verdict()
            clock[0] += timeout
            if clock[0] == 15:
                raise TimeoutError()
            if clock[0] == 40:
                return {"claims": [claim()]}
            return {"claims": []}

        self.complete.side_effect = complete
        with patch.object(fact_check, "monotonic", side_effect=lambda: clock[0]):
            with self.assertLogs("backend.fact_check", level="WARNING"):
                checks, limited = self.run_check()
        self.assertEqual([call.kwargs["timeout"] for call in self.complete.call_args_list[:3]], [15, 25, 10])
        self.assertEqual([item.verdict for item in checks], ["contradicted"])
        self.assertTrue(limited)
        self.sources.assert_called_once()

    def test_slow_official_score_download_does_not_block_other_claim_sources(self):
        self.batches = [[Segment(id="score", text="《英雄联盟》2026 全球总决赛冠亚军决赛结束，\n"
                                                    "BLG以3:1击败GEN。")],
                        [Segment(id="news", text="公开说法一。公开说法二。公开说法三。公开说法四。")]]
        entered = Event()
        lookup_deadlines = []
        clock = [0]
        candidates = [claim("news", quote, subject=quote, statement=quote, query=quote)
                      for quote in ("公开说法一", "公开说法二", "公开说法三", "公开说法四")]

        def complete(_base, _key, _model, prompt, payload, *, timeout):
            if prompt == fact_check.EXTRACT_PROMPT:
                if payload["segments"][0]["id"] == "score":
                    clock[0] = 35
                    return {"claims": []}
                clock[0] += timeout
                return {"claims": candidates}
            return verdict(verdict="supported")

        def download(*_args, **_kwargs):
            self.assertTrue(entered.wait(3))
            clock[0] = 66
            return None

        def lookup(*_args, deadline, **_kwargs):
            lookup_deadlines.append(deadline)
            entered.set()
            return [SOURCE]

        self.complete.side_effect = complete
        self.sources.side_effect = lookup
        with patch.object(fact_check, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(fact_check, "fetch_reference", side_effect=download):
            with self.assertLogs("backend.fact_check", level="WARNING"):
                checks, limited = self.run_check()
        self.assertFalse(limited)
        self.assertEqual(lookup_deadlines, [85] * 4)
        self.assertEqual([item.verdict for item in checks], ["supported"] * 4)

    def test_lookup_begins_before_next_batch_and_keeps_later_occurrences(self):
        self.batches.append([Segment(id="two", text="BLG以3:0击败GEN")])
        started = Event()
        extraction = [0]

        def complete(_base, _key, _model, prompt, _payload, **_options):
            if prompt != fact_check.EXTRACT_PROMPT:
                return verdict()
            extraction[0] += 1
            if extraction[0] == 2:
                self.assertTrue(started.wait(2))
                return {"claims": [claim("two")]}
            return {"claims": [claim()]}

        def lookup(*_args, **_kwargs):
            started.set()
            return [SOURCE]

        self.complete.side_effect = complete
        self.sources.side_effect = lookup
        checks, limited = self.run_check()
        self.assertFalse(limited)
        self.sources.assert_called_once()
        self.assertEqual([part.segmentId for part in checks[0].occurrences], ["body", "two"])

    def test_fast_later_source_is_reviewed_first_but_results_keep_original_order(self):
        self.batches = [[Segment(id="first", text="第一条公开说法"), Segment(id="second", text="第二条公开说法")]]
        fast_reviewed = Event()
        candidates = [claim("first", "第一条公开说法", query="slow", subject="first"),
                      claim("second", "第二条公开说法", query="fast", subject="second")]

        def complete(_base, _key, _model, prompt, payload, **_options):
            if prompt == fact_check.EXTRACT_PROMPT:
                return {"claims": candidates}
            if payload["occurrences"][0]["segmentId"] == "second":
                fast_reviewed.set()
            return verdict(verdict="supported")

        def lookup(query, *_args, **_kwargs):
            if query == "slow":
                self.assertTrue(fast_reviewed.wait(2))
            return [SOURCE]

        self.complete.side_effect = complete
        self.sources.side_effect = lookup
        checks, limited = self.run_check()
        self.assertTrue(fast_reviewed.is_set())
        self.assertFalse(limited)
        self.assertEqual([item.occurrences[0].segmentId for item in checks], ["first", "second"])

    def test_version_route_missing_invalid_or_failed_keeps_every_segment(self):
        for response in ({"claims": []}, {"claims": [], "versionSegmentIds": "body"},
                         {"claims": [], "versionSegmentIds": ["missing"]}, HTTPException(502, "temporary")):
            with self.subTest(response=response):
                self.complete.side_effect = [response] if isinstance(response, Exception) else None
                self.complete.return_value = response
                selected = []
                with self.assertLogs("backend.fact_check", level="WARNING") if isinstance(response, Exception) else ExitStack():
                    fact_check.check_facts(self.batches, title="", resolve_version_findings=lambda ids: selected.append(ids) or [])
                self.assertEqual(selected, [{"body"}])
        self.complete.side_effect = None
        self.complete.return_value = {"claims": [], "versionSegmentIds": []}
        selected = []
        fact_check.check_facts(self.batches, title="", resolve_version_findings=lambda ids: selected.append(ids) or [])
        self.assertEqual(selected, [set()])

    def test_same_version_issue_is_replaced_only_after_independent_source_verification(self):
        old = Finding(segmentId="body", quote="df.append(new_row)", summary="DataFrame.append已移除",
                      affectedVersions="pandas 2.0+", suggestion="使用pd.concat",
                      evidenceUrl="https://pandas.pydata.org/docs/whatsnew/v2.0.0.html#removed")
        self.batches = [[Segment(id="body", text="调用df.append(new_row)添加一行。")]]
        api_claim = claim(subject="pandas.DataFrame.append", property="可用性", value="可用",
                          scope="pandas 2.0+", statement="pandas 2.0可以调用df.append(new_row)",
                          quote="调用df.append(new_row)添加一行")
        source = SOURCE.model_copy(update={"url": old.evidenceUrl,
            "excerpt": "Removed deprecated DataFrame.append(); use concat instead."})
        self.sources.return_value = [source]
        self.complete.side_effect = [{"claims": [api_claim]}, verdict(
            duplicateOf=[old.id], explanation="DataFrame.append已被移除，应使用pd.concat。")]
        checks, _ = self.run_check(known_findings=[old])
        self.assertEqual(checks[0].replacesFindingIds, [old.id])
        self.assertEqual(len(checks[0].occurrences), 2)
        self.assertNotIn("replacesFindingIds", checks[0].model_dump())
        extracted_payload = self.complete.call_args_list[0].args[4]
        self.assertEqual(extracted_payload["knownFindings"][0]["id"], old.id)
        verified_payload = self.complete.call_args_list[1].args[4]
        self.assertEqual(verified_payload["knownFindings"][0]["quote"], old.quote)

    def test_multiple_certified_locations_replace_only_overlapping_same_source_findings(self):
        def previous(segment_id, quote, **changes):
            data = dict(segmentId=segment_id, quote=quote, summary="旧方法已移除",
                        affectedVersions="2.0+", suggestion="改用新方法", evidenceUrl=str(SOURCE.url))
            return Finding(**(data | changes))
        self.batches = [[Segment(id="one", text="df.append(a)，费用是10元。"),
                         Segment(id="two", text="df.append(b)")]]
        one = previous("one", "df.append(a)")
        two = previous("two", "df.append(b)", evidenceUrl=str(SOURCE.url) + "#other-section")
        other_fact = previous("one", "费用是10元", summary="价格已调整")
        wrong_source = previous("one", "df.append(a)", evidenceUrl="https://docs.python.org/3/")
        api_claim = claim(occurrences=[{"segmentId": "one", "quote": one.quote},
                                       {"segmentId": "two", "quote": two.quote}])
        self.complete.side_effect = [{"claims": [api_claim]}, verdict(duplicateOf=[
            one.id, two.id, other_fact.id, wrong_source.id, "invented", one.id])]
        checks, _ = self.run_check(known_findings=[one, two, other_fact, wrong_source])
        self.assertEqual(checks[0].replacesFindingIds, [one.id, two.id])
        self.assertEqual(len(checks[0].occurrences), 2)

    def test_unrelated_or_unconfirmed_findings_remain_independent(self):
        previous = Finding(segmentId="body", quote="BLG以3:0击败GEN", summary="另一个属性变化",
                           affectedVersions="2026", suggestion="单独修改", evidenceUrl=SOURCE.url)
        for changes in ({"duplicateOf": []}, {"verdict": "supported", "duplicateOf": [previous.id]},
                        {"sourcesAgree": False, "duplicateOf": [previous.id]},
                        {"sourceMatchesSubject": False, "duplicateOf": [previous.id]},
                        {"evidenceFragmentIds": [999], "duplicateOf": [previous.id]}):
            with self.subTest(changes=changes):
                self.complete.side_effect = [{"claims": [claim()]}, verdict(**changes)]
                checks, _ = self.run_check(known_findings=[previous])
                self.assertEqual(checks[0].replacesFindingIds, [])


if __name__ == "__main__":
    unittest.main()
