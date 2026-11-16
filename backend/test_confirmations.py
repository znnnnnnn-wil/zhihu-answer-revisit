from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.analysis import Finding
from backend.checks import CheckRequest
from backend.main import create_app
from backend.review import ReviewDecision, validate_groups
from backend.test_review import group, record


SOURCE = "https://www.zhihu.com/en/answer/123"
OWNER = "a" * 32


def finding(quote="cooldown 10", **changes):
    values = dict(segmentId="step", quote=quote, summary="冷却时间过时", affectedVersions="PC 1.8+",
                  suggestion="等待六秒", evidenceUrl="https://game.example/patch/1.8")
    return Finding(**(values | changes))


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "confirmations.sqlite3"
        self.app = create_app(self.path)
        self.client = stack.enter_context(TestClient(self.app))
        self.manager = self.app.state.check_manager
        stack.enter_context(patch.object(self.manager._executor, "submit"))

    def task(self, findings=None, groups=None, source=SOURCE, phase="completed"):
        request = CheckRequest(sourceUrl=source, segments=[{"id": "step", "text": "cooldown 10"}], automatic=False)
        state = self.manager.start(request)
        with self.manager._lock:
            self.manager._jobs[state.id].state = state.model_copy(update={
                "phase": phase, "findings": findings or [finding()], "groups": groups or []})
        return state.id

    def put(self, task, confirmed=True, owner=OWNER, target="finding:0"):
        return self.client.put(f"/api/checks/{task}/confirmations/{target}",
                               json={"confirmed": confirmed}, headers={"X-Revisit-Owner": owner})

    def read(self, task, owner=OWNER):
        return self.client.get(f"/api/checks/{task}/confirmations", headers={"X-Revisit-Owner": owner})

    def test_confirmations_are_idempotent_owned_and_withdrawable(self):
        task = self.task()
        for _ in range(2):
            response = self.put(task)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual((response.json()["count"], response.json()["confirmed"]), (1, True))
            self.assertIn("no-store", response.headers["cache-control"])
        self.assertEqual(self.put(task, owner="b" * 32).json()["count"], 2)
        self.assertEqual(self.read(task, owner="c" * 32).json()["targets"][0],
                         {"id": "finding:0", "count": 2, "confirmed": False})
        for _ in range(2):
            self.assertEqual(self.put(task, False).json(), {"id": "finding:0", "count": 1, "confirmed": False})
        self.assertEqual(self.read(task, owner="b" * 32).json()["targets"][0]["confirmed"], True)

    def test_concurrent_retries_count_one_per_installation(self):
        task = self.task()
        owners = [OWNER] * 6 + ["b" * 32] * 6
        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(pool.map(lambda owner: self.put(task, owner=owner), owners))
        self.assertTrue(all(response.status_code == 200 for response in responses))
        self.assertEqual(self.read(task).json()["targets"][0]["count"], 2)

    def test_recheck_source_alias_and_restarted_app_reuse_persisted_counts(self):
        task = self.task()
        self.put(task)
        alias = self.task(source="https://www.zhihu.com/question/9/answer/123")
        self.assertEqual(self.read(alias).json()["targets"][0]["count"], 1)
        other = self.task(source=SOURCE.replace("123", "456"))
        self.assertEqual(self.read(other).json()["targets"][0]["count"], 0)
        with TestClient(create_app(self.path)) as restarted:
            manager = restarted.app.state.check_manager
            state, source = self.manager.confirmation_snapshot(task)
            with patch.object(manager, "confirmation_snapshot", return_value=(state, source)):
                response = restarted.get(f"/api/checks/{task}/confirmations", headers={"X-Revisit-Owner": OWNER})
                self.assertEqual(response.json()["targets"][0]["count"], 1)

    def test_singleton_suggestion_change_reuses_count_but_reason_and_version_do_not(self):
        task = self.task()
        self.put(task)
        for changes, count in (({"suggestion": "新写法"}, 1), ({"summary": "另一个问题"}, 0),
                               ({"affectedVersions": "PC 2.0+"}, 0)):
            retry = self.task(findings=[finding(**changes)])
            self.assertEqual(self.read(retry).json()["targets"][0]["count"], count)

    def test_reviewed_group_identity_survives_member_and_display_changes(self):
        first = [finding(), finding("wait 10")]
        proposal = group(members=[item.id for item in first])
        groups = validate_groups(ReviewDecision.model_validate({"groups": [proposal]}), first, [record()])
        task = self.task(first, groups)
        response = self.put(task, target="group:" + groups[0].id)
        self.assertEqual(response.status_code, 200, response.text)
        changed = [item.model_copy(update={"summary": "新的说明", "suggestion": "新的改法"}) for item in first]
        changed.append(finding("cooldown 10 again"))
        new_proposal = group(members=[item.id for item in changed], summary="新的组标题", suggestion="新的统一方案")
        new_groups = validate_groups(ReviewDecision.model_validate({"groups": [new_proposal]}), changed, [record()])
        self.assertNotEqual(groups[0].id, new_groups[0].id)
        self.assertEqual(groups[0].confirmationKey, new_groups[0].confirmationKey)
        retry = self.task(changed, new_groups)
        target = self.read(retry).json()["targets"][0]
        self.assertEqual((target["count"], target["confirmed"]), (1, True))

    def test_active_unknown_and_invalid_requests_are_rejected(self):
        task = self.task()
        self.assertEqual(self.put(task, target="invented").status_code, 404)
        self.assertEqual(self.read("unknown").status_code, 404)
        self.assertEqual(self.read(task, owner="short").status_code, 422)
        self.assertEqual(self.put(task, confirmed="true").status_code, 422)
        for phase in ("classifying", "checking"):
            active = self.task(phase=phase)
            self.assertEqual(self.read(active).status_code, 409)
            self.assertEqual(self.put(active).status_code, 409)
