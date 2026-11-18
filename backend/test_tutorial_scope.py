from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import checks, fact_check, workflow
from backend.analysis import AnalysisResponse
from backend.main import create_app


class TutorialScopeTests(unittest.TestCase):
    def test_old_and_new_clients_share_only_the_version_route(self):
        data = {"sourceUrl": "https://zhuanlan.zhihu.com/p/123", "title": "比赛报道",
                "segments": [{"id": "step", "text": "主队赢得了比赛。"}]}
        with TemporaryDirectory() as folder, TestClient(create_app(Path(folder) / "test.db")) as client, patch.object(checks, "_is_tutorial", return_value=False) as classify, \
             patch.object(workflow.ArticleWorkflow, "analyze", return_value=AnalysisResponse()) as analyze, \
             patch.object(fact_check, "check_facts") as facts, \
             patch.object(client.app.state.check_manager._executor, "submit", side_effect=lambda fn, *args: fn(*args)):
            first = client.post("/api/checks", json={**data, "checkFacts": True}).json()
            self.assertEqual(first["phase"], "skipped")
            self.assertEqual(first["id"], client.post("/api/checks", json=data).json()["id"])
            analyze.assert_not_called()
            classify.return_value = True
            data.update(title="Python 安装", segments=[{"id": "step", "text": "python -m pip install pandas"}])
            for automatic in (True, False):
                state = client.post("/api/checks", json={**data, "checkFacts": True, "automatic": automatic}).json()
                self.assertEqual((state["phase"], state["checked"]), ("completed", 1))
                self.assertNotIn("factChecks", state)
            self.assertEqual(classify.call_count, 2)
            self.assertEqual(analyze.call_count, 2)
            facts.assert_not_called()
