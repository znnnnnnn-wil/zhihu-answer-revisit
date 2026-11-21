"""一次检查中的依据快照、原句引用与问题组；不预置领域规则。"""

from hashlib import sha256
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints

from .evidence import Evidence


class EvidenceRecord(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str = Field(min_length=1, max_length=100)
    url: HttpUrl
    excerpt: str = Field(min_length=1, max_length=6000)
    origin: Literal["builtin", "provided", "search", "fetched"]
    passages: list[str] | None = None
    links: list[Evidence] = Field(default_factory=list, max_length=40)


class EvidenceCitation(BaseModel):
    evidenceId: str = Field(min_length=1, max_length=100)
    quote: str = Field(min_length=1, max_length=2000)


GroupSuggestion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]


class IssueGroup(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    summary: str = Field(min_length=1, max_length=1000)
    affectedVersions: str = Field(min_length=1, max_length=200)
    suggestion: GroupSuggestion | None = None
    findingIds: list[str] = Field(min_length=2, max_length=600)
    citations: list[EvidenceCitation] = Field(min_length=1, max_length=8)
    confirmationKey: str | None = None


def identity(prefix: str, values: list) -> str:
    data = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return prefix + sha256(data.encode("utf-8")).hexdigest()[:24]


def make_record(item: Evidence, origin: str, *, passages: list[str] | None = None,
                links: list[Evidence] | None = None) -> EvidenceRecord:
    contents = [str(item.url), item.excerpt, origin]
    if passages is not None:
        contents.append(passages)
    if links:
        contents.append([link.model_dump(mode="json") for link in links])
    return EvidenceRecord(id=identity("e-", contents), url=item.url, excerpt=item.excerpt,
                          origin=origin, passages=passages, links=links or [])


def quote_exists(quote: str, text: str) -> bool:
    """只验证引文存在性，不把字符串匹配当作语义支持。"""
    normalized = re.sub(r"\s+", " ", quote).strip()
    return bool(normalized) and normalized in re.sub(r"\s+", " ", text)
