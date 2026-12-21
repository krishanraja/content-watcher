"""A plain web page's own words, read on this machine: the last step for a pasted link no platform's fetcher knows.

An article has no media to fetch, so a pasted page used to fail in every step and never become a reading. This is one
GET of the page itself. The link goes to the page's own site and nowhere else: no reader service sees it."""

from __future__ import annotations

import hashlib
import http.client
import re
import socket
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from ..post import Post
from ..urls import BROWSER_UA
from .base import FetchFailed, text_post

MAX_PAGE_BYTES = 5_000_000
MAX_BODY_CHARS = 100_000
MIN_WORDS = 60  # under this there is only a menu, a notice or a sign-in box, never an article

_SKIP = {"script", "style", "noscript", "template", "svg", "nav", "footer", "aside", "button", "iframe", "select"}
_BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "figcaption", "td", "th", "dd", "dt"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_SIGN_IN = re.compile(r"(^|[/.])(accounts\.google\.com|servicelogin|login|signin|sign-in|authwall|sso)([/.?]|$)", re.I)


class _Words(HTMLParser):
    """The page's title, author, date and text blocks, noting which blocks sit inside <article> or <main>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title = ""
        self.blocks: list[tuple[str, bool]] = []
        self._open: list[str] = []
        self._buffer: list[str] = []

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self._buffer)).strip()
        self._buffer = []
        if text:
            self.blocks.append((text, "article" in self._open or "main" in self._open))

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            pairs = {key: value or "" for key, value in attrs}
            name = (pairs.get("property") or pairs.get("name") or "").lower()
            if name and pairs.get("content"):
                self.meta.setdefault(name, pairs["content"].strip())
        if tag == "br":
            self._buffer.append(" ")
        if tag in _VOID:
            return
        if tag in _BLOCK:
            self._flush()
        self._open.append(tag)

    def handle_endtag(self, tag):
        if tag not in self._open:
            return
        if tag in _BLOCK or tag in ("article", "main"):
            self._flush()
        while self._open:  # an unclosed <p> or <li> closes with its parent
            if self._open.pop() == tag:
                break

    def handle_data(self, data):
        if "title" in self._open and "svg" not in self._open and "body" not in self._open:
            self.title += data
        elif not _SKIP.intersection(self._open) and _BLOCK.intersection(self._open):
            self._buffer.append(data)


def parse_page(page: str, final_url: str = "") -> dict:
    parts = urlsplit(final_url)
    if _SIGN_IN.search(f"{parts.hostname or ''}{parts.path}"):
        raise FetchFailed("login_wall", "web_signin_page")
    words = _Words()
    words.feed(page)
    words.close()
    words._flush()
    inside = [text for text, in_body in words.blocks if in_body]
    chosen = inside if sum(len(text.split()) for text in inside) >= MIN_WORDS else [text for text, _ in words.blocks]
    body = "\n\n".join(chosen)[:MAX_BODY_CHARS]
    if len(body.split()) < MIN_WORDS:
        raise FetchFailed("other", "web_no_text")
    meta = words.meta
    return {
        "title": (meta.get("og:title") or re.sub(r"\s+", " ", words.title)).strip(),
        "author": meta.get("author") or meta.get("article:author") or meta.get("og:site_name"),
        "posted_at": meta.get("article:published_time") or meta.get("date"),
        "body": body,
    }


def _get(url: str, timeout: float) -> tuple[str, str]:
    request = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html,application/xhtml+xml",
                                                   "Accept-Language": "en-US,en;q=0.9"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.headers.get_content_type() not in ("text/html", "application/xhtml+xml"):
                raise FetchFailed("other", "web_not_a_page")
            raw = response.read(MAX_PAGE_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
            final_url = response.geturl()
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 401:
            raise FetchFailed("login_wall", "web_http_401") from None
        if exc.code in (403, 429, 451):
            raise FetchFailed("blocked", f"web_http_{exc.code}") from None
        raise FetchFailed("not_found" if exc.code in (404, 410) else "other", f"web_http_{exc.code}") from None
    except (socket.timeout, TimeoutError):
        raise FetchFailed("timeout", "web_timeout") from None
    except (OSError, http.client.HTTPException):
        raise FetchFailed("other", "web_network_error") from None
    try:
        return final_url, raw.decode(charset, errors="replace")
    except LookupError:  # a charset name Python does not know
        return final_url, raw.decode("utf-8", errors="replace")


def fetch(url: str, folder: Path, *, timeout: float = 20) -> Post:
    final_url, page = _get(url, timeout)
    found = parse_page(page, final_url)
    # The link's own hash, so two articles never share a file name.
    ident = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    title = found["title"] or urlsplit(url).hostname or "Web page"
    post = Post("web", url, ident, found["author"], found["posted_at"], title, method="web_page")
    text_post(post, folder, title=title, body=found["body"],
              note="Words only: read from the public page.")
    return post
