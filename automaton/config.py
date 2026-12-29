"""Configuration, source definitions, and strict zero-budget safety rules."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

VERSION = "1.0.0"

# Financial and safety constraints enforced across the system.
STARTING_BUDGET_KSH = 0.0
MAX_UPFRONT_COST_KSH = 0.0
REQUIRES_HUMAN_APPROVAL_FOR_EXTERNAL_ACTIONS = True

# Network guardrails (free public JSON feeds only; no paid API keys).
DEFAULT_TIMEOUT_SECONDS = 25
DEFAULT_MAX_RESPONSE_BYTES = 6_000_000
DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_BACKOFF_SECONDS = 2.0
SOURCE_POLITENESS_DELAY_SECONDS = 1.0
USER_AGENT = f"AUTOMATON-opportunity-hunter/{VERSION} (personal zero-budget research)"

# Default runtime paths (created lazily, never on module import).
DEFAULT_DB_PATH = Path("data/automaton.db")
DEFAULT_OUTPUT_DIR = Path("output")

# Strategy learning thresholds.
DISCONTINUE_CONSECUTIVE_FAILURES = 3
PAUSE_MIN_ATTEMPTS = 3
SCALE_MIN_SUCCESSES = 2
MAX_STRATEGY_SCORE_ADJUSTMENT = 10
MIN_STRATEGY_SCORE_ADJUSTMENT = -20

# Number of opportunities highlighted in daily Markdown/mobile reports.
REPORT_TOP_LIMIT = 20
JSON_OPPORTUNITY_LIMIT = 150


@dataclass(frozen=True)
class SourceConfig:
    """Configuration for a single free, public opportunity source."""

    key: str
    name: str
    url: str
    kind: str
    enabled: bool = True
    notes: str = ""


DEFAULT_SOURCES: tuple[SourceConfig, ...] = (
    SourceConfig(
        key="remoteok",
        name="Remote OK",
        url="https://remoteok.com/api",
        kind="remoteok",
        enabled=True,
        notes="Verified live in v0.5 and v0.6 GitHub Actions runs.",
    ),
    SourceConfig(
        key="arbeitnow",
        name="Arbeitnow",
        url="https://www.arbeitnow.com/api/job-board-api",
        kind="arbeitnow",
        enabled=True,
        notes="Verified live in v0.5 and v0.6 GitHub Actions runs. Heavy EU bias; Kenya eligibility filter applies strictly.",
    ),
)
