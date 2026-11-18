from email.message import Message
from gzip import compress
from http.client import BadStatusLine
from io import BytesIO
import json
import unittest
from unittest.mock import patch

from backend import evidence, reference_fetch as fetch
from backend.evidence import Evidence


URL = "https://docs.python.org/3/whatsnew/3.10.html"
PUBLIC = [(2, 1, 6, "", ("93.184.215.14", 443))]
Connection = fetch._Connection


class PublicTutorialSourceTests(unittest.TestCase):
    def test_open_search_omits_filter_and_accepts_a_new_project_domain(self):
        url = "https://www.selenium.dev/documentation/"
        payload = {"Code": 0, "Data": {"Items": [{"Url": url, "ContentText": "<p>Release notes</p>"}]}}
        with patch.object(evidence, "urlopen", return_value=BytesIO(json.dumps(payload).encode())) as request:
            items = evidence.search_one(evidence.SearchQuery(query="Selenium locator changes"), "fixture", open_search=True)
        self.assertEqual([str(item.url) for item in items], [url])
        self.assertNotIn("Filter=", request.call_args.args[0].full_url)

    def test_open_read_accepts_public_hosts_and_rejects_private_addresses(self):
        url = "https://www.selenium.dev/documentation/"
        with patch.object(fetch.socket, "getaddrinfo", return_value=PUBLIC):
            self.assertEqual(fetch._address(url, public=True), ("www.selenium.dev", "93.184.215.14"))
        with patch.object(fetch.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 443))]):
            with self.assertRaises(ValueError):
                fetch._address(url, public=True)


class Response:
    def __init__(self, text="Verified source", status=200, mime="text/plain; charset=utf-8", **headers):
        self.status, self.raw = status, text.encode("utf-8")
        self.stream = BytesIO(self.raw)
        self.headers = Message()
        self.headers["Content-Type"] = mime
        for name, value in headers.items():
            self.headers[name] = value

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def read1(self, size):
        return self.stream.read1(size)

    def close(self):
        self.stream.close()


