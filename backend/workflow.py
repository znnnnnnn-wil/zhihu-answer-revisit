"""程序调度分析、查证和复核；单个文章任务共享查证预算。"""

import json
import os

from fastapi import HTTPException

from .analysis import AnalysisRequest, AnalysisResponse, analyze_segments
from .evidence import known_evidence, trusted_hosts
from .grounding import make_record
from .research import ResearchAgent
from .review import review_findings, validate_groups


class ArticleWorkflow:
    def __init__(self, active, *, title=""):
        self.active = active
        self.title = title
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

    def finish(self, findings, segments):
        if len(findings) < 2 or not self.active():
            return [], None
        records = list(self.records.values())
        if not records:
            return [], "来源正文不足，提醒暂时分别保留。"
        if not review_fits(findings, records, segments, self.title):
            return [], "本次内容超出归并复核范围，保留逐处提醒。"
        try:
            decision = review_findings(findings, records, segments, title=self.title)
            if not self.active():
                return [], None
            known_ids = {item.id for item in findings}
            followups = [item for item in decision.followups
                         if set(item.findingIds) <= known_ids and set(item.hosts) & trusted_hosts()]
            # 只有一次定向补查和再次复核，避免无界的 Agent 相互调用。
            if followups and not self.research.exhausted:
                records = self.research.collect(segments_for_followup(segments, findings, followups), [], followups,
                                                title=self.title)
                self.records.update((item.id, item) for item in records)
                if not self.active():
                    return [], None
                records = list(self.records.values())
                if not review_fits(findings, records, segments, self.title):
                    return [], "补查资料超出归并复核范围，保留逐处提醒。"
                decision = review_findings(findings, records, segments, title=self.title)
            if not self.active():
                return [], None
            groups = validate_groups(decision, findings, records)
            note = None
            remaining = len(findings) - sum(len(group.findingIds) for group in groups)
            if decision.followups or (self.research.exhausted and remaining):
                note = "部分提醒未能完成归并复核，已分别保留。"
            elif not any(item.origin == "fetched" for item in records):
                note = "未能取得来源正文，提醒暂时分别保留。"
            return groups, note
        except (HTTPException, OSError, ValueError, TypeError):
            return [], "归并复核暂未完成，已保留逐处提醒。"


def review_fits(findings, records, segments, title=""):
    payload = {"findings": [item.model_dump(mode="json") for item in findings], "title": title,
               "segments": [item.model_dump() for item in segments],
               "evidence": [item.model_dump(mode="json") for item in records]}
    return len(findings) <= 80 and len(json.dumps(payload, ensure_ascii=False)) <= 80000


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
