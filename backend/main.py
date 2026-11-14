from contextlib import asynccontextmanager, closing
from hashlib import sha256
import json
from pathlib import Path
import os
import re
import sqlite3
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field, HttpUrl

from .analysis import router as analysis_router
from .checks import router as checks_router


class Correction(BaseModel):
    id: str
    sourceUrl: str
    quote: str
    summary: str
    affectedVersions: str
    suggestion: str
    evidenceUrl: str
    verificationStatus: Literal["reader-confirmed", "reproduced"] | None = None
    verifiedEnvironment: str | None = None
    canWithdraw: bool = False


class CorrectionsResponse(BaseModel):
    corrections: list[Correction]


class CorrectionSubmission(BaseModel):
    sourceUrl: str = Field(min_length=1, max_length=4096)
    quote: str = Field(min_length=1, max_length=2000)
    summary: str = Field(min_length=1, max_length=1000)
    affectedVersions: str = Field(min_length=1, max_length=200)
    suggestion: str = Field(min_length=1, max_length=2000)
    evidenceUrl: HttpUrl
    verificationStatus: Literal["reader-confirmed"] = "reader-confirmed"
    verifiedEnvironment: str | None = Field(default=None, max_length=500)


class CorrectionResponse(BaseModel):
    correction: Correction


SEED = Correction(
    id="python-collections-iterable",
    sourceUrl="https://www.zhihu.com/en/article/3307371035",
    quote="elif isinstance(text, collections.Iterable):",
    summary="Python 3.10 移除了 collections 中的 Iterable 旧别名。输入进入这个分支时，旧代码会抛出 AttributeError。",
    affectedVersions="Python 3.10+",
    suggestion="加入 from collections.abc import Iterable，将这一行改为 elif isinstance(text, Iterable):。",
    evidenceUrl="https://docs.python.org/3.10/whatsnew/3.10.html#removed",
    verificationStatus="reproduced",
    verifiedEnvironment="Python 3.10.11，仅验证 Iterable 旧别名报错，以及修改后列表与整数的判断结果。",
)

CORRECTION_COLUMNS = (
    "id, sourceUrl, quote, summary, affectedVersions, suggestion, evidenceUrl, "
    "verificationStatus, verifiedEnvironment"
)


def content_key(url: str) -> str | None:
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
    except ValueError:
        return None

    if parts.scheme not in ("https", "http") or parts.username is not None:
        return None

    if host == "zhuanlan.zhihu.com":
        article = re.fullmatch(r"/p/([0-9]+)/?", parts.path)
        if article:
            return f"article:{article[1]}"

    if host in ("www.zhihu.com", "zhihu.com"):
        article = re.fullmatch(r"/en/article/([0-9]+)/?", parts.path)
        if article:
            return f"article:{article[1]}"

        answer = re.fullmatch(r"/(?:question/[0-9]+/|en/)?answer/([0-9]+)/?", parts.path)
        if answer:
            return f"answer:{answer[1]}"

    return None


def initialize_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        database.execute(
            """
            CREATE TABLE IF NOT EXISTS corrections (
                id TEXT PRIMARY KEY NOT NULL,
                content_key TEXT NOT NULL,
                sourceUrl TEXT NOT NULL,
                quote TEXT NOT NULL,
                summary TEXT NOT NULL,
                affectedVersions TEXT NOT NULL,
                suggestion TEXT NOT NULL,
                evidenceUrl TEXT NOT NULL,
                verificationStatus TEXT,
                verifiedEnvironment TEXT
            )
            """
        )
        database.execute(
            "CREATE INDEX IF NOT EXISTS corrections_content_key ON corrections(content_key)"
        )
        columns = {row[1] for row in database.execute("PRAGMA table_info(corrections)")}
        if "verificationStatus" not in columns:
            database.execute("ALTER TABLE corrections ADD COLUMN verificationStatus TEXT")
        if "verifiedEnvironment" not in columns:
            database.execute("ALTER TABLE corrections ADD COLUMN verifiedEnvironment TEXT")
        if "owner_hash" not in columns:
            database.execute("ALTER TABLE corrections ADD COLUMN owner_hash TEXT")
        seed_key = content_key(SEED.sourceUrl)
        assert seed_key is not None
        insert_correction(database, seed_key, SEED)
        database.execute(
            """
            UPDATE corrections SET verificationStatus = ?, verifiedEnvironment = ?
            WHERE id = ? AND verificationStatus IS NULL
            """,
            (SEED.verificationStatus, SEED.verifiedEnvironment, SEED.id),
        )


