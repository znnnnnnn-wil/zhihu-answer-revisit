"""Read bounded excerpts from explicitly trusted HTTPS sources."""

from gzip import GzipFile
from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from io import BytesIO
from ipaddress import ip_address
import re
import socket
import ssl
from time import monotonic
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit
from zlib import error as ZlibError

from .evidence import Evidence, trusted_hosts
from .grounding import EvidenceRecord, make_record


MAX_BYTES = 1_000_000
MAX_EXCERPT = 3000
MAX_PASSAGES = 3
PASSAGE_SIZE = 600
NEIGHBOR_SIZE = 90
HEADING_SIZE = 70
TIMEOUT = 8
REDIRECTS = {301, 302, 303, 307, 308}


class _Connection(HTTPSConnection):
    """Pin a validated address while retaining certificate/SNI validation for the host."""

    def __init__(self, host: str, address: str, timeout: float):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self.address = address
        self.deadline = monotonic() + timeout

    def connect(self):
        raw = socket.create_connection((self.address, 443), _remaining_timeout(self.deadline))
        try:
            raw.settimeout(_remaining_timeout(self.deadline))
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def _address(url: str, allowed_hosts: set[str] | None = None, *, public: bool = False) -> tuple[str, str]:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme != "https" or not host or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443)):
        raise ValueError("untrusted reference")
    if not public and host not in (trusted_hosts() if allowed_hosts is None else allowed_hosts):
        raise ValueError("untrusted reference")
    addresses = {row[4][0] for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    parsed = [ip_address(address) for address in addresses]
    if not parsed or any(not address.is_global or address.is_multicast or address.is_reserved for address in parsed):
        raise ValueError("non-public reference address")
    return host, sorted(addresses)[0]


class _Text(HTMLParser):
    blocks_at = {"p", "div", "li", "pre", "br", "tr", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6"}
    ignored = {"script", "style", "noscript", "svg", "nav", "footer", "template"}

    def __init__(self, fragment: str, *, include_footers: bool = False):
        super().__init__(convert_charrefs=True)
        self.ignored_tags = self.ignored - {"footer"} if include_footers else self.ignored
        self.fragment, self.target = fragment, None
        self.blocks, self.current, self.title, self.headings = [], [], [], []
        self.hidden, self.in_title = [], False

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.current)).strip()
        if text:
            self.blocks.append(text)
        self.current = []

    def handle_starttag(self, tag, attrs):
        if self.hidden or tag in self.ignored_tags:
            if tag not in {"br", "img", "meta", "link", "input", "hr", "source", "wbr"}:
                self.hidden.append(tag)
            return
        if tag == "title":
            self.in_title = True
        if tag in self.blocks_at:
            self.flush()
        if re.fullmatch(r"h[1-6]", tag):
            self.headings.append((len(self.blocks), int(tag[1])))
        if self.fragment and dict(attrs).get("id") == self.fragment:
            self.flush()
            self.target = len(self.blocks)

    def handle_endtag(self, tag):
        if self.hidden:
            if tag in self.hidden:
                self.hidden = self.hidden[:self.hidden.index(tag)]
            return
        if tag == "title":
            self.in_title = False
        if tag in {"td", "th"}:
            self.current.append(" ")
        if tag in self.blocks_at:
            self.flush()

    def handle_data(self, data):
        if not self.hidden:
            (self.title if self.in_title else self.current).append(data)


class _Links(HTMLParser):
    ignored = {"script", "style", "noscript", "svg", "template"}
    void = {"br", "img", "meta", "link", "input", "hr", "source", "wbr"}

    def __init__(self, url: str, hosts: set[str]):
        super().__init__(convert_charrefs=True)
        self.url, self.hosts = url, hosts
        self.links: list[Evidence] = []
        self.seen: set[str] = set()
        self.hidden: list[str] = []
        self.anchor: tuple[str, str] | None = None
        self.text = ""

    def _finish_anchor(self):
        if self.anchor is None:
            return
        url, title = self.anchor
        self.anchor = None
        label = re.sub(r"\s+", " ", self.text).strip() or title or url
        if url not in self.seen and len(self.links) < 40:
            self.links.append(Evidence(url=url, excerpt=label[:200]))
            self.seen.add(url)
        self.text = ""

    def handle_starttag(self, tag, attrs):
        if self.hidden or tag in self.ignored:
            if tag not in self.void:
                self.hidden.append(tag)
            return
        if tag != "a":
            return
        self._finish_anchor()
        attributes = dict(attrs)
        href = attributes.get("href") or ""
        if not href or len(href) > 3000 or len(self.links) >= 40:
            return
        try:
            url = urljoin(self.url, href)
            parts = urlsplit(url)
            same_page = parts._replace(fragment="") == urlsplit(self.url)._replace(fragment="")
            if (parts.scheme != "https" or parts.hostname not in self.hosts or same_page
                    or parts.username is not None or parts.password is not None
                    or parts.port not in (None, 443)):
                return
        except ValueError:
            return
        self.anchor = (url, (attributes.get("title") or "").strip()[:200])
        self.text = ""

    def handle_endtag(self, tag):
        if self.hidden:
            if tag in self.hidden:
                self.hidden = self.hidden[:self.hidden.index(tag)]
            return
        if tag == "a":
            self._finish_anchor()

    def handle_data(self, data):
        if not self.hidden and self.anchor is not None:
            self.text = (self.text + data)[:400]

    def close(self):
        super().close()
        self._finish_anchor()


