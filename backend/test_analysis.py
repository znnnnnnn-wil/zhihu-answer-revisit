from contextlib import ExitStack
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import analysis, api, llm
from backend.evidence import Evidence, article_library_context, known_evidence


SOURCE = "https://zhuanlan.zhihu.com/p/123"
QUOTE = "collections.Iterable"
BUILTIN_URL = "https://docs.python.org/3.10/whatsnew/3.10.html#removed"


def finding(**changes):
    value = {"segmentId": "step", "quote": QUOTE, "summary": "版本变化", "affectedVersions": "3.10+",
             "suggestion": "from collections.abc import Iterable", "evidenceUrl": BUILTIN_URL, **changes}
    return analysis.Finding.model_validate(value).model_dump(mode="json", exclude_none=True)


class AnalysisTests(unittest.TestCase):
    def test_other_batches_supply_library_declarations_without_teaching_claims(self):
        context = article_library_context("DataFrame supports adding rows via append.\nimport pandas as pd\n"
                                          "df = pd.DataFrame()\nfrom pydantic import BaseSettings")
        self.assertIn("df = pd.DataFrame()", context)
        self.assertIn("from pydantic import BaseSettings", context)
        self.assertNotIn("supports adding rows", context)

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(llm.os.environ, {
            "ZHIHU_LLM_BASE_URL": "https://model.test", "ZHIHU_LLM_API_KEY": "fixture", "ZHIHU_LLM_MODEL": "fixture",
        }, clear=True))
        self.complete = stack.enter_context(patch.object(llm, "complete_json"))
        self.search = stack.enter_context(patch.object(analysis, "search_evidence", return_value=([], False)))
        app = FastAPI()
        app.include_router(api.router)
        self.client = stack.enter_context(TestClient(app))
        self.payload = {"sourceUrl": SOURCE, "segments": [{"id": "step", "text": "isinstance(value, collections.Iterable)"}]}

    def test_filters_unknown_quotes_segments_sources_and_duplicate_findings(self):
        self.complete.return_value = {"findings": [
            finding(evidenceUrl="https://unprovided.test/"), finding(), finding(),
            finding(segmentId="invented"), finding(quote="not present"), finding(quote=" "),
        ]}
        response = self.client.post("/api/analyze", json=self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["findings"], [finding()])
        self.search.assert_not_called()

    def test_no_evidence_returns_coverage_without_calling_model(self):
        response = self.client.post("/api/analyze", json={"sourceUrl": SOURCE, "quote": "print(1)"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["findings"], [])
        self.assertIn("缺少可核查的版本依据", response.json()["message"])
        self.complete.assert_not_called()

    def test_malformed_candidate_does_not_discard_valid_findings(self):
        self.complete.return_value = {"findings": [
            finding(), {**finding(), "affectedVersions": "", "evidenceUrl": ""}, None,
            finding(summary="另一项有依据的变化"),
        ]}
        response = self.client.post("/api/analyze", json=self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["findings"], [finding(), finding(summary="另一项有依据的变化")])
        self.assertIn("部分提醒缺少有效字段", response.json()["message"])

    def test_non_list_findings_still_fail_validation(self):
        self.complete.return_value = {"findings": "not an array"}
        response = self.client.post("/api/analyze", json=self.payload)
        self.assertEqual(response.status_code, 502, response.text)

    def test_search_model_failure_falls_back_to_builtin_evidence(self):
        with patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": "fixture-search"}):
            self.complete.side_effect = [HTTPError("https://model.test", 429, "fixture secret", None, None), {"findings": [finding()]}]
            response = self.client.post("/api/analyze", json=self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["findings"], [finding()])
        self.assertIn("自动检索暂时不可用", response.json()["message"])
        self.assertNotIn("fixture secret", response.text)
        self.assertEqual([call.kwargs["timeout"] for call in self.complete.call_args_list], [10, 25])
        self.search.assert_not_called()

    def test_partial_search_preserves_builtin_and_replaces_untrusted_reader_excerpt(self):
        reader_url = "https://docs.python.org/3/library/collections.abc.html"
        search_url = "https://docs.python.org/3/whatsnew/3.10.html"
        plan = {"queries": [{"query": "Python collections Iterable removed", "hosts": ["docs.python.org"]}]}
        self.complete.side_effect = [plan, {"findings": [finding()]}]
        self.search.return_value = ([Evidence(url=BUILTIN_URL, excerpt="search replacement"),
                                     Evidence(url=reader_url, excerpt="search replacement"),
                                     Evidence(url=search_url, excerpt="search result")], True)
        with patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": "fixture-search"}):
            response = self.client.post("/api/analyze", json={**self.payload, "evidence": [
                {"url": BUILTIN_URL, "excerpt": "reader replacement"}, {"url": reader_url, "excerpt": "reader supplied"},
            ]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("部分官方检索未完成", response.json()["message"])
        sent_evidence = {item["url"]: item["excerpt"] for item in self.complete.call_args.args[-1]["evidence"]}
        self.assertEqual(sent_evidence[BUILTIN_URL], known_evidence(QUOTE)[0].excerpt)
        self.assertEqual(sent_evidence[reader_url], "search replacement")
        self.assertEqual(sent_evidence[search_url], "search result")

    def test_search_failure_without_fallback_evidence_returns_empty_findings(self):
        self.complete.return_value = {"queries": [{"query": "unknown", "hosts": ["docs.python.org"]}]}
        self.search.side_effect = OSError("fixture secret")
        with patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": "fixture-search"}):
            response = self.client.post("/api/analyze", json={"sourceUrl": SOURCE, "quote": "print(1)"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["findings"], [])
        self.assertIn("自动检索暂时不可用", response.json()["message"])
        self.assertNotIn("fixture secret", response.text)
        self.assertEqual(self.complete.call_count, 1)


if __name__ == "__main__":
    unittest.main()
