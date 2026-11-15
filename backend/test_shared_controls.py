from contextlib import ExitStack, closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.corrections import SEED, initialize_database
from backend.evidence import LEGACY_PANDAS_APPEND_URL, PANDAS_APPEND_URL, known_evidence


OWNER_A, OWNER_B = "a" * 32, "b" * 128
PAYLOAD = {
    "sourceUrl": SEED.sourceUrl,
    "quote": SEED.quote,
    "summary": "Reader check",
    "affectedVersions": "Python 3.10+",
    "suggestion": "Use collections.abc.Iterable",
    "evidenceUrl": SEED.evidenceUrl,
}


class SharedControlsTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "test.sqlite3"
        self.client = stack.enter_context(TestClient(create_app(self.path)))

    def headers(self, owner):
        return {"X-Revisit-Owner": owner} if owner is not None else {}

    def share(self, owner):
        response = self.client.post("/api/corrections", json=PAYLOAD, headers=self.headers(owner))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["correction"]

    def listing(self, owner=None):
        return self.client.get(
            "/api/corrections", params={"url": SEED.sourceUrl}, headers=self.headers(owner)
        )

    def withdraw(self, correction_id, owner):
        return self.client.delete(
            "/api/corrections/" + correction_id, headers=self.headers(owner)
        )

    def test_header_length_boundaries(self):
        for owner in ("a" * 31, "a" * 129):
            with self.subTest(length=len(owner)):
                headers = self.headers(owner)
                response = self.client.post("/api/corrections", json=PAYLOAD, headers=headers)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(self.listing(owner).status_code, 422)
                self.assertEqual(self.withdraw("unknown", owner).status_code, 422)
        for owner in (OWNER_A, OWNER_B):
            self.assertTrue(self.share(owner)["canWithdraw"])

    def test_idempotence_and_owner_visibility(self):
        first = self.share(OWNER_A)
        second = self.share(OWNER_B)
        self.assertEqual(first["id"], self.share(OWNER_A)["id"])
        self.assertNotEqual(first["id"], second["id"])
        for owner, expected in ((OWNER_A, first["id"]), (OWNER_B, second["id"]), (None, None)):
            with self.subTest(owner=owner):
                response = self.listing(owner)
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-store", response.headers["cache-control"])
                visible_ids = {
                    row["id"] for row in response.json()["corrections"] if row["canWithdraw"]
                }
                self.assertEqual(visible_ids, {expected} if expected else set())
                self.assertNotIn("owner_hash", response.text)
                self.assertNotIn(OWNER_A, response.text)

    def test_legacy_pandas_evidence_link_opens_without_changing_share_identity(self):
        self.assertEqual(str(known_evidence("df = pd.DataFrame(); df.append(other)")[0].url), PANDAS_APPEND_URL)
        legacy_payload = {**PAYLOAD, "evidenceUrl": LEGACY_PANDAS_APPEND_URL}
        headers = self.headers(OWNER_A)
        first = self.client.post("/api/corrections", json=legacy_payload, headers=headers).json()["correction"]
        retry = self.client.post("/api/corrections", json=legacy_payload, headers=headers).json()["correction"]
        self.assertEqual(retry["id"], first["id"])
        self.assertEqual(first["evidenceUrl"], PANDAS_APPEND_URL)

        visible = next(row for row in self.listing(OWNER_B).json()["corrections"] if row["id"] == first["id"])
        self.assertEqual(visible["evidenceUrl"], PANDAS_APPEND_URL)
        self.assertFalse(visible["canWithdraw"])
        self.assertEqual(self.withdraw(first["id"], OWNER_A).status_code, 200)

    def test_withdraw_permissions_and_retry(self):
        owned = self.share(OWNER_A)
        legacy = self.share(None)
        self.assertNotEqual(owned["id"], legacy["id"])
        self.assertFalse(legacy["canWithdraw"])
        denied_requests = (
            (owned["id"], OWNER_B), (owned["id"], None),
            (SEED.id, OWNER_A), (legacy["id"], OWNER_A),
        )
        for correction_id, owner in denied_requests:
            with self.subTest(correction_id=correction_id, owner=owner):
                self.assertEqual(self.withdraw(correction_id, owner).status_code, 403)
        reproduced = self.share(OWNER_B)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "UPDATE corrections SET verificationStatus = 'reproduced' WHERE id = ?",
                (reproduced["id"],),
            )
        self.assertFalse(self.share(OWNER_B)["canWithdraw"])
        self.assertEqual(self.withdraw(reproduced["id"], OWNER_B).status_code, 403)
        for _ in range(2):
            response = self.withdraw(owned["id"], OWNER_A)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["withdrawn"])
        rows = self.listing(OWNER_B).json()["corrections"]
        self.assertEqual({row["id"] for row in rows}, {legacy["id"], SEED.id, reproduced["id"]})
        self.assertFalse(any(row["canWithdraw"] for row in rows))

    def test_old_schemas_migrate_twice_without_data_loss(self):
        for has_status in (False, True):
            with self.subTest(has_status=has_status):
                path = self.path.with_name("legacy-" + str(has_status) + ".sqlite3")
                with closing(sqlite3.connect(path)) as db, db:
                    extra = ", verificationStatus TEXT, verifiedEnvironment TEXT" if has_status else ""
                    db.execute(
                        "CREATE TABLE corrections (id TEXT PRIMARY KEY, content_key TEXT, "
                        "sourceUrl TEXT, quote TEXT, summary TEXT, affectedVersions TEXT, "
                        "suggestion TEXT, evidenceUrl TEXT" + extra + ")"
                    )
                    db.execute(
                        "INSERT INTO corrections (id, content_key, sourceUrl, quote, summary, "
                        "affectedVersions, suggestion, evidenceUrl) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        ("legacy", "article:3307371035", PAYLOAD["sourceUrl"], PAYLOAD["quote"],
                         PAYLOAD["summary"], PAYLOAD["affectedVersions"], PAYLOAD["suggestion"],
                         PAYLOAD["evidenceUrl"]),
                    )
                    if has_status:
                        db.execute(
                            "UPDATE corrections SET verificationStatus = 'reader-confirmed', "
                            "verifiedEnvironment = 'old env'"
                        )
                initialize_database(path)
                initialize_database(path)
                with closing(sqlite3.connect(path)) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM corrections").fetchone()[0], 2)
                    original = db.execute(
                        "SELECT quote, summary, owner_hash FROM corrections WHERE id = 'legacy'"
                    ).fetchone()
                    self.assertEqual(original, (SEED.quote, "Reader check", None))
                    status = db.execute(
                        "SELECT verificationStatus, verifiedEnvironment FROM corrections WHERE id = 'legacy'"
                    ).fetchone()
                    self.assertEqual(status, ("reader-confirmed", "old env") if has_status else (None, None))
                    seed_status = db.execute(
                        "SELECT verificationStatus FROM corrections WHERE id = ?", (SEED.id,)
                    ).fetchone()[0]
                    self.assertEqual(seed_status, "reproduced")


if __name__ == "__main__":
    unittest.main()
