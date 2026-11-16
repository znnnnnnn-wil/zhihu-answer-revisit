"""Record installation-level confirmations for a concrete checked problem."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import unicodedata
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, StrictBool

from .grounding import identity
from .source import content_key


Owner = Annotated[str, Header(alias="X-Revisit-Owner", min_length=32, max_length=128)]


class Confirmation(BaseModel):
    id: str
    count: int
    confirmed: bool


class ConfirmationUpdate(BaseModel):
    confirmed: StrictBool


def initialize_confirmations(path: Path):
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("""CREATE TABLE IF NOT EXISTS problem_confirmations (
            problem_key TEXT NOT NULL, owner_hash TEXT NOT NULL,
            PRIMARY KEY (problem_key, owner_hash))""")


def normalized(value):
    return " ".join(unicodedata.normalize("NFC", value).split())


def targets_for(state, source):
    if state.phase not in {"completed", "stopped", "failed"}:
        raise HTTPException(409, "请等待检查完成后确认问题。")
    article = content_key(source)
    members = {member for group in state.groups for member in group.findingIds}
    targets = {}
    for group in state.groups:
        if group.confirmationKey:
            targets["group:" + group.id] = identity("confirmation-", [article, group.confirmationKey])
    for index, finding in enumerate(state.findings):
        if finding.id not in members:
            targets["finding:" + str(index)] = identity("confirmation-", [article, normalized(finding.quote),
                normalized(finding.affectedVersions).casefold(), str(finding.evidenceUrl), normalized(finding.summary)])
    return targets


def counts(database, target_id, problem_key, owner):
    count, mine = database.execute(
        "SELECT COUNT(*), COALESCE(MAX(owner_hash = ?), 0) FROM problem_confirmations WHERE problem_key = ?",
        (owner, problem_key),
    ).fetchone()
    return Confirmation(id=target_id, count=count, confirmed=bool(mine))


def create_router(database_path: Path):
    router = APIRouter(prefix="/api/checks/{check_id}/confirmations")

    def snapshot(request, check_id):
        state, source = request.app.state.check_manager.confirmation_snapshot(check_id)
        return targets_for(state, source)

    @router.get("")
    def read_confirmations(check_id: str, request: Request, response: Response, owner: Owner):
        response.headers["Cache-Control"] = "private, no-store"
        targets = snapshot(request, check_id)
        owner_hash = sha256(owner.encode()).hexdigest()
        with closing(sqlite3.connect(database_path)) as database:
            return {"targets": [counts(database, key, value, owner_hash) for key, value in targets.items()]}

    @router.put("/{target_id}")
    def update_confirmation(check_id: str, target_id: str, update: ConfirmationUpdate,
                            request: Request, response: Response, owner: Owner) -> Confirmation:
        response.headers["Cache-Control"] = "private, no-store"
        targets = snapshot(request, check_id)
        if target_id not in targets:
            raise HTTPException(404, "当前检查中没有这个问题，请重新检查。")
        key, owner_hash = targets[target_id], sha256(owner.encode()).hexdigest()
        with closing(sqlite3.connect(database_path)) as database, database:
            database.execute("BEGIN IMMEDIATE")
            if update.confirmed:
                database.execute("INSERT OR IGNORE INTO problem_confirmations VALUES (?, ?)", (key, owner_hash))
            else:
                database.execute("DELETE FROM problem_confirmations WHERE problem_key = ? AND owner_hash = ?",
                                 (key, owner_hash))
            return counts(database, target_id, key, owner_hash)

    return router
