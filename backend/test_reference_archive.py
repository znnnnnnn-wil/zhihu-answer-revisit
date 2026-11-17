import unittest

from backend.reference_archive import archive_reference_urls


class ArchiveReferenceTests(unittest.TestCase):
    def test_observed_archive_supplies_version_for_api_reference(self):
        base = "https://pandas.pydata.org/pandas-docs"
        api_path = "/reference/api/pandas.DataFrame.append.html"
        reference = f"{base}/version/1.4{api_path}"
        self.assertEqual(
            archive_reference_urls(reference, [
                f"{base}/version/1.4/user_guide/merging.html",
                f"{base}/version/1.5.3/user_guide/merging.html#concat",
                f"{base}/version/1.5.3/reference/frame.html",
                f"{base}/version/1.3/reference/frame.html",
                f"{base}/version/2.0.2/reference/io.html",
            ]),
            [f"{base}/version/1.5.3{api_path}", f"{base}/version/2.0.2{api_path}"],
        )

    def test_rejects_unrelated_search_results_and_preserves_reference_site(self):
        base = "https://docs.example.org/library"
        api_path = "/reference/api/library.Object.method.html"
        self.assertEqual(
            archive_reference_urls(f"{base}/stable{api_path}?mode=full", [
                "http://docs.example.org/library/version/1.2/guide.html",
                "https://docs.example.org:8080/library/version/1.2/guide.html",
                "https://reader@docs.example.org/library/version/1.2/guide.html",
                "https://docs.example.org:bad/library/version/1.2/guide.html",
                "https://docs.example.org:/library/version/1.2/guide.html",
                "https://docs.example.org.other.net/library/version/1.2/guide.html",
                "https://docs.example.org/other/version/1.2/guide.html",
                f"{base}/version/latest/guide.html",
                f"{base}/version/1.2/../../other",
                f"{base}/version/1.2/%2e%2e/%2e%2e/other",
                f"{base}/version/3.4/guide.html",
            ]),
            [f"{base}/version/3.4{api_path}"],
        )

    def test_requires_api_reference_template_and_https(self):
        archive = ["https://docs.example.org/library/version/1.5/guide.html"]
        for reference in (
            "http://docs.example.org/library/stable/reference/api/library.method.html",
            "file:///library/stable/reference/api/library.method.html",
            "https://docs.example.org:8443/library/stable/reference/api/library.method.html",
            "https://docs.example.org/library/stable/reference/frame.html",
            "https://docs.example.org/library/stable/reference/api/index.html",
            "https://docs.example.org/library/stable/reference/api/library.method.html/extra",
        ):
            with self.subTest(reference=reference):
                self.assertEqual(archive_reference_urls(reference, archive), [])
