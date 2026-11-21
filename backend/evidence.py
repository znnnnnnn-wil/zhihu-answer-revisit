from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
import json
import os
import re
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field, HttpUrl


class Evidence(BaseModel):
    url: HttpUrl
    excerpt: str = Field(min_length=1, max_length=3000)


class SearchQuery(BaseModel):
    query: str = Field(min_length=1, max_length=240)
    hosts: list[str] = Field(default_factory=list, max_length=3)


class SearchPlan(BaseModel):
    queries: list[SearchQuery] = Field(default_factory=list, max_length=2)


OFFICIAL_HOSTS = {
    "docs.python.org", "docs.pydantic.dev", "pydantic.dev", "pandas.pydata.org",
    "docs.langchain.com", "fastapi.tiangolo.com", "starlette.dev",
    "docs.docker.com", "docs.npmjs.com", "nodejs.org", "learn.microsoft.com",
    "developer.mozilla.org", "vuejs.org", "react.dev", "docs.pytest.org",
    "flask.palletsprojects.com", "docs.sqlalchemy.org",
}


def trusted_hosts() -> set[str]:
    """Additional official domains are configured as comma/space separated hostnames."""
    configured = re.split(r"[,\s]+", os.environ.get("ZHIHU_REFERENCE_HOSTS", ""))
    return OFFICIAL_HOSTS | {
        host.lower() for host in configured
        if re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host)
    }

PANDAS_APPEND_URL = "https://pandas.pydata.org/docs/whatsnew/v2.0.0.html#removal-of-prior-version-deprecations-changes"
NUMPY_INT_URL = "https://numpy.org/doc/1.24/release/1.24.0-notes.html#expired-deprecations"
SELENIUM_LOCATOR_URL = "https://github.com/SeleniumHQ/selenium/blob/selenium-4.3.0/py/CHANGES#L1-L2"
LEGACY_PANDAS_APPEND_URL = "https://pandas.pydata.org/pandas-docs/version/2.0.0/whatsnew/v2.0.0.html#removal-of-prior-version-deprecations-changes"


def article_library_context(text: str) -> str:
    """Keep library names and declarations for interpreting a different batch."""
    lines = text.splitlines()
    names = []
    declarations = {}
    for name in ("pandas", "DataFrame", "pydantic", "BaseModel"):
        pattern = re.compile(rf"\b{name}\b", re.IGNORECASE)
        seen = set()
        for index, line in enumerate(lines):
            if not pattern.search(line):
                continue
            if name not in names:
                names.append(name)
            declaration = re.match(r"\s*(?:from\s+\w|import\s+\w|\w+\s*=\s*(?:\w+\.)?(?:DataFrame|BaseModel)\s*\()", line)
            if declaration is None:
                continue
            excerpt = line.strip()[:480]
            if excerpt in seen:
                continue
            seen.add(excerpt)
            declarations[index] = excerpt
            if len(seen) == 2:
                break
    return "\n".join(names + [declarations[position] for position in sorted(declarations)])


TIME_CLOCK_URL = "https://docs.python.org/3/whatsnew/3.8.html#api-and-feature-removals"


