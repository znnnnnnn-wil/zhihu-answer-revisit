"""Read bounded excerpts from explicitly trusted HTTPS sources."""

from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import re
import socket
import ssl
from time import monotonic
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from .evidence import Evidence, trusted_hosts
from .grounding import EvidenceRecord, make_record


MAX_BYTES = 1_000_000
MAX_EXCERPT = 3000
TIMEOUT = 8
REDIRECTS = {301, 302, 303, 307, 308}


class _Connection(HTTPSConnection):
    """Pin a validated address while retaining certificate/SNI validation for the host."""

    def __init__(self, host: str, address: str, timeout: float):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        raw = socket.create_connection((self.address, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def _address(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme != "https" or host not in trusted_hosts() or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443)):
        raise ValueError("untrusted reference")
    addresses = {row[4][0] for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    if not addresses or any(not ip_address(address).is_global for address in addresses):
        raise ValueError("non-public reference address")
    return host, sorted(addresses)[0]


class _Text(HTMLParser):
    blocks_at = {"p", "div", "li", "pre", "br", "tr", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6"}
    ignored = {"script", "style", "noscript", "svg", "nav", "footer", "template"}

    def __init__(self, fragment: str):
        super().__init__(convert_charrefs=True)
        self.fragment, self.target = fragment, None
        self.blocks, self.current, self.title, self.headings = [], [], [], []
        self.hidden, self.in_title = [], False

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.current)).strip()
        if text:
            self.blocks.append(text)
        self.current = []

    def handle_starttag(self, tag, attrs):
        if self.hidden or tag in self.ignored:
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
        if tag in self.blocks_at:
            self.flush()

    def handle_data(self, data):
        if not self.hidden:
            (self.title if self.in_title else self.current).append(data)


def _excerpt(text: str, html: bool, fragment: str, hint: str) -> str:
    title, target, headings = "", None, []
    if html:
        parser = _Text(fragment)
        parser.feed(text)
        parser.close()
        parser.flush()
        blocks, target = parser.blocks, parser.target
        headings = parser.headings
        title = re.sub(r"\s+", " ", "".join(parser.title)).strip()[:200]
    else:
        blocks = [line.strip() for line in text.splitlines() if line.strip()]
    if not blocks:
        return ""
    terms = set(re.findall(r"[\w.-]{3,}", hint[:1000].casefold()))
    scores = [sum(len(term) for term in terms if term in block.casefold()) for block in blocks]
    begin, end = target or 0, len(blocks)
    level = next((level for index, level in headings if index == target), None)
    if level is not None:
        end = next((index for index, other in headings if index > begin and other <= level), end)
    candidates = range(begin, end)
    best = max(candidates, key=lambda index: scores[index], default=begin)
    target = best if scores[min(best, len(blocks) - 1)] else begin
    target = min(target, len(blocks) - 1)
    start = max(0, target - 1)
    selected = blocks[target]
    matches = [(len(term), selected.casefold().index(term)) for term in terms if term in selected.casefold()]
    offset = max(0, max(matches)[1] - 500) if matches and len(selected) > 2400 else 0
    selected = selected[offset:offset + 2400]
    if start < target and len(blocks[start]) + len(selected) < MAX_EXCERPT - 200:
        selected = blocks[start] + "\n" + selected
    context = [blocks[index][:200] for index, _ in headings if index <= target][-2:]
    selected = "\n".join(([title] if title else []) + context + [selected] + blocks[target + 1:])
    return selected[:MAX_EXCERPT]


def fetch_reference(item: Evidence, hint: str = "") -> EvidenceRecord | None:
    """Return downloaded text or None. TIMEOUT is a soft network budget:

    System DNS resolution cannot be interrupted; socket operations also have timeouts.
    """
    url, deadline = str(item.url), monotonic() + TIMEOUT
    connection = None
    try:
        for _ in range(4):
            host, address = _address(url)
            remaining = deadline - monotonic()
            if remaining <= 0:
                return None
            connection = _Connection(host, address, remaining)
            parts = urlsplit(url)
            path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
            connection.request("GET", path, headers={
                "User-Agent": "ZhihuAnswerRevisit/0.1", "Accept-Encoding": "identity",
                "Accept": "text/html,application/xhtml+xml,text/plain",
            })
            response = connection.getresponse()
            if response.status in REDIRECTS:
                location = response.getheader("Location")
                connection.close()
                connection = None
                if not location:
                    return None
                url = urljoin(url, location)
                continue
            mime = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if (response.status != 200 or mime not in {"text/html", "application/xhtml+xml", "text/plain"}
                    or response.getheader("Content-Encoding", "identity").lower() != "identity"):
                return None
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES or monotonic() > deadline:
                return None
            charset = response.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="replace")
            excerpt = _excerpt(text, mime != "text/plain", unquote(parts.fragment), hint)
            return make_record(Evidence(url=url, excerpt=excerpt), "fetched") if excerpt else None
        return None
    except (OSError, ValueError, LookupError, HTTPException):
        return None
    finally:
        if connection is not None:
            connection.close()
