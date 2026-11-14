"""知乎文章/回答 URL 的统一识别与请求校验。"""

import re
from urllib.parse import urlsplit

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
