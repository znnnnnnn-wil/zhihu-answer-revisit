import unittest

from pydantic import ValidationError

from backend.analysis import AnalysisRequest, DiagnosisRequest
from backend.checks import CheckRequest
from backend.source import content_key


class SourceTests(unittest.TestCase):
    def test_article_and_answer_variants_resolve_to_the_same_content(self):
        examples = {
            "article:123": ("https://zhuanlan.zhihu.com/p/123?utm=1#part", "https://www.zhihu.com/en/article/123/"),
            "answer:456": ("https://www.zhihu.com/question/123/answer/456", "https://zhihu.com/answer/456/", "http://www.zhihu.com/en/answer/456"),
        }
        for key, urls in examples.items():
            for url in urls:
                with self.subTest(url=url):
                    self.assertEqual(content_key(url), key)
                    AnalysisRequest(sourceUrl=url, quote="step")
                    DiagnosisRequest(sourceUrl=url, quote="step", errorReport="error")
                    CheckRequest(sourceUrl=url, segments=[{"id": "step", "text": "step"}])

    def test_invalid_sources_are_rejected_consistently(self):
        for url in ("https://example.com/p/123", "https://www.zhihu.com/question/123", "https://user@zhuanlan.zhihu.com/p/123", "ftp://zhuanlan.zhihu.com/p/123", "https://zhuanlan.zhihu.com/p/nope"):
            with self.subTest(url=url):
                self.assertIsNone(content_key(url))
                for model, fields in ((AnalysisRequest, {"quote": "step"}), (DiagnosisRequest, {"quote": "step", "errorReport": "error"}), (CheckRequest, {"segments": [{"id": "step", "text": "step"}]})):
                    with self.assertRaises(ValidationError):
                        model(sourceUrl=url, **fields)


if __name__ == "__main__":
    unittest.main()