def insert_correction(database: sqlite3.Connection, key: str, correction: Correction) -> None:
    database.execute(
        """
        INSERT INTO corrections (
            id, content_key, sourceUrl, quote, summary, affectedVersions, suggestion, evidenceUrl,
            verificationStatus, verifiedEnvironment
        ) VALUES (
            :id, :content_key, :sourceUrl, :quote, :summary, :affectedVersions, :suggestion, :evidenceUrl,
            :verificationStatus, :verifiedEnvironment
        ) ON CONFLICT(id) DO NOTHING
        """,
        {**correction.model_dump(), "content_key": key},
    )


def owned_correction(row: sqlite3.Row, owner_hash: str | None) -> Correction:
    return Correction(**row, canWithdraw=bool(owner_hash and row["owner_hash"] == owner_hash
                                              and row["verificationStatus"] == "reader-confirmed"))


def create_app(database_path: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        initialize_database(database_path)
        yield

    app = FastAPI(title="知乎教程勘误", lifespan=lifespan)
    app.include_router(analysis_router)
    app.include_router(checks_router)

    @app.get("/api/corrections", response_model_exclude_none=True)
    def list_corrections(response: Response, url: str = Query(min_length=1, max_length=4096),
                         owner: str | None = Header(default=None, alias="X-Revisit-Owner", min_length=32, max_length=128)) -> CorrectionsResponse:
        response.headers["Cache-Control"] = "private, no-store"
        owner_hash = sha256(owner.encode()).hexdigest() if owner else None
        key = content_key(url)
        if key is None:
            return CorrectionsResponse(corrections=[])

        with closing(sqlite3.connect(database_path)) as database:
            database.row_factory = sqlite3.Row
            rows = database.execute(
                f"SELECT {CORRECTION_COLUMNS}, owner_hash FROM corrections WHERE content_key = ? ORDER BY id",
                (key,),
            ).fetchall()

        return CorrectionsResponse(corrections=[owned_correction(row, owner_hash) for row in rows])

    @app.post("/api/corrections", response_model_exclude_none=True)
    def share_correction(submission: CorrectionSubmission,
                         owner: str | None = Header(default=None, alias="X-Revisit-Owner", min_length=32, max_length=128)) -> CorrectionResponse:
        owner_hash = sha256(owner.encode()).hexdigest() if owner else None
        key = content_key(submission.sourceUrl)
        if key is None:
            raise HTTPException(status_code=422, detail="请提供知乎专栏文章或具体回答的链接。")

        details = submission.model_dump(mode="json", exclude={"sourceUrl", "verificationStatus"})
        for field in ("quote", "summary", "affectedVersions", "suggestion"):
            details[field] = details[field].strip()
            if not details[field]:
                raise HTTPException(status_code=422, detail=f"{field} 不能为空。")

        if details["verifiedEnvironment"] is not None:
            details["verifiedEnvironment"] = details["verifiedEnvironment"].strip() or None
        identity = json.dumps([key, details, owner_hash] if owner_hash else [key, details], sort_keys=True, ensure_ascii=False)
        source = urlsplit(submission.sourceUrl.strip())
        correction = Correction(
            id=f"reader-{sha256(identity.encode('utf-8')).hexdigest()}",
            sourceUrl=f"https://{source.hostname}{source.path.rstrip('/')}",
            verificationStatus="reader-confirmed",
            **details,
        )
        with closing(sqlite3.connect(database_path)) as database, database:
            database.row_factory = sqlite3.Row
            insert_correction(database, key, correction)
            if owner_hash:
                database.execute("UPDATE corrections SET owner_hash = ? WHERE id = ? AND owner_hash IS NULL",
                                 (owner_hash, correction.id))
            row = database.execute(
                f"SELECT {CORRECTION_COLUMNS}, owner_hash FROM corrections WHERE id = ?", (correction.id,)
            ).fetchone()

        return CorrectionResponse(correction=owned_correction(row, owner_hash))

    @app.delete("/api/corrections/{correction_id}")
    def withdraw_correction(correction_id: str,
                            owner: str | None = Header(default=None, alias="X-Revisit-Owner", min_length=32, max_length=128)):
        if not owner:
            raise HTTPException(status_code=403, detail="请在分享这条勘误的浏览器中撤回。")
        owner_hash = sha256(owner.encode()).hexdigest()
        with closing(sqlite3.connect(database_path)) as database, database:
            database.execute("DELETE FROM corrections WHERE id = ? AND owner_hash = ? AND verificationStatus = ?",
                             (correction_id, owner_hash, "reader-confirmed"))
            if database.execute("SELECT 1 FROM corrections WHERE id = ?", (correction_id,)).fetchone():
                raise HTTPException(status_code=403, detail="只能撤回当前浏览器分享的勘误。")
        return {"withdrawn": True}

    return app


default_database = Path(__file__).with_name("corrections.sqlite3")
app = create_app(Path(os.environ.get("ZHIHU_CORRECTIONS_DB", default_database)))
