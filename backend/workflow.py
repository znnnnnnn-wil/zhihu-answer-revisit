"""程序调度分析、查证和复核；单个文章任务共享查证预算。"""

from dataclasses import dataclass, field
import json
import logging
import os

from fastapi import HTTPException

from .analysis import AnalysisRequest, AnalysisResponse, Finding, analyze_segments
from .evidence import known_evidence, trusted_hosts
from .grounding import IssueGroup, make_record
from .llm import ModelTimeout
from .research import ResearchAgent
from .review import review_findings, review_payload, supported_suggestions, validate_findings, validate_groups


logger = logging.getLogger(__name__)


@dataclass
class VersionReview:
    findings: list[Finding] = field(default_factory=list)
    groups: list[IssueGroup] = field(default_factory=list)
    pending: list[Finding] = field(default_factory=list)
    message: str | None = None


class ArticleWorkflow:
    def __init__(self, active, *, title="", target_environment=""):
        self.active = active
        self.title = title
        self.target_environment = target_environment
        self.records = {}
        self.research = ResearchAgent(secret=os.environ.get("ZHIHU_ACCESS_SECRET", "").strip(), active=active)

    def analyze(self, request: AnalysisRequest, *, library_context="") -> AnalysisResponse:
        seeds = [make_record(item, "provided") for item in request.evidence]
        text = "\n".join(segment.text for segment in request.segments)
        seeds += [make_record(item, "builtin") for item in known_evidence(text, library_context=library_context)]
        records = self.research.collect(request.segments, seeds, title=self.title, article_context=library_context)
        self.records.update((item.id, item) for item in records)
        if not self.active():
            return AnalysisResponse()
        return analyze_segments(request, library_context=library_context, prepared_records=records)

    def finish(self, findings, segments) -> VersionReview:
        if not findings or not self.active():
            return VersionReview()

        records = list(self.records.values())
        if not any(record.origin == "fetched" for record in records):
            return VersionReview(pending=findings, message="未取得可复核的来源正文。")
        if not review_fits(findings, records, segments, self.title, self.target_environment):
            return VersionReview(pending=findings, message="本次内容超出版本复核范围。")

        approved_fixes = set()
        result = VersionReview(pending=findings)
        try:
            decision = review_findings(findings, records, segments, title=self.title, target_environment=self.target_environment)
            if not self.active():
                return VersionReview()
            confirmed, pending, support = validate_findings(decision, findings, records, segments)
            approved_fixes.update(supported_suggestions(decision, confirmed, records))
            groups = validate_groups(decision, confirmed, records, support_by_finding_id=support)
            result = VersionReview(confirmed, groups, pending, "部分版本提醒缺少可核实的依据。" if pending else None)
            pending_ids = {item.id for item in pending}
            followups = [item for item in decision.followups
                         if set(item.findingIds) <= pending_ids and set(item.hosts) & trusted_hosts()]
            if followups and not self.research.exhausted:
                self._complete_followups(result, support, followups, findings, segments, approved_fixes)
        except (HTTPException, OSError, ValueError, TypeError) as error:
            timed_out = isinstance(error, (ModelTimeout, TimeoutError))
            logger.warning("Version review failed: %s, status=%s, timeout=%s, pending=%d",
                           type(error).__name__, getattr(error, "status_code", None), timed_out, len(result.pending))
            result.message = "版本复核超时。" if timed_out else "版本复核未完成。"
        if not self.active():
            return VersionReview()
        published = {item.id: item if item.id in approved_fixes else item.model_copy(update={
            "suggestion": "具体改法尚未核实，请查看下方官方文档。"
        }) for item in result.findings}
        for group in result.groups:
            suggestions = {published[key].suggestion for key in group.findingIds}
            group.suggestion = suggestions.pop() if len(suggestions) == 1 else None
            group.findingIds = [published[key].id for key in group.findingIds]
        result.findings = list(published.values())
        return result

    def _complete_followups(self, result, support, followups, findings, segments, approved_fixes):
        affected = {item for followup in followups for item in followup.findingIds}
        reread = self.research.collect(segments_for_followup(segments, result.pending, followups), [], followups,
                                       title=self.title)
        has_new_evidence = any(item.origin == "fetched" and item.id not in self.records for item in reread)
        self.records.update((item.id, item) for item in reread)
        if not has_new_evidence or not self.active():
            return
        records = list(self.records.values())
        reviewed = [item for item in findings if item.id in support or item.id in affected]
        if not review_fits(reviewed, records, segments, self.title, self.target_environment):
            result.message = "补查资料超出版本复核范围。"
            return
        decision = review_findings(reviewed, records, segments, title=self.title, target_environment=self.target_environment)
        if not self.active():
            return
        newly_confirmed, pending, more_support = validate_findings(decision, reviewed, records, segments)
        approved_fixes.difference_update(more_support)
        approved_fixes.update(supported_suggestions(decision, newly_confirmed, records))
        unresolved_ids = {item.id for item in pending}
        dismissed = {item.id for item in reviewed} - unresolved_ids - more_support.keys()
        combined_support = {item: citations for item, citations in support.items() if item not in dismissed}
        combined_support.update(more_support)
        confirmed = [item for item in findings if item.id in combined_support]
        groups = validate_groups(decision, confirmed, records, support_by_finding_id=combined_support)

        # A successful supplement may extend a group. Keep earlier groups if the
        # second response does not cover them in full.
        for previous in result.groups:
            members = set(previous.findingIds)
            if not members <= combined_support.keys():
                continue
            if not any(members.issubset(group.findingIds) for group in groups):
                groups = [group for group in groups if members.isdisjoint(group.findingIds)]
                groups.append(previous)
        still_pending = {item.id for item in pending}
        result.findings = confirmed
        result.groups = groups
        result.pending = [item for item in result.pending if item.id not in affected or item.id in still_pending]
        result.message = "部分版本提醒缺少可核实的依据。" if result.pending else None


def review_fits(findings, records, segments, title="", target_environment=""):
    if len(findings) > 80:
        return False
    payload = review_payload(findings, records, segments, title, target_environment=target_environment)
    return len(json.dumps(payload, ensure_ascii=False)) <= 80000


def segments_for_followup(segments, findings, followups):
    ids = {identity for item in followups for identity in item.findingIds}
    positions = {item.segmentId for item in findings if item.id in ids}
    # 补查只发送相关位置及邻近上下文，最终复核仍读取完整原文。
    targets = {index for index, item in enumerate(segments) if item.id in positions}
    indices = {neighbor for index in targets
               for neighbor in (index - 1, index, index + 1) if 0 <= neighbor < len(segments)}
    selected, size = set(), 0
    for index in sorted(targets) + sorted(indices - targets):
        segment = segments[index]
        if size + len(segment.text) > 16000:
            continue
        selected.add(index)
        size += len(segment.text)
    return [segments[index] for index in sorted(selected)]
