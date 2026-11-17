from contextlib import ExitStack
from email.message import Message
from io import BytesIO
from time import monotonic
import unittest
from unittest.mock import patch

from backend import evidence, fact_sources, reference_fetch
from backend.evidence import Evidence
from backend.grounding import make_record


SOURCE = Evidence(url="https://lolesports.com/en-US/leagues/worlds", excerpt="Search summary")
PUBLIC = [(2, 1, 6, "", ("93.184.215.14", 443))]


class FactSourceTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.settings = stack.enter_context(patch.object(fact_sources.llm, "model_settings", return_value=("a", "b", "c")))
        self.choose = stack.enter_context(patch.object(
            fact_sources.llm, "model_response", return_value=fact_sources.SourceHosts(hosts=["lolesports.com"])))
        self.choose.side_effect = lambda schema, *_args, **_options: (
            fact_sources.SourceFollowup() if schema is fact_sources.SourceFollowup else self.choose.return_value)
        self.search = stack.enter_context(patch.object(fact_sources, "search_evidence", return_value=([SOURCE], False)))
        self.read = stack.enter_context(patch.object(fact_sources, "fetch_reference",
            return_value=make_record(Evidence(url=SOURCE.url, excerpt="GEN 1 3 BLG Worlds Finals"), "fetched")))

    def collect(self, **changes):
        return fact_sources.collect_fact_sources("Worlds 2026 final BLG GEN", "Worlds Finals BLG GEN",
                                                 **({"secret": "fixture", "deadline": monotonic() + 60} | changes))

    def test_chinese_news_identifiers_do_not_reject_english_official_record(self):
        record = make_record(Evidence(url="https://olympics.com/medals", excerpt="China won 40 gold medals"), "fetched")
        self.assertEqual(fact_sources._relevant_records([record], ["中国", "巴黎奥运会"]), [record])

    def test_validated_official_api_page_is_read_before_search(self):
        api = "https://pandas.pydata.org/pandas-docs/version/1.5/reference/api/pandas.DataFrame.append.html"
        self.choose.return_value = fact_sources.SourceHosts(hosts=["pandas.pydata.org"],
                                                          referenceUrls=[api], identifiers=["pandas.DataFrame.append"])
        self.read.return_value = make_record(Evidence(url=api,
            excerpt="DataFrame.append(other). Append rows, returning a new object."), "fetched")
        result = self.collect()
        self.assertEqual([str(item.url) for item in result], [api])
        self.search.assert_not_called()
        self.assertTrue(self.read.call_args.kwargs["allow_gzip"])
        self.assertTrue(self.read.call_args.args[1].startswith("pandas.DataFrame.append\n"))

    def test_exact_api_identity_reaches_excerpt_selection_with_broad_original_statement(self):
        url = "https://docs.python.org/3/tutorial/datastructures.html#methods"
        self.choose.return_value = fact_sources.SourceHosts(hosts=["docs.python.org"],
                                                          referenceUrls=[url], identifiers=["list.append"])
        html = '<h2 id="methods">List methods</h2><p>list.append(x)</p><p>Add an item to the end.</p>'
        html += ''.join('<p>Other list operations and examples ' + 'unrelated ' * 120 + '</p>' for _ in range(20))

        def read(item, hint, **options):
            excerpt, passages = reference_fetch._excerpt(html, True, "methods", item.excerpt, hint, 5)
            return make_record(Evidence(url=item.url, excerpt=excerpt[:3000]), "fetched", passages=passages)

        self.read.side_effect = read
        result = self.collect()
        self.assertEqual(len(result), 1)
        self.assertIn("list.append(x)", "\n".join(result[0].passages))
        self.search.assert_not_called()

    def test_unrelated_directory_is_excluded_and_historical_api_can_be_found_in_followup(self):
        directory = "https://pandas.pydata.org/pandas-docs/version/2.0/reference/frame.html"
        api = "https://pandas.pydata.org/pandas-docs/version/1.5/reference/api/pandas.DataFrame.append.html"
        search_result = Evidence(url=directory, excerpt="DataFrame methods")
        target = Evidence(url=api, excerpt="DataFrame.append")
        self.choose.side_effect = [
            fact_sources.SourceHosts(hosts=["pandas.pydata.org"], identifiers=["DataFrame.append"]),
            fact_sources.SourceFollowup(query="DataFrame.append return value historical documentation"),
        ]
        self.search.side_effect = [([search_result], False), ([target], False)]
        self.read.side_effect = [make_record(Evidence(url=directory, excerpt="DataFrame.to_markdown and DataFrame.style"), "fetched"),
                                 make_record(Evidence(url=api, excerpt="DataFrame.append returns a new object"), "fetched")]
        result = self.collect()
        self.assertEqual([str(item.url) for item in result], [api])
        self.assertEqual(self.search.call_count, 2)

    def test_proposed_private_or_other_host_url_is_not_downloaded(self):
        valid = "https://docs.python.org/3/tutorial/datastructures.html#more-on-lists"
        self.choose.return_value = fact_sources.SourceHosts(hosts=["docs.python.org"],
            referenceUrls=["https://evil.test/stolen", valid], identifiers=["list.append"])
        self.read.return_value = make_record(Evidence(url=valid, excerpt="list.append adds an item"), "fetched")
        self.assertEqual(len(self.collect()), 1)
        self.read.assert_called_once()
        self.assertEqual(str(self.read.call_args.args[0].url), valid)

    def test_empty_first_search_can_request_more_specific_search(self):
        valid = "https://docs.python.org/3/tutorial/datastructures.html#more-on-lists"
        self.choose.side_effect = [fact_sources.SourceHosts(hosts=["docs.python.org"], identifiers=["list.append"]),
                                  fact_sources.SourceFollowup(query="Python list.append official reference")]
        self.search.side_effect = [([], False), ([Evidence(url=valid, excerpt="list.append")], False)]
        self.read.return_value = make_record(Evidence(url=valid, excerpt="list.append adds an item"), "fetched")
        self.assertEqual(len(self.collect()), 1)
        self.assertEqual(self.search.call_count, 2)

    def test_qualified_api_names_match_exact_suffix_without_accepting_similar_methods(self):
        url = "https://pandas.pydata.org/reference/api/pandas.DataFrame.append.html"
        for text, expected in (("pandas.DataFrame.append returns a new object", 1),
                               ("DataFrame.append returns a new object", 1),
                               ("SimilarDataFrame.append returns another object", 0),
                               ("pandas.DataFrame.append_other returns another object", 0)):
            with self.subTest(text=text):
                records = [make_record(Evidence(url=url, excerpt=text), "fetched")]
                self.assertEqual(len(fact_sources._relevant_records(records, ["DataFrame.append"])), expected)
        records = [make_record(Evidence(url=url, excerpt="China won 40 gold medals"), "fetched")]
        self.assertEqual(fact_sources._relevant_records(records, ["中国队"]), records)

    def test_followup_reads_official_method_page_even_when_link_index_omits_it(self):
        directory = "https://pandas.pydata.org/pandas-docs/version/1.5.3/user_guide/merging.html"
        api = "https://pandas.pydata.org/pandas-docs/version/1.5.3/reference/api/pandas.DataFrame.append.html"
        self.choose.side_effect = [
            fact_sources.SourceHosts(hosts=["pandas.pydata.org"], identifiers=["DataFrame.append"]),
            fact_sources.SourceFollowup(readUrls=[api, "https://other.test/method"]),
        ]
        self.search.return_value = [Evidence(url=directory, excerpt="Merging guide")], False
        self.read.side_effect = [make_record(Evidence(url=directory, excerpt="Use pandas.concat"), "fetched"),
                                 make_record(Evidence(url=api, excerpt="pandas.DataFrame.append returns a new object"), "fetched")]
        result = self.collect()
        self.assertEqual([str(record.url) for record in result], [api])
        self.assertEqual(self.read.call_count, 2)
        self.assertEqual(str(self.read.call_args.args[0].url), api)
        self.assertEqual(self.choose.call_args.args[3]["hosts"], ["pandas.pydata.org"])
        self.assertEqual(self.read.call_args.kwargs["allowed_hosts"], {"pandas.pydata.org"})

    def test_missing_stable_api_uses_an_observed_official_archive_version(self):
        base = "https://pandas.pydata.org/pandas-docs"
        api_path = "/reference/api/pandas.DataFrame.append.html"
        missing = f"{base}/stable{api_path}"
        archive = f"{base}/version/1.5.3{api_path}"
        self.choose.return_value = fact_sources.SourceHosts(hosts=["pandas.pydata.org"],
            referenceUrls=[missing], identifiers=["DataFrame.append"])
        self.search.return_value = ([Evidence(url=f"{base}/version/1.5.3/user_guide/merging.html",
                                             excerpt="Merging guide")], False)
        record = make_record(Evidence(url=archive, excerpt="DataFrame.append returns a new object"), "fetched")
        self.read.side_effect = [None, record]
        self.assertEqual(self.collect(), [record])
        self.assertEqual([str(call.args[0].url) for call in self.read.call_args_list], [missing, archive])

    def test_empty_primary_publisher_can_search_another_official_publisher(self):
        original = "https://organizer.example/medal-table"
        alternate = "https://committee.example/detailed-tally"
        failed_url = "https://committee.example/results"
        self.choose.side_effect = [
            fact_sources.SourceHosts(hosts=["organizer.example"], referenceUrls=[original]),
            fact_sources.SourceFollowup(hosts=["committee.example", "127.0.0.1"],
                readUrls=[failed_url, "https://unapproved.example/table"], query="Paris 2024 official medal table"),
        ]
        item = Evidence(url=alternate, excerpt="Medal table")
        record = make_record(Evidence(url=alternate, excerpt="China 40 gold 27 silver 24 bronze"), "fetched")
        self.search.side_effect = [([], False), ([item], False)]
        self.read.side_effect = [None, None, record]
        self.assertEqual(self.collect(), [record])
        self.assertEqual(self.choose.call_args.args[3]["attemptedUrls"], [original])
        self.assertEqual(self.search.call_args.args[0].queries[0].hosts, ["committee.example", "organizer.example"])
        self.assertEqual([str(call.args[0].url) for call in self.read.call_args_list],
                         [original, failed_url, alternate])
        self.assertEqual(self.read.call_args.kwargs["allowed_hosts"], {"committee.example", "organizer.example"})

    def test_a_readable_landing_page_does_not_skip_fact_source_followup(self):
        landing = "https://organizer.example/games"
        detailed = "https://committee.example/medal-tally"
        self.choose.side_effect = [
            fact_sources.SourceHosts(hosts=["organizer.example"], referenceUrls=[landing]),
            fact_sources.SourceFollowup(hosts=["committee.example"], readUrls=[detailed]),
        ]
        self.search.return_value = ([], False)
        navigation = make_record(Evidence(url=landing, excerpt="Past games · Paris 2024"), "fetched")
        tally = make_record(Evidence(url=detailed, excerpt="Paris 2024: China 40 gold medals"), "fetched")
        self.read.side_effect = [navigation, tally]
        self.assertEqual(self.collect(), [tally, navigation])
        self.assertEqual(self.choose.call_args.args[3]["evidence"][0]["excerpt"], navigation.excerpt)

    def test_official_domain_selection_keeps_original_query_and_downloaded_text(self):
        result = self.collect()
        plan = self.search.call_args.args[0]
        self.assertEqual(plan.queries[0].query, "Worlds 2026 final BLG GEN")
        self.assertEqual(plan.queries[0].hosts, ["lolesports.com"])
        self.assertEqual(result[0].excerpt, "GEN 1 3 BLG Worlds Finals")
        self.assertEqual(result[0].origin, "fetched")
        self.assertIn("lolesports.com", self.read.call_args.kwargs["allowed_hosts"])
        self.assertNotIn("lolesports.com", evidence.OFFICIAL_HOSTS)

    def test_unlisted_publisher_can_supply_candidate_text_without_changing_trust_defaults(self):
        publisher = "official.newgame.org"
        self.choose.return_value = fact_sources.SourceHosts(hosts=[publisher.upper()])
        self.search.return_value = ([Evidence(url=f"https://{publisher}/updates", excerpt="Search summary")], False)
        self.read.return_value = make_record(Evidence(url=f"https://{publisher}/updates",
                                                      excerpt="Official patch details"), "fetched")
        result = self.collect()
        self.assertEqual(str(result[0].url), f"https://{publisher}/updates")
        self.assertEqual(self.search.call_args.kwargs["allowed_hosts"], {publisher})
        self.assertEqual(self.read.call_args.kwargs["allowed_hosts"], {publisher})
        self.assertNotIn(publisher, fact_sources.fact_authorities())
        self.assertNotIn(publisher, evidence.trusted_hosts())

    def test_invalid_hosts_cannot_start_search_and_unread_summary_cannot_be_proof(self):
        for host in ("https://bad.test", "user@bad.test", "bad.test/path", "bad.test:443",
                     "*.test", "127.0.0.1", "169.254.169.254", "::1", "localhost",
                     "a.localhost", "-invalid.test", "empty..test"):
            self.choose.return_value = fact_sources.SourceHosts(hosts=[host])
            with self.subTest(host=host):
                self.assertEqual(self.collect(), [])
        self.search.assert_not_called()
        self.choose.return_value = fact_sources.SourceHosts(hosts=["lolesports.com"])
        self.read.return_value = None
        self.assertEqual(self.collect(), [])

    def test_new_authorities_are_exact_configurable_domains(self):
        with patch.dict(fact_sources.os.environ, {
                "ZHIHU_FACT_REFERENCE_HOSTS": "OFFICIAL.GAME.TEST,https://bad.test *.test"}):
            hosts = fact_sources.fact_authorities()
        self.assertIn("official.game.test", hosts)
        self.assertNotIn("https://bad.test", hosts)
        self.assertNotIn("*.test", hosts)

    def test_followup_reads_literal_links_and_prioritizes_specific_source(self):
        linked = Evidence(url="https://lolesports.com/en-US/leagues/worlds", excerpt="Worlds results")
        handbook = make_record(Evidence(url="https://lolesports.com/handbook", excerpt="Season rules"),
                               "fetched", links=[linked])
        result = make_record(Evidence(url=linked.url, excerpt="GEN 1 3 BLG"), "fetched")
        self.search.return_value = [Evidence(url=handbook.url, excerpt="Season handbook")], False
        self.read.side_effect = [handbook, result]
        self.choose.side_effect = [fact_sources.SourceHosts(hosts=["lolesports.com"]),
                                   fact_sources.SourceFollowup(readUrls=[str(linked.url), "https://unknown.test/fake"])]
        sources = self.collect()
        self.assertEqual(sources[0], result)
        self.assertEqual(self.read.call_count, 2)
        self.assertEqual(str(self.read.call_args.args[0].url), str(linked.url))

    def test_worlds_results_are_read_when_search_only_returns_an_unlinked_handbook(self):
        handbook = Evidence(url="https://lolesports.com/season/handbook", excerpt="Season rules")
        self.search.return_value = [handbook], False
        self.read.side_effect = [
            make_record(handbook, "fetched"),
            make_record(Evidence(url=SOURCE.url, excerpt="GEN 1 3 BLG"), "fetched"),
        ]
        results = self.collect()
        self.assertEqual(str(results[0].url), str(SOURCE.url))
        self.assertEqual(results[0].excerpt, "GEN 1 3 BLG")

    def test_no_secret_cancel_or_expired_budget_does_no_work(self):
        for changes in ({"secret": ""}, {"active": lambda: False}, {"deadline": monotonic()}):
            self.assertEqual(self.collect(**changes), [])
        self.choose.assert_not_called()
        self.search.assert_not_called()
        self.read.assert_not_called()

    def test_reads_are_deduplicated_bounded_and_cancelled_result_is_discarded(self):
        self.search.return_value = ([SOURCE, SOURCE] + [
            Evidence(url=f"https://lolesports.com/{index}", excerpt="summary") for index in range(5)], False)
        self.assertEqual(len(self.collect()), 3)
        self.assertEqual(self.read.call_count, 3)
        self.read.reset_mock()
        active = iter([True, True, True, True, False])
        self.assertEqual(self.collect(active=lambda: next(active, False)), [])
        self.assertEqual(self.read.call_count, 1)

    def test_fetch_preserves_tls_address_validation_for_fact_hosts_and_redirects(self):
        response = unittest.mock.Mock(status=200)
        response.headers = Message()
        response.headers["Content-Type"] = "text/plain; charset=utf-8"
        response.getheader.side_effect = lambda name, default=None: response.headers.get(name, default)
        response.read1.side_effect = BytesIO(b"GEN 1 3 BLG Worlds Finals").read1
        with patch.object(reference_fetch.socket, "getaddrinfo", return_value=PUBLIC) as dns, \
                patch.object(reference_fetch, "_Connection") as connection:
            connection.return_value.getresponse.return_value = response
            result = reference_fetch.fetch_reference(SOURCE, allowed_hosts={"lolesports.com"})
            self.assertEqual(result.origin, "fetched")
            connection.assert_called_once()
            self.assertEqual(connection.call_args.args[:2], ("lolesports.com", "93.184.215.14"))
            connection.reset_mock()
            dns.return_value = [(2, 1, 6, "", ("127.0.0.1", 443))]
            self.assertIsNone(reference_fetch.fetch_reference(SOURCE, allowed_hosts={"lolesports.com"}))
            connection.assert_not_called()
            dns.return_value = PUBLIC
            redirect = unittest.mock.Mock(status=302)
            redirect.getheader.return_value = "https://unapproved.test/page"
            connection.return_value.getresponse.return_value = redirect
            self.assertIsNone(reference_fetch.fetch_reference(SOURCE, allowed_hosts={"lolesports.com"}))
            self.assertEqual(connection.call_count, 1)

    def test_fact_context_keeps_adjacent_score_values_and_caps_large_html_reads(self):
        html = "<h2>2026 Worlds Finals</h2>" + "".join(
            "<div>" + part + "</div>" for part in ["Saturday Nov 14", "GEN", "1", "3", "BLG"])
        html += "<footer><p>Worlds • Finals</p></footer>"
        excerpt, passages = reference_fetch._excerpt(html, True, "", "GEN BLG", "2026 Worlds Finals", 5)
        self.assertTrue(any("GEN\n1\n3\nBLG\nWorlds • Finals" in part for part in passages))
        self.assertIn("2026 Worlds Finals", excerpt)
        response = unittest.mock.Mock(status=200)
        response.headers = Message()
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        response.getheader.side_effect = lambda name, default=None: response.headers.get(name, default)
        response.read1.side_effect = BytesIO(html.encode()).read1
        with patch.object(reference_fetch.socket, "getaddrinfo", return_value=PUBLIC), \
                patch.object(reference_fetch, "_Connection") as connection:
            connection.return_value.getresponse.return_value = response
            record = reference_fetch.fetch_reference(SOURCE, allowed_hosts={"lolesports.com"},
                                                     max_bytes=10_000_000, context_blocks=5)
        self.assertEqual(record.origin, "fetched")
        self.assertTrue(response.read1.called)
        self.assertTrue(all(0 < call.args[0] <= 65536 for call in response.read1.call_args_list))


if __name__ == "__main__":
    unittest.main()