class ReferenceFetchTests(unittest.TestCase):
    def setUp(self):
        self.dns = patch.object(fetch.socket, "getaddrinfo", return_value=PUBLIC).start()
        self.connection = patch.object(fetch, "_Connection").start()
        self.addCleanup(patch.stopall)
        self.connection.return_value.getresponse.return_value = Response()

    def read(self, url=URL, hint=""):
        return fetch.fetch_reference(Evidence(url=url, excerpt="Untrusted caller statement"), hint)

    def test_uses_downloaded_text_and_fetched_origin(self):
        result = self.read()
        self.assertEqual(result.excerpt, "Verified source")
        self.assertEqual(result.origin, "fetched")
        self.assertNotIn("Untrusted", result.excerpt)
        self.assertEqual(self.connection.call_args.args[:2], ("docs.python.org", "93.184.215.14"))
        self.assertEqual(self.connection.return_value.request.call_args.args[:2],
                         ("GET", "/3/whatsnew/3.10.html"))
        self.connection.return_value.close.assert_called_once()

    def test_html_removes_active_content_and_preserves_title_anchor_and_context(self):
        text = """<title>Version 1.8</title><nav>Links</nav><script>fake evidence</script>
        <style>hidden</style><p>Other topic</p><h2 id="sprint">Sprint</h2>
        <p>PC cooldown changed from 10 to 6 seconds.</p><p>Stamina changed to 15.</p>"""
        self.connection.return_value.getresponse.return_value = Response(text, mime="text/html")
        excerpt = self.read(URL + "#sprint").excerpt
        self.assertIn("Version 1.8", excerpt)
        self.assertIn("Sprint\nPC cooldown changed", excerpt)
        for removed in ("Links", "fake evidence", "hidden"):
            self.assertNotIn(removed, excerpt)

    def test_downloaded_links_resolve_relative_paths_and_keep_navigation_labels(self):
        html = """<title>Handbook</title><nav>
          <a href="../schedule">Worlds <strong>schedule</strong></a>
          <a href="https://pandas.pydata.org/results#final" title="Final results"></a>
          <a href="#local">Local section</a>
          <a href="https://docs.python.org/3/whatsnew/3.10.html#same">Same page</a>
          <a href="https://evil.test/result">Unapproved publisher</a>
          <a href="http://docs.python.org/schedule">HTTP</a>
          <a href="https://user@docs.python.org/schedule">Credentials</a>
          <a href="https://docs.python.org:8443/schedule">Other port</a>
          <a href="javascript:alert(1)">Script URL</a>
          </nav><p>Verified handbook.</p>"""
        self.connection.return_value.getresponse.return_value = Response(html, mime="text/html")
        links = self.read().links
        self.assertEqual([(str(item.url), item.excerpt) for item in links], [
            ("https://docs.python.org/3/schedule", "Worlds schedule"),
            ("https://pandas.pydata.org/results#final", "Final results"),
        ])
        self.assertEqual(self.connection.call_count, 1)

    def test_downloaded_links_skip_active_content_deduplicate_and_cap_labels(self):
        html = """<p>Verified source.</p>
          <script>const fake = '<a href="/script">fake</a>';</script>
          <style><a href="/style">fake</a></style>
          <template><a href="/template">fake</a></template>
          <svg><a href="/svg">fake</a></svg>
          <a href="/result">""" + "label " * 100 + """</a>
          <a href="/result">Duplicate</a>""" + "".join(
              f'<a href="/result-{index}">Result {index}</a>' for index in range(45))
        self.connection.return_value.getresponse.return_value = Response(html, mime="text/html")
        links = self.read().links
        self.assertEqual(len(links), 40)
        self.assertEqual(str(links[0].url), "https://docs.python.org/result")
        self.assertEqual(len(links[0].excerpt), 200)
        self.assertEqual(str(links[-1].url), "https://docs.python.org/result-38")

    def test_links_use_final_redirect_url_and_this_calls_allowed_hosts(self):
        html = '<p>Verified source.</p><a href="../schedule">Schedule</a><a href="/other">Other</a>'
        self.connection.return_value.getresponse.side_effect = [
            Response(status=302, Location="https://official.game.test/news/handbook"),
            Response(html, mime="text/html"),
        ]
        result = fetch.fetch_reference(
            Evidence(url="https://official.game.test/old", excerpt="Caller-only link"),
            allowed_hosts={"official.game.test"})
        self.assertEqual(str(result.url), "https://official.game.test/news/handbook")
        self.assertEqual([str(item.url) for item in result.links], [
            "https://official.game.test/schedule", "https://official.game.test/other"])
        self.assertEqual(self.connection.call_count, 2)

    def test_html_table_preserves_columns_and_rows(self):
        html = (
            "<table><tr><th>RANKING</th><th>NOC</th><th>GOLD</th>"
            "<th>SILVER</th><th>BRONZE</th><th>TOTAL</th></tr>"
            "<tr><td>2nd</td><td>People's Republic of China</td><td>40</td>"
            "<td>27</td><td>24</td><td>91</td></tr></table>"
        )
        excerpt, _ = fetch._excerpt(html, True, "", "", "medal", 5)
        self.assertEqual(excerpt.splitlines(), [
            "RANKING NOC GOLD SILVER BRONZE TOTAL",
            "2nd People's Republic of China 40 27 24 91",
        ])

    def test_plain_text_does_not_invent_links(self):
        self.connection.return_value.getresponse.return_value = Response(
            '<a href="https://docs.python.org/fake">Plain text example</a>')
        self.assertEqual(self.read().links, [])

    def test_hint_locates_later_paragraph_instead_of_truncating_before_it(self):
        text = "<title>Release</title><p>" + "Intro " * 700 + "</p><p>Cooldown 10 to 6</p><p>Next</p>"
        self.connection.return_value.getresponse.return_value = Response(text, mime="text/html")
        self.assertIn("Cooldown 10 to 6", self.read(hint="Cooldown").excerpt)

    def test_excerpt_length_is_bounded(self):
        self.connection.return_value.getresponse.return_value = Response("x" * 10000)
        self.assertLessEqual(len(self.read().excerpt), 3000)

    def test_hint_selects_inside_large_anchor_section_and_preserves_version_heading(self):
        text = ('<title>Release 1.8</title><h2 id="changes">Changes</h2><p>' + 'Unrelated. ' * 500
                + '</p><p>Sprint cooldown 10 to 6</p><h2>Other section</h2><p>'
                + 'Sprint cooldown ' * 300 + '</p>')
        self.connection.return_value.getresponse.return_value = Response(text, mime="text/html")
        excerpt = self.read(URL + "#changes", "Sprint cooldown").excerpt
        self.assertIn("Release 1.8", excerpt)
        self.assertIn("Changes", excerpt)
        self.assertIn("Sprint cooldown 10 to 6", excerpt)

    def test_long_single_paragraph_keeps_matching_sentence(self):
        text = '<p>' + 'Intro ' * 1000 + 'DataFrame.append was removed in 2.0.</p>'
        self.connection.return_value.getresponse.return_value = Response(text, mime="text/html")
        self.assertIn("DataFrame.append was removed", self.read(hint="DataFrame.append").excerpt)

    def test_source_excerpt_locates_evidence_beyond_broad_article_hint(self):
        original = "Removed deprecated Series.append(), DataFrame.append(); use concat() instead."
        text = ('<title>Pandas 2.0 release</title><h2 id="changes">Changes</h2>'
                '<p>Installation tutorial</p>'
                + ''.join('<p>Unrelated migration details ' + 'x' * 200 + '</p>' for _ in range(18))
                + '<p>' + original + '</p>')
        self.connection.return_value.getresponse.return_value = Response(text, mime="text/html")
        source = Evidence(url=URL + "#changes", excerpt=(
            "Pandas 2.0 removed the deprecated Series.append() and DataFrame.append() methods; "
            "use concat() instead. Fabricated caller-only conclusion."
        ))
        result = fetch.fetch_reference(source, "Installation tutorial " * 100 + "DataFrame.append")
        self.assertEqual(result.origin, "fetched")
        self.assertIn(original, result.excerpt)
        self.assertIn("Pandas 2.0 release", result.excerpt)
        self.assertNotIn("Fabricated caller-only conclusion", result.excerpt)

    def test_source_keeps_specific_entries_and_separate_version_context(self):
        removal = "Removed DataFrame.append(). Use concat instead."
        another = "Removed Frame.insert_row(). Use concat instead."
        html = ("<title>Release notes</title><h2>2.0</h2><p>Applies to Python 3.9+.</p>"
                f"<p>{removal}</p><p>Preserve the index when migrating.</p>"
                "<p>" + "Unrelated details " * 1000 + "</p><h2>3.0</h2>"
                f"<p>{another}</p>")
        self.connection.return_value.getresponse.return_value = Response(html, mime="text/html")
        result = self.read(hint="Tutorial introduction " * 150 + " DataFrame.append Frame.insert_row")
        self.assertCountEqual(result.passages, [another, removal])
        self.assertIn(f"\n\n3.0\n{another}", result.excerpt)
        self.assertIn(f"2.0\nApplies to Python 3.9+.\n{removal}\nPreserve the index", result.excerpt)
        self.assertNotIn("Unrelated details", result.excerpt)

    def test_download_size_is_bounded_and_does_not_use_caller_excerpt(self):
        self.connection.return_value.getresponse.return_value = Response("x" * (fetch.MAX_BYTES + 2))
        self.assertIsNone(self.read())

    def test_gzip_opt_in_keeps_decoded_size_and_invalid_streams_bounded(self):
        for text, expected in ((b"Verified source", "Verified source"), (b"x" * 400, None), (b"broken", None)):
            with self.subTest(text=text):
                response = Response(**{"Content-Encoding": "gzip"})
                body = compress(text) if text != b"broken" else b"invalid"
                response.read1 = BytesIO(body).read1
                self.connection.return_value.getresponse.return_value = response
                record = fetch.fetch_reference(Evidence(url=URL, excerpt="Untrusted summary"),
                                                max_bytes=100, allow_gzip=True)
                self.assertEqual(record.excerpt if record else None, expected)
        self.assertEqual(self.connection.return_value.request.call_args.kwargs["headers"]["Accept-Encoding"], "gzip")

    def test_plain_download_refreshes_remaining_timeout_between_chunks(self):
        clock = [0]
        received = []
        response = Response()

        def read1(size):
            received.append(size)
            clock[0] += 3
            return b"some source bytes"

        response.read1 = read1
        self.connection.return_value.getresponse.return_value = response
        with patch.object(fetch, "monotonic", side_effect=lambda: clock[0]):
            self.assertIsNone(self.read())
        self.assertEqual(len(received), 3)
        self.assertTrue(response.stream.closed)
        self.assertEqual([call.args[0] for call in self.connection.return_value.sock.settimeout.call_args_list],
                         [8, 8, 5, 2])
        self.connection.return_value.close.assert_called_once()

    def test_plain_download_gives_stalled_read_only_remaining_budget(self):
        clock = [0]
        response = Response()

        def read1(_size):
            if clock[0] == 0:
                clock[0] = 7
                return b"incomplete"
            self.assertEqual(self.connection.return_value.sock.settimeout.call_args.args[0], 1)
            raise TimeoutError()

        response.read1 = read1
        self.connection.return_value.getresponse.return_value = response
        with patch.object(fetch, "monotonic", side_effect=lambda: clock[0]):
            self.assertIsNone(self.read())
        self.connection.return_value.close.assert_called_once()

    def test_rejects_untrusted_or_invalid_initial_urls_without_network(self):
        for url in ("http://docs.python.org/a", "https://evil.test/a", "https://user@docs.python.org/a",
                    "https://docs.python.org:444/a"):
            with self.subTest(url=url):
                self.assertIsNone(self.read(url))
        self.connection.assert_not_called()

    def test_rejects_private_or_mixed_public_private_dns_addresses(self):
        for addresses in (["127.0.0.1"], ["::1"], ["169.254.169.254"], ["10.0.0.1"],
                          ["93.184.215.14", "192.168.0.1"]):
            self.dns.return_value = [(2, 1, 6, "", (address, 443)) for address in addresses]
            self.assertIsNone(self.read())
        self.connection.assert_not_called()

    def test_trusted_redirect_is_revalidated_and_uses_final_url(self):
        self.connection.return_value.getresponse.side_effect = [
            Response(status=302, Location="https://pandas.pydata.org/release"), Response(),
        ]
        self.assertEqual(str(self.read().url), "https://pandas.pydata.org/release")
        self.assertEqual(self.dns.call_count, 2)

    def test_python_docs_redirect_keeps_original_fragment_and_large_page_section(self):
        source = "https://docs.python.org/3/library/stdtypes.html#set-types-set-frozenset"
        destination = "https://docs.python.org/3/builtins/stdtypes.html"
        html = ("<title>Built-in Types</title><h2>Lists</h2><p>"
                + "Unrelated list.append documentation. " * 1000
                + '</p><h2 id="set-types-set-frozenset">Set Types</h2>'
                + '<p>Set objects provide the following operations.</p><p>set.add(elem)</p>'
                + '<p>Add element elem to the set.</p><h2 id="mapping-types-dict">Mappings</h2>'
                + '<p>Unrelated mapping methods.</p>')
        self.connection.return_value.getresponse.side_effect = [
            Response(status=301, Location="/3/builtins/stdtypes.html"), Response(html, mime="text/html"),
        ]
        record = fetch.fetch_reference(Evidence(url=source, excerpt="Python set methods"),
                                       "Python set append add", context_blocks=5)
        self.assertEqual(str(record.url), destination + "#set-types-set-frozenset")
        self.assertIn("set.add(elem)", record.excerpt)
        self.assertNotIn("Unrelated list.append", record.excerpt)
        self.assertNotIn("Unrelated mapping methods", record.excerpt)
        self.assertEqual(self.connection.return_value.request.call_args.args[:2],
                         ("GET", "/3/builtins/stdtypes.html"))
        self.assertEqual(self.dns.call_count, 2)

    def test_redirect_explicit_fragment_overrides_or_clears_original_fragment(self):
        for location, expected in (("/replacement#other", "https://docs.python.org/replacement#other"),
                                   ("/replacement#", "https://docs.python.org/replacement")):
            with self.subTest(location=location):
                self.connection.return_value.getresponse.side_effect = [
                    Response(status=302, Location=location), Response(),
                ]
                self.assertEqual(str(self.read(URL + "#original").url), expected)

    def test_rejects_redirects_to_untrusted_host_private_ip_or_http(self):
        for target in ("https://evil.test/a", "http://docs.python.org/a", "https://docs.python.org:8443/a"):
            self.connection.return_value.getresponse.return_value = Response(status=302, Location=target)
            self.assertIsNone(self.read())
        self.connection.return_value.getresponse.return_value = Response(status=302, Location=URL)
        self.dns.side_effect = [PUBLIC, [(2, 1, 6, "", ("127.0.0.1", 443))]]
        self.assertIsNone(self.read())

    def test_redirect_loop_is_bounded(self):
        self.connection.return_value.getresponse.return_value = Response(status=302, Location=URL)
        self.assertIsNone(self.read())
        self.assertEqual(self.connection.call_count, 4)

    def test_configured_official_game_domain_is_allowed(self):
        with patch.dict(evidence.os.environ, {"ZHIHU_REFERENCE_HOSTS": "official.game.test,https://bad.test *.test"}):
            result = self.read("https://official.game.test/updates/1.8")
            self.assertEqual(result.origin, "fetched")
            self.assertNotIn("https://bad.test", evidence.trusted_hosts())
            self.assertNotIn("*.test", evidence.trusted_hosts())

    def test_connection_pins_validated_ip_and_checks_original_tls_hostname(self):
        with patch.object(fetch.ssl, "create_default_context") as context, \
                patch.object(fetch.socket, "create_connection") as connect:
            connection = Connection("docs.python.org", "93.184.215.14", 3)
            connection.connect()
            address, timeout = connect.call_args.args
            self.assertEqual(address, ("93.184.215.14", 443))
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 3)
            connect.return_value.settimeout.assert_called_once()
            context.return_value.wrap_socket.assert_called_once_with(
                connect.return_value, server_hostname="docs.python.org")
            connection.close()

    def test_network_failure_non_text_empty_and_unsupported_encoding_return_none(self):
        self.connection.return_value.getresponse.side_effect = BadStatusLine("invalid")
        self.assertIsNone(self.read())
        self.connection.return_value.getresponse.side_effect = None
        for response in (Response(status=404), Response(mime="application/pdf"), Response(""),
                         Response(mime="text/plain; charset=invalid-charset"),
                         Response(**{"Content-Encoding": "gzip"})):
            self.connection.return_value.getresponse.return_value = response
            self.assertIsNone(self.read())

    def test_expired_budget_returns_none(self):
        with patch.object(fetch, "monotonic", side_effect=[0, 9]):
            self.assertIsNone(self.read())
        self.connection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
