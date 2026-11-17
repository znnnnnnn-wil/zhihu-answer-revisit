from contextlib import ExitStack
from email.message import Message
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
        self.search = stack.enter_context(patch.object(fact_sources, "search_evidence", return_value=([SOURCE], False)))
        self.read = stack.enter_context(patch.object(fact_sources, "fetch_reference",
            return_value=make_record(Evidence(url=SOURCE.url, excerpt="GEN 1 3 BLG Worlds Finals"), "fetched")))

    def collect(self, **changes):
        return fact_sources.collect_fact_sources("Worlds 2026 final BLG GEN", "Worlds Finals BLG GEN",
                                                 **({"secret": "fixture", "deadline": monotonic() + 60} | changes))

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
        active = iter([True, True, True, False])
        self.assertEqual(self.collect(active=lambda: next(active, False)), [])
        self.assertEqual(self.read.call_count, 1)

    def test_fetch_preserves_tls_address_validation_for_fact_hosts_and_redirects(self):
        response = unittest.mock.Mock(status=200)
        response.headers = Message()
        response.headers["Content-Type"] = "text/plain; charset=utf-8"
        response.getheader.side_effect = lambda name, default=None: response.headers.get(name, default)
        response.read.return_value = b"GEN 1 3 BLG Worlds Finals"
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
        excerpt, passages = reference_fetch._excerpt(html, True, "", "GEN BLG", "2026 Worlds Finals", 5)
        self.assertTrue(any("GEN\n1\n3\nBLG" in part for part in passages))
        self.assertIn("2026 Worlds Finals", excerpt)
        response = unittest.mock.Mock(status=200)
        response.headers = Message()
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        response.getheader.side_effect = lambda name, default=None: response.headers.get(name, default)
        response.read.return_value = html.encode()
        with patch.object(reference_fetch.socket, "getaddrinfo", return_value=PUBLIC), \
                patch.object(reference_fetch, "_Connection") as connection:
            connection.return_value.getresponse.return_value = response
            record = reference_fetch.fetch_reference(SOURCE, allowed_hosts={"lolesports.com"},
                                                     max_bytes=10_000_000, context_blocks=5)
        self.assertEqual(record.origin, "fetched")
        response.read.assert_called_once_with(4_000_001)


if __name__ == "__main__":
    unittest.main()