def known_evidence(text: str, *, library_context: str = "") -> list[Evidence]:
    library_text = text + "\n" + library_context
    evidence = []
    if "numpy" in library_text.casefold() and re.search(r"\b(?:np|numpy)\.int\b", text):
        evidence.append(Evidence(url=NUMPY_INT_URL, excerpt=(
            "NumPy 1.24 expired the deprecation of np.int, an alias for the Python built-in int. "
            "Use int for the same alias behavior, or specify a dtype when a particular bit width is required."
        )))
    if "selenium" in library_text.casefold() and re.search(r"\bfind_element_by_id\b", text):
        evidence.append(Evidence(url=SELENIUM_LOCATOR_URL, excerpt=(
            "Selenium Python 4.3.0 removed the deprecated find_element_by_* methods. "
            "Replace find_element_by_id(value) with find_element(By.ID, value)."
        )))
    if re.search(r"\btime\.clock\s*\(", text):
        evidence.append(Evidence(
            url=TIME_CLOCK_URL,
            excerpt="Python 3.8 removed time.clock(), which was deprecated in Python 3.3. "
                    "Use time.perf_counter() for elapsed time or time.process_time() for CPU time.",
        ))
    if "collections.Iterable" in text or re.search(r"from\s+collections\s+import[^\n]*\bIterable\b", text):
        evidence.append(Evidence(
            url="https://docs.python.org/3.10/whatsnew/3.10.html#removed",
            excerpt="Python 3.10 removed deprecated aliases to Collections Abstract Base Classes from the collections module. Iterable is available as collections.abc.Iterable. This establishes a version boundary, not whether an entire tutorial has been executed.",
        ))
    if "pydantic" in library_text.lower() and "BaseSettings" in text:
        evidence.append(Evidence(
            url="https://docs.pydantic.dev/2.0/migration/#basesettings-has-moved-to-pydantic-settings",
            excerpt="Pydantic V2 moved BaseSettings to the separate pydantic-settings package. Native V2 code imports BaseSettings from pydantic_settings after installing pydantic-settings. Pydantic V1 code, including its compatibility namespace, has different import requirements.",
        ))
    if ("pydantic" in library_text.lower() or "BaseModel" in library_text) and re.search(r"\.dict\s*\(", text):
        evidence.append(Evidence(
            url="https://docs.pydantic.dev/2.0/migration/#changes-to-pydanticbasemodel",
            excerpt="Pydantic V2 renames the BaseModel dict() method to model_dump(). The old method remains available with a deprecation warning. Deprecation alone does not prove the old method fails to run. Pydantic V1 supports dict().",
        ))
    if ("pandas" in library_text.lower() or "DataFrame" in library_text) and re.search(r"\.append\s*\(", text):
        evidence.append(Evidence(
            url=PANDAS_APPEND_URL,
            excerpt="Pandas 2.0 removed the deprecated Series.append() and DataFrame.append() methods and directs users to concat(). This change applies to pandas objects, while ordinary Python list.append() remains supported. The shape of a Series or DataFrame must be considered when constructing the concat input.",
        ))
    return evidence


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str):
        self.parts.append(data)


def search_one(query: SearchQuery, secret: str, *, allowed_hosts: set[str] | None = None,
               open_search: bool = False) -> list[Evidence]:
    hosts = [] if open_search else sorted(set(query.hosts) & (trusted_hosts() if allowed_hosts is None else allowed_hosts))
    if not query.query.strip() or (not open_search and not hosts):
        return []
    filters = {"Query": query.query.strip(), "Count": 5, "SearchDB": "all"}
    if not open_search:
        filters["Filter"] = "(" + " OR ".join(f'host=="{host}"' for host in hosts) + ")"
    request = Request(
        "https://developer.zhihu.com/api/v1/content/global_search?" + urlencode(filters),
        headers={
            "Authorization": f"Bearer {secret}",
            "X-Request-Timestamp": str(int(time.time())),
            "Content-Type": "application/json",
        },
    )
    with urlopen(request, timeout=8) as response:
        payload = json.loads(response.read(2_000_000))
    if payload.get("Code") != 0:
        raise ValueError("搜索服务未返回有效结果")
    data = payload.get("Data", {})
    if not isinstance(data, dict) or not isinstance(data.get("Items"), list):
        raise ValueError("搜索服务返回结构无效")
    evidence = []
    for item in data["Items"][:5]:
        if not isinstance(item, dict):
            continue
        url = item.get("Url")
        excerpt = item.get("ContentText")
        if not isinstance(url, str) or not isinstance(excerpt, str):
            continue
        try:
            parts = urlsplit(url)
            if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                    or parts.password is not None or parts.port not in (None, 443)
                    or (not open_search and parts.hostname not in hosts)):
                continue
            parser = TextExtractor()
            parser.feed(excerpt)
            text = "".join(parser.parts).strip()[:3000]
            if text:
                evidence.append(Evidence(url=url, excerpt=text))
        except ValueError:
            continue
    return evidence


def search_evidence(plan: SearchPlan, secret: str, *, allowed_hosts: set[str] | None = None) -> tuple[list[Evidence], bool]:
    hosts = trusted_hosts() if allowed_hosts is None else allowed_hosts
    queries = [query for query in plan.queries if set(query.hosts) & hosts]
    if not queries:
        return [], False
    evidence = []
    failed = False
    with ThreadPoolExecutor(max_workers=2) as executor:
        options = {} if allowed_hosts is None else {"allowed_hosts": allowed_hosts}
        tasks = [executor.submit(search_one, query, secret, **options) for query in queries]
        for task in tasks:
            try:
                evidence.extend(task.result())
            except (OSError, ValueError, TypeError):
                failed = True
    return evidence, failed
