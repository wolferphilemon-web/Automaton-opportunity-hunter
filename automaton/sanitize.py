"""HTML cleaning, URL validation/canonicalization, and Markdown escaping."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Known marketing/tracking query parameters stripped for deduplication.
_TRACKING_PARAM_PREFIXES = ("utm_", "mtm_", "pk_")
_TRACKING_PARAMS = frozenset({
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "referrer",
    "trk",
    "campaign",
    "yclid",
    "igshid",
})

_BLOCK_TAGS = frozenset({
    "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
    "tr", "td", "th", "section", "article", "header", "footer", "blockquote",
})
_IGNORED_TAGS = frozenset({"script", "style", "noscript", "svg", "template"})
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")
_WHITESPACE_RE = re.compile(r"\s+")


class _TextExtractor(HTMLParser):
    """Minimal stdlib HTML-to-text parser that drops scripts, styles, and comments."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._ignore_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l in _IGNORED_TAGS:
            self._ignore_stack.append(tag_l)
            return
        if not self._ignore_stack and tag_l in _BLOCK_TAGS:
            self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if self._ignore_stack and tag_l in self._ignore_stack:
            # Pop down to the matching ignored tag to survive mismatched markup.
            while self._ignore_stack:
                popped = self._ignore_stack.pop()
                if popped == tag_l:
                    break
            return
        if not self._ignore_stack and tag_l in _BLOCK_TAGS:
            self._parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if not self._ignore_stack and tag.lower() in _BLOCK_TAGS:
            self._parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._ignore_stack:
            self._parts.append(data)

    def handle_comment(self, data: str) -> None:
        # Comments are intentionally discarded.
        return

    def get_text(self) -> str:
        return "".join(self._parts)


def clean_html(value: object, max_length: int = 2500) -> str:
    """Strip HTML tags/scripts/styles/comments, decode entities, and collapse whitespace."""
    if value is None:
        return ""
    raw = str(value)
    # Decode entities first so encoded markup like &lt;script&gt; is stripped too.
    decoded = html.unescape(raw)
    parser = _TextExtractor()
    try:
        parser.feed(decoded)
        parser.close()
        text = parser.get_text()
    except Exception:
        # Fallback for severely malformed input: strip tags conservatively.
        text = re.sub(r"<[^>]+>", " ", decoded)
    text = _CONTROL_CHARS_RE.sub(" ", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if max_length > 0 and len(text) > max_length:
        return text[:max_length].rstrip()
    return text


def clean_inline_text(value: object, max_length: int = 240) -> str:
    """Normalize a single-line field such as title, company, or location."""
    return clean_html(value, max_length=max_length)


def canonicalize_url(raw_url: object) -> str | None:
    """Validate and canonicalize an HTTP(S) URL; return None if unsafe or invalid."""
    if not raw_url:
        return None
    candidate = str(raw_url).strip()
    if not candidate or any(ch.isspace() for ch in candidate):
        return None
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if not parts.hostname:
        return None

    # Reject embedded userinfo credentials in URLs.
    if parts.username is not None or parts.password is not None:
        return None

    host = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError:
        return None
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host

    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
        and not k.lower().startswith(_TRACKING_PARAM_PREFIXES)
    ]
    filtered_query.sort()
    query = urlencode(filtered_query, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))


def extract_domain(url: str) -> str:
    """Return the lowercased hostname for an HTTP(S) URL, or empty string."""
    canonical = canonicalize_url(url)
    if not canonical:
        return ""
    return (urlsplit(canonical).hostname or "").lower()


def md_escape(value: object, max_length: int = 300) -> str:
    """Escape text for safe single-line Markdown rendering."""
    text = _CONTROL_CHARS_RE.sub(" ", str(value or ""))
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if max_length > 0 and len(text) > max_length:
        text = text[:max_length].rstrip() + "..."
    for ch in ("\\", "[", "]", "<", ">", "`", "|", "*"):
        text = text.replace(ch, "\\" + ch)
    if text.startswith("#"):
        text = "\\" + text
    return text


def md_link(label: str, raw_url: str) -> str:
    """Format a validated Markdown link; falls back to escaped label if URL is unsafe."""
    safe_label = md_escape(label)
    canonical = canonicalize_url(raw_url)
    if not canonical:
        return f"{safe_label} (invalid URL removed)"
    # Prevent parentheses inside URLs from breaking Markdown link syntax.
    encoded_url = canonical.replace("(", "%28").replace(")", "%29")
    return f"[{safe_label}]({encoded_url})"