def _terms(text: str) -> set[str]:
    return {term.strip(".-") for term in re.findall(r"[\w.-]{3,}", text[:1000].casefold())
            if len(term.strip(".-")) >= 3}


def _passage_window(block: str, matched: set[str]) -> str:
    if len(block) <= PASSAGE_SIZE or not matched:
        return block[:PASSAGE_SIZE]
    term = max(matched, key=lambda value: (len(value), value))
    offset = max(0, block.casefold().index(term) - PASSAGE_SIZE // 3)
    return block[offset:offset + PASSAGE_SIZE]


def _heading_context(headings: list[tuple[int, int]], index: int) -> list[int]:
    ancestors = []
    for position, level in headings:
        if position >= index:
            break
        while ancestors and ancestors[-1][1] >= level:
            ancestors.pop()
        ancestors.append((position, level))
    return [position for position, _ in ancestors[-2:]]


def _excerpt(text: str, html: bool, fragment: str, source_hint: str, article_hint: str,
             context_blocks: int = 0) -> tuple[str, list[str]]:
    title, target, headings = "", None, []
    if html:
        # Match cards and similar structured records can put context in a footer.
        parser = _Text(fragment, include_footers=bool(context_blocks))
        parser.feed(text)
        parser.close()
        parser.flush()
        blocks, target = parser.blocks, parser.target
        headings = parser.headings
        title = re.sub(r"\s+", " ", "".join(parser.title)).strip()[:200]
    else:
        blocks = [line.strip() for line in text.splitlines() if line.strip()]
    if not blocks:
        return "", []
    if context_blocks:
        visible = "\n".join(blocks)
        if len(visible) <= 12000:
            # 页面主体很短但脚本很大时，保留整份可见文本以免拆散表格记录。
            passages = [visible[offset:offset + 1800] for offset in range(0, len(visible), 1500)]
            excerpt = "\n".join([title, visible]) if title else visible
            return excerpt[:MAX_EXCERPT], passages

    source_terms = _terms(source_hint)
    article_terms = _terms(article_hint)
    identifiers = sorted(set(re.findall(r"\b[a-z_]\w*(?:\.[a-z_]\w*)+\b",
                                       (source_hint + "\n" + article_hint).casefold())))
    if context_blocks:
        identifiers = sorted(set(identifiers) | {
            value.casefold() for value in re.findall(r"\b[A-Z][A-Z0-9_-]{1,}\b",
                                                     source_hint + "\n" + article_hint)})
    identifier_pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, identifiers)) + r")\b") if identifiers else None
    begin, end = target or 0, len(blocks)
    level = next((level for index, level in headings if index == target), None)
    if level is not None:
        end = next((index for index, other in headings if index > begin and other <= level), end)
    heading_indices = {index for index, _ in headings}
    ranked = []
    for index in range(begin, end):
        if index in heading_indices:
            continue
        block = blocks[index].casefold()
        if context_blocks:
            block = "\n".join(blocks[max(begin, index - context_blocks):
                                     min(end, index + context_blocks + 1)]).casefold()
        specific = set(identifier_pattern.findall(block)) if identifier_pattern else set()
        source = {term for term in source_terms if term in block}
        article = {term for term in article_terms if term in block}
        score = tuple(sum(map(len, matches)) for matches in (specific, source, article))
        ranked.append((score, index, specific or source or article))
    ranked.sort(key=lambda row: row[0], reverse=True)
    chosen = [row for row in ranked if any(row[0])][:MAX_PASSAGES] or ranked[:1]

    chunks = [title] if title else []
    passages = []
    non_neighbors = heading_indices | {index for _, index, _ in chosen}
    for _, index, matched in chosen:
        window = [blocks[heading][:HEADING_SIZE] for heading in _heading_context(headings, index)]
        if index > begin and index - 1 not in non_neighbors:
            window.append(blocks[index - 1][-NEIGHBOR_SIZE:])
        local_matches = {term for term in matched if term in blocks[index].casefold()}
        passage = _passage_window(blocks[index], local_matches)
        if context_blocks:
            # 赛果、参数表等会把对象和值拆到相邻块，保持网页中的原始顺序。
            before = [text[-NEIGHBOR_SIZE:] for text in blocks[max(begin, index - context_blocks):index]]
            after = [text[:NEIGHBOR_SIZE] for text in blocks[index + 1:min(end, index + context_blocks + 1)]]
            passage = "\n".join([*before, passage, *after])
        window.append(passage)
        passages.append(passage)
        if index + 1 < end and index + 1 not in non_neighbors:
            window.append(blocks[index + 1][:NEIGHBOR_SIZE])
        chunks.append("\n".join(window))
    return "\n\n".join(chunks), passages


