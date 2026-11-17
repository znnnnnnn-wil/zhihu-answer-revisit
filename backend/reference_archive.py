"""Derive API reference candidates from observed documentation archive URLs."""

import re
from collections.abc import Iterable
from urllib.parse import SplitResult, unquote, urlsplit, urlunsplit


_REFERENCE_PATH = re.compile(
    r"(?P<root>(?:/[A-Za-z0-9._-]+)*)"
    r"/(?:stable|version/[0-9]+(?:\.[0-9]+)+)"
    r"(?P<reference>/reference/api/(?:[A-Za-z_][A-Za-z0-9_]*\.)+"
    r"[A-Za-z_][A-Za-z0-9_]*\.html)"
)
_ARCHIVE_PATH = re.compile(
    r"(?P<root>(?:/[A-Za-z0-9._-]+)*)"
    r"/version/(?P<version>[0-9]+(?:\.[0-9]+)+)(?:/.*)?"
)


def _https_url(url: str) -> SplitResult | None:
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and not parsed.netloc.endswith(":")
            and not any(
                part in (".", "..") for part in unquote(parsed.path).split("/")
            )
        ):
            return parsed
    except ValueError:
        pass
    return None


def archive_reference_urls(reference_url: str, search_urls: Iterable[str]) -> list[str]:
    """Prefer concrete release archives, then preserve search order."""
    reference = _https_url(reference_url)
    if reference is None:
        return []
    reference_match = _REFERENCE_PATH.fullmatch(reference.path)
    if reference_match is None:
        return []

    candidates: dict[str, int] = {}
    root = reference_match["root"]
    api_path = reference_match["reference"]
    for search_url in search_urls:
        found = _https_url(search_url)
        if found is None or found.hostname != reference.hostname:
            continue
        archive_match = _ARCHIVE_PATH.fullmatch(found.path)
        if archive_match is None or archive_match["root"] != root:
            continue
        candidate_path = f"{root}/version/{archive_match['version']}{api_path}"
        candidate = urlunsplit((reference.scheme, reference.netloc, candidate_path, "", ""))
        if candidate_path != reference.path:
            candidates[candidate] = archive_match["version"].count(".")
    return sorted(candidates, key=candidates.__getitem__, reverse=True)[:2]
