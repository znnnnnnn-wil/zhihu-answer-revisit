import unittest
from contextlib import ExitStack
from urllib.error import HTTPError
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import api, llm


class DiagnosisTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        app = FastAPI()
        app.include_router(api.router)
        self.client = stack.enter_context(TestClient(app))
        self.payload = {"sourceUrl": "https://zhuanlan.zhihu.com/p/123",
                        "quote": "if ready:\n    run()", "errorReport": "NameError: name 'ready' is not defined"}
        stack.enter_context(patch.dict(llm.os.environ, {
            "ZHIHU_LLM_BASE_URL": "https://model.test", "ZHIHU_LLM_API_KEY": "fixture", "ZHIHU_LLM_MODEL": "fixture",
        }))
        self.complete = stack.enter_context(patch.object(llm, "complete_json"))

    def test_only_selected_quote_and_error_are_used_without_version_evidence(self):
        self.complete.return_value = {"outcome": "issue", "summary": "变量尚未定义。",
                                      "solution": "在条件判断前初始化 ready。"}
        response = self.client.post("/api/diagnose", json={**self.payload, "targetEnvironment": "Python 3.11"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"outcome": "issue", "cause": "变量尚未定义。",
                                           "fix": "在条件判断前初始化 ready。", "needsMoreInfo": False})
        self.assertEqual(self.complete.call_args.args[-1], {
            "quote": self.payload["quote"], "problemDescription": self.payload["errorReport"],
            "targetEnvironment": "Python 3.11",
        })

    def test_rejects_invalid_input_before_contacting_model(self):
        for changes in ({"quote": " "}, {"errorReport": "\n"}, {"sourceUrl": "https://example.com/p/123"},
                        {"segments": []}, {"referenceUrl": "file:///private"}, {"referenceExcerpt": "x" * 3001}):
            with self.subTest(changes=changes):
                response = self.client.post("/api/diagnose", json={**self.payload, **changes})
                self.assertEqual(response.status_code, 422, response.text)
        self.complete.assert_not_called()

    def test_reference_fields_are_optional_and_reach_model_independently(self):
        self.complete.return_value = {"outcome": "issue", "summary": "原因", "solution": "改法"}
        for optional in ({}, {"referenceUrl": "https://docs.python.org/3/"},
                         {"referenceExcerpt": "if ready:\n    run()"},
                         {"targetEnvironment": "Python 3.11", "referenceUrl": "https://docs.python.org/3/",
                          "referenceExcerpt": "相关说明"}):
            with self.subTest(optional=optional):
                response = self.client.post("/api/diagnose", json={**self.payload, **optional})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(self.complete.call_args.args[-1], {
                    "quote": self.payload["quote"], "problemDescription": self.payload["errorReport"], **optional,
                })

    def test_plain_question_can_be_answered_without_a_runtime_error(self):
        self.complete.return_value = {"outcome": "no_issue", "summary": "iloc 按位置选择，示例可用。",
                                      "solution": "这条建议不应显示。"}
        response = self.client.post("/api/diagnose", json={**self.payload, "quote": "df.iloc[:3]", "errorReport": "这里对吗？"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"outcome": "no_issue", "cause": "iloc 按位置选择，示例可用。",
                                           "fix": "无需修改。", "needsMoreInfo": False})
        self.assertEqual(self.complete.call_args.args[-1]["problemDescription"], "这里对吗？")

    def test_returns_information_request_and_reports_provider_errors(self):
        self.complete.return_value = {"outcome": "needs_info", "summary": "请提供完整错误堆栈。"}
        response = self.client.post("/api/diagnose", json=self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"outcome": "needs_info", "cause": "目前的信息不足以判断。",
                                           "fix": "请提供完整错误堆栈。", "needsMoreInfo": True})
        self.complete.side_effect = HTTPError("https://model.test", 429, "rate limited", None, None)
        response = self.client.post("/api/diagnose", json=self.payload)
        self.assertEqual(response.status_code, 503)
        self.assertIn("频率受限", response.json()["detail"])
