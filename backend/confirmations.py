"""Record installation-level confirmations for a concrete checked problem."""

from contextlib import closing
from dataclasses import dataclass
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


class ProblemSnapshot(BaseModel):
    key: str
    quote: str
    before: str
    after: str
    question: str
    issueCode: str
    affectedVersions: str
    evidenceUrl: str
    requiresContext: bool = False


@dataclass(frozen=True)
class ConfirmationLink:
    key: str
    snapshot: ProblemSnapshot | None = None
    legacy_key: str | None = None
    aliases: tuple[str, ...] = ()

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(key for key in (self.key, self.legacy_key, *self.aliases) if key is not None))


def initialize_confirmations(path: Path):
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("""CREATE TABLE IF NOT EXISTS problem_confirmations (
            problem_key TEXT NOT NULL, owner_hash TEXT NOT NULL,
            PRIMARY KEY (problem_key, owner_hash))""")
        database.execute("""CREATE TABLE IF NOT EXISTS confirmed_problems (
            article_key TEXT NOT NULL, problem_key TEXT NOT NULL, snapshot TEXT NOT NULL,
            PRIMARY KEY (article_key, problem_key))""")


def load_confirmed_problems(database_path: Path, source: str, limit: int) -> list[ProblemSnapshot]:
    article = content_key(source)
    if article is None or limit <= 0:
        return []
    with closing(sqlite3.connect(database_path)) as database:
        rows = database.execute("""
            SELECT problem.snapshot
            FROM confirmed_problems AS problem
            WHERE problem.article_key = ?
              AND EXISTS (SELECT 1 FROM problem_confirmations AS vote WHERE vote.problem_key = problem.problem_key)
            ORDER BY problem.problem_key
            LIMIT ?
        """, (article, limit)).fetchall()
    return [ProblemSnapshot.model_validate_json(snapshot) for snapshot, in rows]


def normalized(value):
    return " ".join(unicodedata.normalize("NFC", value).split())


def targets_for(state, source):
    if state.phase not in {"completed", "stopped", "failed"}:
        raise HTTPException(409, "请等待检查完成后确认问题。")
    article = content_key(source)
    members = {member for group in state.groups for member in group.findingIds}
    targets = {}
    findings = [(index, finding, identity("confirmation-", [article, normalized(finding.quote),
                normalized(finding.affectedVersions).casefold(), str(finding.evidenceUrl), normalized(finding.summary)]))
                for index, finding in enumerate(state.findings)]
    occurrences = {}
    for _, _, legacy_key in findings:
        occurrences[legacy_key] = occurrences.get(legacy_key, 0) + 1
    links = {}
    indexes = {}
    for index, finding, legacy_key in findings:
        snapshot = state.confirmationProblems.get(finding.id)
        if snapshot is None:
            target = ConfirmationLink(legacy_key)
        else:
            # Earlier votes were stored without position. Attribute them only when
            # there is a unique match and the underlying quote did not repeat.
            stable_key = identity("problem-vote-", [article, snapshot.key])
            compatible = occurrences[legacy_key] == 1 and not snapshot.requiresContext
            target = ConfirmationLink(stable_key, snapshot, legacy_key if compatible else None)
        links[finding.id] = target
        indexes[finding.id] = index
        if finding.id not in members:
            rule = state.confirmationRules.get(finding.id)
            if rule:
                target = ConfirmationLink(target.key, target.snapshot, target.legacy_key,
                                          (identity("confirmation-", [article, rule]),))
            targets["finding:" + str(index)] = target
    for group in state.groups:
        if not group.confirmationKey:
            continue
        group_key = identity("confirmation-", [article, group.confirmationKey])
        group_members = [links[item] for item in group.findingIds if item in links
                         and state.confirmationRules.get(item) == group.confirmationKey]
        aliases = tuple(key for member in group_members for key in member.keys)
        snapshot = next((member.snapshot for member in group_members if member.snapshot is not None), None)
        target = ConfirmationLink(group_key, snapshot, aliases=aliases)
        targets["group:" + group.id] = target
        # Older extensions still confirm each visible finding by its index.
        for item in group.findingIds:
            if item in indexes and state.confirmationRules.get(item) == group.confirmationKey:
                targets["finding:" + str(indexes[item])] = target
    return targets


def counts(database, target_id, target, owner):
    placeholders = ", ".join("?" for _ in target.keys)
    count, mine = database.execute(
        f"""SELECT COUNT(DISTINCT owner_hash), COALESCE(MAX(owner_hash = ?), 0)
            FROM problem_confirmations WHERE problem_key IN ({placeholders})""",
        (owner, *target.keys),
    ).fetchone()
    return Confirmation(id=target_id, count=count, confirmed=bool(mine))


def create_router(database_path: Path):
    router = APIRouter(prefix="/api/checks/{check_id}/confirmations")

    def snapshot(request, check_id):
        state, source = request.app.state.check_manager.confirmation_snapshot(check_id)
        return content_key(source), targets_for(state, source)

    @router.get("")
    def read_confirmations(check_id: str, request: Request, response: Response, owner: Owner):
        response.headers["Cache-Control"] = "private, no-store"
        _, targets = snapshot(request, check_id)
        owner_hash = sha256(owner.encode()).hexdigest()
        with closing(sqlite3.connect(database_path)) as database:
            return {"targets": [counts(database, key, value, owner_hash) for key, value in targets.items()]}

    @router.put("/{target_id}")
    def update_confirmation(check_id: str, target_id: str, update: ConfirmationUpdate,
                            request: Request, response: Response, owner: Owner) -> Confirmation:
        response.headers["Cache-Control"] = "private, no-store"
        article, targets = snapshot(request, check_id)
        if target_id not in targets:
            raise HTTPException(404, "当前检查中没有这个问题，请重新检查。")
        target = targets[target_id]
        owner_hash = sha256(owner.encode()).hexdigest()
        with closing(sqlite3.connect(database_path)) as database, database:
            database.execute("BEGIN IMMEDIATE")
            if target.legacy_key is not None:
                database.execute("""INSERT OR IGNORE INTO problem_confirmations
                    SELECT ?, owner_hash FROM problem_confirmations WHERE problem_key = ?""",
                    (target.key, target.legacy_key))
                database.execute("DELETE FROM problem_confirmations WHERE problem_key = ?", (target.legacy_key,))
            if update.confirmed:
                database.execute("INSERT OR IGNORE INTO problem_confirmations VALUES (?, ?)", (target.key, owner_hash))
            else:
                placeholders = ", ".join("?" for _ in target.keys)
                database.execute(f"DELETE FROM problem_confirmations WHERE owner_hash = ? AND problem_key IN ({placeholders})",
                                 (owner_hash, *target.keys))
            if target.snapshot is not None:
                database.execute("""INSERT OR IGNORE INTO confirmed_problems
                    SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM problem_confirmations WHERE problem_key = ?)""",
                    (article, target.key, target.snapshot.model_dump_json(), target.key))
            return counts(database, target_id, target, owner_hash)

    return router
