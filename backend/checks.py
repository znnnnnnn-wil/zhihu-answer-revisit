"""整篇检查 API 与应用实例内的后台任务管理。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
import os
from threading import RLock
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator

from . import llm
from .analysis import Finding, Segment
from .article_check import (REVIEW_BATCH_SIZE, SCAN_LIMIT, SCAN_PROMPT, Scan, article_windows, collect_sources,
                            materialize_review, review_candidates, review_window, window_context)
from .evidence import Evidence
from .source import ZhihuSource
from .grounding import IssueGroup


logger = logging.getLogger(__name__)


class CheckRequest(ZhihuSource):
    title: str = Field(default="", max_length=500)
    text: str | None = Field(default=None, min_length=1, max_length=100000)
    segments: list[Segment] = Field(default_factory=list, max_length=1000)
    automatic: bool = True
    errorReport: str | None = Field(default=None, max_length=2000)
    targetEnvironment: str | None = Field(default=None, max_length=500)
    evidence: list[Evidence] = Field(default_factory=list, max_length=8)
    omittedCharacters: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_content(self):
        if self.text is not None:
            if not self.text.strip() or self.segments:
                raise ValueError("请传入有效正文，正文与旧版片段只能传一种。")
            return self
        if not self.segments:
            raise ValueError("请传入有效正文。")
        if any(not segment.text.strip() for segment in self.segments):
            raise ValueError("请传入有效的正文片段。")
        if len({segment.id for segment in self.segments}) != len(self.segments):
            raise ValueError("正文片段的 ID 必须唯一。")
        if sum(len(segment.text) for segment in self.segments) > 100000:
            raise ValueError("文章总长度不能超过 100000 字符。")
        return self

    @property
    def article(self) -> str:
        return self.text if self.text is not None else "\n\n".join(segment.text for segment in self.segments)


Phase = Literal["classifying", "checking", "completed", "skipped", "failed", "stopped"]


class CheckState(BaseModel):
    id: str
    phase: Phase
    message: str
    findings: list[Finding] = Field(default_factory=list)
    groups: list[IssueGroup] = Field(default_factory=list)
    insufficientEvidence: bool = False
    unlocatedCandidates: int = 0
    incomplete: bool = False
    retryableWindows: int = 0
    checked: int = 0
    total: int


@dataclass
class WindowResult:
    findings: list[Finding] = field(default_factory=list)
    unlocated: int = 0
    tutorial: bool = False
    insufficient: bool = False
    limited: bool = False
    reviewed: bool = False
    completed: bool = False


@dataclass
class Job:
    state: CheckState
    request: CheckRequest
    key: str
    created: float
    windows: dict[int, WindowResult] = field(default_factory=dict)


FINISHED = {"completed", "skipped", "failed", "stopped"}


def _key(request: CheckRequest, owner: str | None) -> str:
    payload = request.model_dump(mode="json")
    parts = urlsplit(str(request.sourceUrl))
    payload["sourceUrl"] = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return sha256(json.dumps([owner, payload], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _locate(request: CheckRequest, body: str, position: int, quote: str) -> tuple[str, int | None] | None:
    if request.text is not None:
        # DOM offsets count UTF-16 code units. Python string indices count code points.
        return "article", len(body[:position].encode("utf-16-le", errors="surrogatepass")) // 2
    start = 0
    for segment in request.segments:
        end = start + len(segment.text)
        if start <= position and position + len(quote) <= end:
            return segment.id, None
        start = end + 2
    return None


class CheckManager:
    """单个应用实例的内存任务与线程池；由应用 lifespan 创建和关闭。"""

    def __init__(self, max_workers: int = 2, ttl: float = 30 * 60, capacity: int = 32):
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="article-check")
        self._lock = RLock()
        self._jobs: dict[str, Job] = {}
        self._pending: set[str] = set()
        self._ttl = ttl
        self._capacity = capacity
        self._closed = False

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for job in self._jobs.values():
                if job.state.phase not in FINISHED:
                    job.state.phase = "stopped"
                    job.state.message = "服务正在关闭，检查已停止。"
        # 先停止状态更新，再取消尚未执行的任务，等待已发出的请求释放线程。
        self._executor.shutdown(wait=True, cancel_futures=True)
        with self._lock:
            self._pending.clear()

    def _prune(self) -> None:
        now = monotonic()
        for identity, job in list(self._jobs.items()):
            if now - job.created >= self._ttl:
                del self._jobs[identity]

    def _update(self, identity: str, *, windows: dict[int, WindowResult] | None = None, **changes) -> bool:
        with self._lock:
            job = self._jobs.get(identity)
            if job is None or job.state.phase in FINISHED:
                return False
            if windows is not None:
                job.windows = windows
            for name, value in changes.items():
                setattr(job.state, name, value)
            return True

    def _get(self, identity: str) -> Job:
        self._prune()
        job = self._jobs.get(identity)
        if job is None:
            raise HTTPException(404, "检查记录已过期或服务已重启，请重新检查。")
        return job

    def start(self, request: CheckRequest, owner: str | None = None) -> CheckState:
        key = _key(request, owner)
        with self._lock:
            if self._closed:
                raise HTTPException(503, "检查服务正在关闭，请稍后重试。")
            self._prune()
            previous = None
            if request.automatic:
                previous = next((job for job in reversed(self._jobs.values())
                                 if job.key == key and job.state.phase not in {"failed", "stopped"}), None)
                if previous is not None and not previous.state.retryableWindows:
                    return previous.state.model_copy(deep=True)
            if len(self._jobs) >= self._capacity:
                for identity, job in list(self._jobs.items()):
                    if job.state.phase in FINISHED:
                        del self._jobs[identity]
                        if len(self._jobs) < self._capacity:
                            break
            if len(self._jobs) >= self._capacity or len(self._pending) >= self._capacity:
                raise HTTPException(429, "当前检查任务较多，请稍后重试。")
            identity = uuid4().hex
            if previous is not None:
                state = previous.state.model_copy(deep=True, update={
                    "id": identity, "phase": "checking", "message": "正在补查未完成的正文…", "retryableWindows": 0,
                })
                job = Job(state, request, key, monotonic(), previous.windows.copy())
            else:
                classify = request.automatic
                state = CheckState(id=identity, phase="classifying" if classify else "checking",
                                   message="正在判断文章是否为教程…" if classify else "正在准备核查…",
                                   total=sum(1 for _ in article_windows(request.article)))
                job = Job(state, request, key, monotonic())
            self._jobs[state.id] = job
            self._pending.add(state.id)
            try:
                self._executor.submit(self._run, job)
            except RuntimeError:
                self._pending.discard(state.id)
                del self._jobs[state.id]
                raise HTTPException(503, "检查服务正在关闭，请稍后重试。") from None
            return state.model_copy(deep=True)

    def get(self, identity: str) -> CheckState:
        with self._lock:
            return self._get(identity).state.model_copy(deep=True)

    def confirmation_snapshot(self, identity: str):
        with self._lock:
            job = self._get(identity)
            return job.state.model_copy(deep=True), str(job.request.sourceUrl)

    def stop(self, identity: str) -> CheckState:
        with self._lock:
            job = self._get(identity)
            if job.state.phase not in FINISHED:
                job.state.phase = "stopped"
                job.state.message = "已停止检查。"
            return job.state.model_copy(deep=True)

    def _run(self, job: Job):
        identity = job.state.id
        try:
            if not self._update(identity):
                return
            self._check_article(job)
        except HTTPException as error:
            self._update(identity, phase="failed", message=str(error.detail))
        except Exception:
            self._update(identity, phase="failed", message="检查未完成，模型服务暂时不可用或返回了无效结果，请重试。")
        finally:
            with self._lock:
                self._pending.discard(identity)

    def _check_article(self, job: Job):
        identity, request = job.state.id, job.request
        settings = llm.model_settings()
        reviewer = llm.review_settings(settings)
        secret = os.environ.get("ZHIHU_ACCESS_SECRET", "").strip()
        body = request.article
        context = request.model_dump(include={"title", "errorReport", "targetEnvironment"}, exclude_none=True)
        windows = job.windows.copy()
        checked = sum(window.completed for window in windows.values())
        failures = []
        sources_by_question = {}

        def get_sources(suspect):
            if not self._update(identity):
                return []
            return collect_sources(suspect, body, request.evidence, secret, active=lambda: self._update(identity))

        with ThreadPoolExecutor(max_workers=4) as executor:
            for start, text in article_windows(body):
                previous = windows.get(start)
                if previous is not None and previous.completed:
                    continue
                if not self._update(identity):
                    return
                current_context = {**context, **window_context(body, start, text)}
                result = WindowResult()
                try:
                    scan = llm.model_response(Scan, settings, SCAN_PROMPT, {**current_context, "text": text}, timeout=45)
                    result.tutorial = scan.isTutorial
                    if not request.automatic or scan.isTutorial:
                        matches, missing, truncated = review_candidates(text, scan.suspects)
                        result.limited = truncated or len(scan.suspects) == SCAN_LIMIT
                        locations = {(position, suspect.quote): _locate(request, body, start + position, suspect.quote)
                                     for suspect, position in matches}
                        candidates = [(suspect, position) for suspect, position in matches
                                      if locations[position, suspect.quote] is not None]
                        result.unlocated = missing + len(matches) - len(candidates)
                        for begin in range(0, len(candidates), REVIEW_BATCH_SIZE):
                            if not self._update(identity, phase="checking", message="正在查找资料并复核版本问题…"):
                                return
                            batch = candidates[begin:begin + REVIEW_BATCH_SIZE]
                            tasks = []
                            for suspect, _ in batch:
                                key = (suspect.question.strip().casefold(), suspect.quote, suspect.referenceUrl)
                                if key not in sources_by_question:
                                    sources_by_question[key] = executor.submit(get_sources, suspect)
                                tasks.append(sources_by_question[key])
                            sources = [task.result() for task in tasks]
                            if not self._update(identity):
                                return
                            decision = review_window(text, current_context, batch, sources, reviewer)
                            reviewed = materialize_review(decision, batch, sources, lambda position, quote: locations[position, quote])
                            result.findings.extend(reviewed)
                            result.reviewed = True
                            result.insufficient |= (decision.insufficientEvidence or any(not items for items in sources)
                                                    or len(reviewed) < len(decision.findings))
                except HTTPException as error:
                    logger.warning("Article check window %s failed (%s)", start, type(error).__name__)
                    failures.append(error)
                    if previous is None or not previous.reviewed or result.reviewed:
                        windows[start] = result
                    continue
                result.completed = True
                windows[start] = result
                checked += 1
                if not self._update(identity, checked=checked):
                    return
        results = [windows[start] for start in sorted(windows)]
        if failures and checked == 0 and not any(result.reviewed for result in results):
            raise failures[0]
        tutorial_found = any(result.tutorial for result in results)
        if request.automatic and not tutorial_found and not failures and not request.omittedCharacters:
            self._update(identity, phase="skipped", message="未识别为软件技术教程，已跳过自动检查。")
            return
        incomplete = bool(failures or request.omittedCharacters or any(result.limited for result in results))
        message = "部分正文未完成检查。" if incomplete else "版本检查已完成。"
        self._update(identity, windows=windows, phase="completed", message=message,
                     findings=[finding for result in results for finding in result.findings],
                     insufficientEvidence=any(result.insufficient for result in results),
                     unlocatedCandidates=sum(result.unlocated for result in results), incomplete=incomplete,
                     retryableWindows=len(failures) if request.automatic else 0)


router = APIRouter(prefix="/api/checks")


def get_manager(request: Request) -> CheckManager:
    return request.app.state.check_manager


Manager = Annotated[CheckManager, Depends(get_manager)]


@router.post("", response_model=CheckState)
def start_check(request: CheckRequest, response: Response, manager: Manager,
                owner: str | None = Header(default=None, alias="X-Revisit-Owner", min_length=32, max_length=128)) -> CheckState:
    response.headers["Cache-Control"] = "no-store"
    return manager.start(request, owner)


@router.get("/{identity}", response_model=CheckState)
def get_check(identity: str, response: Response, manager: Manager) -> CheckState:
    response.headers["Cache-Control"] = "no-store"
    return manager.get(identity)


@router.delete("/{identity}", response_model=CheckState)
def stop_check(identity: str, response: Response, manager: Manager) -> CheckState:
    response.headers["Cache-Control"] = "no-store"
    return manager.stop(identity)