def _remaining_timeout(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Reference download budget expired")
    return remaining


def _read_bounded(response, max_bytes: int, deadline: float, reading_socket) -> bytes | None:
    data = bytearray()
    while len(data) <= max_bytes:
        reading_socket.settimeout(_remaining_timeout(deadline))
        chunk = response.read1(min(65536, max_bytes + 1 - len(data)))
        if not chunk:
            return bytes(data)
        data.extend(chunk)
    return None


def fetch_reference(item: Evidence, hint: str = "", *, allowed_hosts: set[str] | None = None,
                    deadline: float | None = None, max_bytes: int = MAX_BYTES,
                    context_blocks: int = 0, allow_gzip: bool = False,
                    network_timeout: int = TIMEOUT, public: bool = False) -> EvidenceRecord | None:
    """Return downloaded text or None. TIMEOUT is a soft network budget:

    System DNS resolution cannot be interrupted; socket operations also have timeouts.
    """
    url = str(item.url)
    max_bytes = min(max_bytes, 4_000_000)
    network_deadline = monotonic() + network_timeout
    deadline = min(deadline, network_deadline) if deadline is not None else network_deadline
    connection = None
    response = None
    try:
        for _ in range(4):
            host, address = _address(url, allowed_hosts, public=True) if public else _address(url, allowed_hosts)
            remaining = deadline - monotonic()
            if remaining <= 0:
                return None
            connection = _Connection(host, address, remaining)
            parts = urlsplit(url)
            path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
            connection.request("GET", path, headers={
                "User-Agent": "ZhihuAnswerRevisit/0.1", "Accept-Encoding": "gzip" if allow_gzip else "identity",
                "Accept": "text/html,application/xhtml+xml,text/plain",
            })
            reading_socket = connection.sock
            reading_socket.settimeout(_remaining_timeout(deadline))
            response = connection.getresponse()
            if response.status in REDIRECTS:
                location = response.getheader("Location")
                response.close()
                response = None
                connection.close()
                connection = None
                if not location:
                    return None
                destination = urljoin(url, location)
                if "#" not in location:
                    destination = urlsplit(destination)._replace(fragment=parts.fragment).geturl()
                url = destination
                continue
            mime = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            encoding = response.getheader("Content-Encoding", "identity").strip().lower()
            if (response.status != 200 or mime not in {"text/html", "application/xhtml+xml", "text/plain"}
                    or (encoding != "identity" and not (allow_gzip and encoding == "gzip"))):
                return None
            raw = _read_bounded(response, max_bytes, deadline, reading_socket)
            if raw is None:
                return None
            if encoding == "gzip":
                with GzipFile(fileobj=BytesIO(raw)) as stream:
                    raw = stream.read(max_bytes + 1)
            if len(raw) > max_bytes or monotonic() > deadline:
                return None
            charset = response.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="replace")
            excerpt, passages = _excerpt(text, mime != "text/plain", unquote(parts.fragment),
                                         item.excerpt, hint, min(max(context_blocks, 0), 5))
            excerpt = excerpt[:MAX_EXCERPT]
            links = []
            if mime != "text/plain" and not public:
                parser = _Links(url, trusted_hosts() if allowed_hosts is None else allowed_hosts)
                parser.feed(text)
                parser.close()
                links = parser.links
            return make_record(Evidence(url=url, excerpt=excerpt), "fetched",
                               passages=passages, links=links) if excerpt else None
        return None
    except (OSError, ValueError, LookupError, HTTPException, EOFError, ZlibError):
        return None
    finally:
        if response is not None:
            response.close()
        if connection is not None:
            connection.close()
