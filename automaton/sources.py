"""Pluggable adapters for free, public JSON opportunity sources."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable

from .config import (
    DEFAULT_MAX_RESPONSE_BYTES,
    DEFAULT_MAX_RETRIES,
    DEFAULT_RETRY_BACKOFF_SECONDS,
    DEFAULT_TIMEOUT_SECONDS,
    SOURCE_POLITENESS_DELAY_SECONDS,
    USER_AGENT,
    SourceConfig,
)
from .models import RawOpportunity, SourceStatus
from .sanitize import canonicalize_url, clean_html, clean_inline_text

Fetcher = Callable[[str], Any]


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow redirects only to HTTPS (or HTTP) URLs to prevent scheme downgrades."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        canonical = canonicalize_url(newurl)
        if not canonical or not canonical.startswith("https://"):
            raise urllib.error.URLError("Blocked unsafe or non-HTTPS redirect target")
        return super().redirect_request(req, fp, code, msg, headers, canonical)


def fetch_json(
    url: str,
    *,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    user_agent: str = USER_AGENT,
) -> Any:
    """Fetch JSON over HTTPS with strict size limits, timeout, and bounded retries."""
    canonical = canonicalize_url(url)
    if not canonical or not canonical.startswith("https://"):
        raise ValueError(f"Only HTTPS source URLs are permitted: {url!r}")

    opener = urllib.request.build_opener(_SafeRedirectHandler())
    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        req = urllib.request.Request(
            canonical,
            headers={
                "User-Agent": user_agent,
                "Accept": "application/json",
            },
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw_bytes = resp.read(max_bytes + 1)
                if len(raw_bytes) > max_bytes:
                    raise ValueError(f"Response exceeded {max_bytes} byte limit")
                return json.loads(raw_bytes.decode("utf-8", "replace"))
        except urllib.error.HTTPError as err:
            last_error = err
            retryable = err.code in (429, 500, 502, 503, 504)
            if not retryable or attempt >= max_retries:
                raise
            delay = _retry_delay(err.headers.get("Retry-After") if err.headers else None, backoff_seconds, attempt)
            time.sleep(delay)
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            last_error = err
            if attempt >= max_retries:
                raise
            time.sleep(backoff_seconds * (2 ** attempt))
        except ValueError:
            raise

    if last_error is not None:
        raise last_error
    raise RuntimeError("Unexpected fetch state")


def _retry_delay(retry_after: str | None, base_backoff: float, attempt: int) -> float:
    if retry_after:
        try:
            return max(0.5, min(30.0, float(retry_after.strip())))
        except ValueError:
            pass
    return min(30.0, base_backoff * (2 ** attempt))


def _parse_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if num > 0 else None
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        num = float(text)
        return num if num > 0 else None
    except ValueError:
        return None


def _format_salary_range(
    salary_min: float | None,
    salary_max: float | None,
    currency: str = "USD",
) -> str:
    prefix = f"{currency} " if currency else ""
    if salary_min and salary_max and salary_max >= salary_min:
        if salary_min == salary_max:
            return f"{prefix}{salary_min:,.0f}"
        return f"{prefix}{salary_min:,.0f} - {salary_max:,.0f}"
    if salary_min:
        return f"{prefix}{salary_min:,.0f}+"
    if salary_max:
        return f"Up to {prefix}{salary_max:,.0f}"
    return ""


def _parse_timestamp(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc).isoformat(timespec="seconds")
        except (ValueError, OSError, OverflowError):
            return ""
    return clean_inline_text(value, max_length=64)


def _normalize_tags(raw_tags: Any) -> list[str]:
    if not isinstance(raw_tags, list):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for tag in raw_tags:
        val = clean_inline_text(tag, max_length=48).lower()
        if val and val not in seen:
            seen.add(val)
            cleaned.append(val)
    return cleaned[:20]


def normalize_remoteok(source: SourceConfig, raw: Any) -> list[RawOpportunity]:
    """Normalize Remote OK API response, including salary_min/salary_max fields."""
    if not isinstance(raw, list):
        return []
    rows: list[RawOpportunity] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = clean_inline_text(item.get("position"), max_length=220)
        raw_url = item.get("url") or item.get("apply_url")
        canonical = canonicalize_url(raw_url)
        if not title or not canonical:
            continue

        salary_min = _parse_float(item.get("salary_min"))
        salary_max = _parse_float(item.get("salary_max"))
        salary_text = clean_inline_text(item.get("salary"), max_length=120)
        currency = "USD" if (salary_min or salary_max) else ""
        if not salary_text and (salary_min or salary_max):
            salary_text = _format_salary_range(salary_min, salary_max, currency=currency)

        external_id = clean_inline_text(item.get("id") or canonical, max_length=180)
        rows.append(
            RawOpportunity(
                source_key=source.key,
                source_name=source.name,
                external_id=f"{source.key}:{external_id}",
                canonical_url=canonical,
                url=canonical,
                title=title,
                company=clean_inline_text(item.get("company"), max_length=160) or "Not listed",
                location=clean_inline_text(item.get("location"), max_length=160),
                salary_text=salary_text,
                salary_min=salary_min,
                salary_max=salary_max,
                salary_currency=currency,
                published=_parse_timestamp(item.get("date") or item.get("epoch")),
                description=clean_html(item.get("description"), max_length=3000),
                tags=_normalize_tags(item.get("tags")),
                remote_flag=True,
            )
        )
    return rows


def normalize_arbeitnow(source: SourceConfig, raw: Any) -> list[RawOpportunity]:
    """Normalize Arbeitnow public job board API response."""
    records = raw.get("data", []) if isinstance(raw, dict) else []
    if not isinstance(records, list):
        return []
    rows: list[RawOpportunity] = []
    for item in records:
        if not isinstance(item, dict):
            continue
        title = clean_inline_text(item.get("title"), max_length=220)
        canonical = canonicalize_url(item.get("url"))
        if not title or not canonical:
            continue

        remote_val = item.get("remote")
        remote_flag = bool(remote_val) if isinstance(remote_val, bool) else None
        external_id = clean_inline_text(item.get("slug") or canonical, max_length=180)

        rows.append(
            RawOpportunity(
                source_key=source.key,
                source_name=source.name,
                external_id=f"{source.key}:{external_id}",
                canonical_url=canonical,
                url=canonical,
                title=title,
                company=clean_inline_text(item.get("company_name"), max_length=160) or "Not listed",
                location=clean_inline_text(item.get("location"), max_length=160),
                salary_text=clean_inline_text(item.get("salary"), max_length=120),
                salary_min=None,
                salary_max=None,
                salary_currency="",
                published=_parse_timestamp(item.get("created_at")),
                description=clean_html(item.get("description"), max_length=3000),
                tags=_normalize_tags(item.get("tags")),
                remote_flag=remote_flag,
            )
        )
    return rows


NORMALIZERS: dict[str, Callable[[SourceConfig, Any], list[RawOpportunity]]] = {
    "remoteok": normalize_remoteok,
    "arbeitnow": normalize_arbeitnow,
}


def normalize_source_payload(source: SourceConfig, raw: Any) -> list[RawOpportunity]:
    """Dispatch normalization for a configured source kind."""
    normalizer = NORMALIZERS.get(source.kind)
    if normalizer is None:
        raise ValueError(f"Unsupported source kind: {source.kind!r}")
    return normalizer(source, raw)


def _completeness_rank(item: RawOpportunity) -> tuple[int, int, str]:
    has_salary = 1 if (item.salary_text or item.salary_min or item.salary_max) else 0
    return (has_salary, len(item.description), item.published)


def deduplicate_opportunities(items: list[RawOpportunity]) -> list[RawOpportunity]:
    """Deduplicate by canonical URL, keeping the most complete/recent copy."""
    best: dict[str, RawOpportunity] = {}
    for item in items:
        key = item.canonical_url
        if not key:
            continue
        existing = best.get(key)
        if existing is None or _completeness_rank(item) > _completeness_rank(existing):
            best[key] = item
    return list(best.values())


def fetch_all_sources(
    sources: tuple[SourceConfig, ...],
    *,
    fetcher: Fetcher = fetch_json,
    delay_seconds: float = SOURCE_POLITENESS_DELAY_SECONDS,
) -> tuple[list[RawOpportunity], list[SourceStatus]]:
    """Fetch and normalize all enabled sources independently, recording any failures."""
    collected: list[RawOpportunity] = []
    statuses: list[SourceStatus] = []
    enabled = [s for s in sources if s.enabled]

    for idx, source in enumerate(enabled):
        try:
            payload = fetcher(source.url)
            rows = normalize_source_payload(source, payload)
            collected.extend(rows)
            statuses.append(
                SourceStatus(
                    source_key=source.key,
                    source_name=source.name,
                    ok=True,
                    fetched_count=len(rows),
                )
            )
        except urllib.error.HTTPError as err:
            statuses.append(
                SourceStatus(
                    source_key=source.key,
                    source_name=source.name,
                    ok=False,
                    error_type="HTTPError",
                    error_message=str(err.reason or err),
                    http_status=err.code,
                )
            )
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as err:
            statuses.append(
                SourceStatus(
                    source_key=source.key,
                    source_name=source.name,
                    ok=False,
                    error_type=type(err).__name__,
                    error_message=str(err)[:200],
                )
            )
        if delay_seconds > 0 and idx < len(enabled) - 1:
            time.sleep(delay_seconds)

    return deduplicate_opportunities(collected), statuses
