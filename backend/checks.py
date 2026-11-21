"""整篇检查 API 与应用实例内的后台任务管理。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
from threading import RLock
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator

from . import llm
from .analysis import Finding, Segment
from .article_check import (MIN_SCAN_SPLIT, REVIEW_BATCH_SIZE, SCAN_LIMIT, SCAN_PROMPT, CheckedProblem, ReviewCandidate, Scan, Suspect,
                            anchored_position, article_windows, collect_sources, group_migrations, materialize_review,
                            numpy_dtype_suspects, original_positions, review_candidates, review_window, same_problem,
                            scan_split, window_context)
from .confirmations import ProblemSnapshot, load_confirmed_problems, normalized
from .evidence import Evidence
from .source import ZhihuSource, content_key
from .grounding import IssueGroup


logger = logging.getLogger(__name__)
HISTORY_LIMIT = 20
LONG_WINDOW_REVIEW_BATCH_SIZE = 4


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
    unverifiedConfirmations: int = 0
    confirmationProblems: dict[str, ProblemSnapshot] = Field(default_factory=dict, exclude=True)
    confirmationRules: dict[str, str] = Field(default_factory=dict, exclude=True)
    checked: int = 0
    total: int


@dataclass
class WindowResult:
    problems: list[CheckedProblem] = field(default_factory=list)
    valid_history: set[str] = field(default_factory=set)
    unlocated: int = 0
    tutorial: bool = False
    insufficient: bool = False
    limited: bool = False
    reviewed: bool = False
    completed: bool = False


@dataclass(frozen=True)
class ScanSpan:
    start: int
    end: int
    can_split: bool = True


@dataclass
class Job:
    state: CheckState
    request: CheckRequest
    key: str
    created: float
    windows: dict[int, WindowResult] = field(default_factory=dict)
    history: list[ProblemSnapshot] = field(default_factory=list)
    spans: list[ScanSpan] = field(default_factory=list)


FINISHED = {"completed", "skipped", "failed", "stopped"}


def _key(request: CheckRequest, owner: str | None, history: list[ProblemSnapshot]) -> str:
    payload = request.model_dump(mode="json")
    parts = urlsplit(str(request.sourceUrl))
    payload["sourceUrl"] = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return sha256(json.dumps([owner, payload, [item.key for item in history]],
                             sort_keys=True, ensure_ascii=False).encode()).hexdigest()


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

    def __init__(self, max_workers: int = 2, ttl: float = 30 * 60, capacity: int = 32,
                 database_path: Path | None = None):
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="article-check")
        self._lock = RLock()
        self._jobs: dict[str, Job] = {}
        self._pending: set[str] = set()
        self._ttl = ttl
        self._capacity = capacity
        self._closed = False
        self._database_path = database_path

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

    def _update(self, identity: str, *, windows: dict[int, WindowResult] | None = None,
                spans: list[ScanSpan] | None = None, **changes) -> bool:
        with self._lock:
            job = self._jobs.get(identity)
            if job is None or job.state.phase in FINISHED:
                return False
            if windows is not None:
                job.windows = windows
            if spans is not None:
                job.spans = spans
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
        history = (load_confirmed_problems(self._database_path, str(request.sourceUrl), HISTORY_LIMIT + 1)
                   if self._database_path is not None else [])
        key = _key(request, owner, history)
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
                job = Job(state, request, key, monotonic(), previous.windows.copy(), history, previous.spans.copy())
            else:
                classify = request.automatic
                state = CheckState(id=identity, phase="classifying" if classify else "checking",
                                   message="正在判断文章是否为教程…" if classify else "正在准备核查…",
                                   total=sum(1 for _ in article_windows(request.article)))
                job = Job(state, request, key, monotonic(), history=history)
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
        article_key = content_key(str(request.sourceUrl))
        assert article_key is not None
        context = request.model_dump(include={"title", "errorReport", "targetEnvironment"}, exclude_none=True)
        windows = job.windows.copy()
        spans = job.spans.copy() or [ScanSpan(start, start + len(text)) for start, text in article_windows(body)]
        checked = sum(window.completed for window in windows.values())
        failures = []
        scan_timed_out = False
        review_timed_out = False
        scan_progress = ""
        sources_by_question = {}
        pending_history = {item.key for item in job.history[HISTORY_LIMIT:]}
        previous_positions = {}
        for item in job.history[:HISTORY_LIMIT]:
            positions = original_positions(body, item.quote)
            if not positions and not request.omittedCharacters:
                continue
            pending_history.add(item.key)
            position = anchored_position(body, item, positions)
            if position is not None:
                previous_positions[item.key] = (item, position)

        def get_sources(suspect):
            if not self._update(identity):
                return []
            return collect_sources(suspect, body, request.evidence, secret, active=lambda: self._update(identity))

        with ThreadPoolExecutor(max_workers=4) as executor:
            index = 0
            while index < len(spans):
                span = spans[index]
                index += 1
                start, end = span.start, span.end
                text = body[start:end]
                long_window = len(text) >= MIN_SCAN_SPLIT or not span.can_split
                previous = windows.get(start)
                if previous is not None and previous.completed:
                    continue
                if not self._update(identity):
                    return
                current_context = {**context, **window_context(body, start, text)}
                result = WindowResult()
                window_history = {}
                for item, position in previous_positions.values():
                    if start <= position and position + len(item.quote) <= start + len(text):
                        local_position = position - start
                        key = (local_position, item.quote, normalized(item.question).casefold())
                        suspect = Suspect(quote=item.quote, question=item.question, referenceUrl=item.evidenceUrl)
                        window_history.setdefault(key, []).append(ReviewCandidate(suspect, local_position, item))
                candidates = []
                scan = None
                scan_error = None
                try:
                    scan = llm.model_response(Scan, settings, SCAN_PROMPT, {**current_context, "text": text}, timeout=45)
                except HTTPException as error:
                    logger.warning("Article scan window %s failed (%s)", start, type(error).__name__)
                    scan_error = error
                timed_out = isinstance(scan_error, llm.ModelTimeout)
                reached_limit = scan is not None and (scan.isTutorial or not request.automatic) and len(scan.suspects) == SCAN_LIMIT
                split = scan_split(text) if span.can_split and (timed_out or reached_limit) else None
                if split is not None:
                    middle = start + split
                    index -= 1
                    spans[index:index + 1] = [ScanSpan(start, middle, False), ScanSpan(middle, end, False)]
                    windows.pop(start, None)
                    scan_progress = "初筛超时，正在分段补查…" if timed_out else "正文较长，正在分段核对…"
                    if not self._update(identity, phase="checking", message=scan_progress, total=len(spans)):
                        return
                    continue
                failed = scan_error is not None
                if scan_error is not None:
                    failures.append(scan_error)
                    scan_timed_out |= timed_out
                if scan is not None:
                    result.tutorial = scan.isTutorial
                    if not request.automatic or scan.isTutorial:
                        dtype_suspects = numpy_dtype_suspects(text, body) if long_window else []
                        dtype_quotes = {suspect.quote for suspect in dtype_suspects}
                        suspects = dtype_suspects + [suspect for suspect in scan.suspects if suspect.quote not in dtype_quotes]
                        matches, missing, truncated = review_candidates(text, suspects)
                        result.limited = truncated or reached_limit
                        result.unlocated = missing
                        for suspect, position in matches:
                            key = (position, suspect.quote, normalized(suspect.question).casefold())
                            candidates.extend(window_history.pop(key, []) or [ReviewCandidate(suspect, position)])
                candidates.extend(item for items in window_history.values() for item in items)
                locations = {(item.position, item.suspect.quote): _locate(
                    request, body, start + item.position, item.suspect.quote) for item in candidates}
                candidates = [item for item in candidates if locations[item.position, item.suspect.quote] is not None]
                result.unlocated += sum(location is None for location in locations.values())
                batch_size = LONG_WINDOW_REVIEW_BATCH_SIZE if long_window else REVIEW_BATCH_SIZE
                for begin in range(0, len(candidates), batch_size):
                    message = scan_progress or "正在查找资料并复核版本问题…"
                    if not self._update(identity, phase="checking", message=message):
                        return
                    batch = candidates[begin:begin + batch_size]
                    try:
                        tasks = []
                        for candidate in batch:
                            suspect = candidate.suspect
                            key = (suspect.question.strip().casefold(), suspect.quote, suspect.referenceUrl)
                            if key not in sources_by_question:
                                sources_by_question[key] = executor.submit(get_sources, suspect)
                            tasks.append(sources_by_question[key])
                        sources = [task.result() for task in tasks]
                        if not self._update(identity):
                            return
                        if long_window and any(not items for items in sources):
                            supported = [(candidate, items) for candidate, items in zip(batch, sources) if items]
                            result.insufficient = True
                            if not supported:
                                continue
                            batch = [candidate for candidate, _ in supported]
                            sources = [items for _, items in supported]
                        decision = review_window(text, current_context, batch, sources, reviewer, compact=long_window)
                        reviewed, still_valid = materialize_review(decision, batch, sources, lambda pos, quote: locations[pos, quote],
                                                                  article=body, article_key=article_key, start=start)
                        result.problems.extend(reviewed)
                        result.valid_history.update(still_valid)
                        result.reviewed = True
                        result.insufficient |= (decision.insufficientEvidence or any(not items for items in sources)
                                                or len(reviewed) < len(decision.findings))
                    except HTTPException as error:
                        logger.warning("Article review window %s failed (%s)", start, type(error).__name__)
                        if not failed:
                            failures.append(error)
                        failed = True
                        if not isinstance(error, llm.ModelTimeout):
                            break
                        review_timed_out = True
                if failed:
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
            message = "教程初筛超时，请重新检查。" if scan_timed_out else str(failures[0].detail)
            if review_timed_out and not scan_timed_out:
                message = "教程复核超时，请重新检查。"
            self._update(identity, spans=spans, phase="failed", message=message,
                         unverifiedConfirmations=len(pending_history))
            return
        tutorial_found = any(result.tutorial for result in results)
        if request.automatic and not tutorial_found and not failures and not request.omittedCharacters and not pending_history:
            self._update(identity, phase="skipped", message="未识别为软件技术教程，已跳过自动检查。")
            return
        incomplete = bool(failures or request.omittedCharacters or any(result.limited for result in results))
        message = "部分正文未完成检查。" if incomplete else "版本检查已完成。"
        if scan_timed_out:
            message = "部分正文初筛超时。"
        elif review_timed_out:
            message = "部分正文复核超时。"
        valid_history = {key for result in results for key in result.valid_history}
        contradicted = [previous_positions[key] for key in valid_history]
        merged = []
        for item in (problem for result in results for problem in result.problems):
            if any(same_problem(item, pos, old) for old, pos in contradicted):
                continue
            if any(same_problem(item, kept.position, kept.snapshot) for kept in merged):
                continue
            prior = next((old for old, pos in previous_positions.values() if same_problem(item, pos, old)), None)
            merged.append(replace(item, snapshot=prior) if prior else item)
        merged.sort(key=lambda problem: problem.position)
        groups, confirmation_rules = group_migrations(merged)
        self._update(identity, windows=windows, spans=spans, phase="completed", message=message,
                     findings=[item.finding for item in merged],
                     groups=groups, confirmationRules=confirmation_rules,
                     confirmationProblems={item.finding.id: item.snapshot for item in merged},
                     unverifiedConfirmations=len(pending_history - {item.snapshot.key for item in merged} - valid_history),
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
