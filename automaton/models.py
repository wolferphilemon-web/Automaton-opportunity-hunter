"""Data models for opportunities, evaluations, experiments, and reports."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


# Location eligibility labels (Kenya-focused).
ELIG_KENYA_EXPLICIT = "ELIGIBLE_KENYA"
ELIG_GLOBAL_LIKELY = "LIKELY_ELIGIBLE_GLOBAL"
ELIG_UNCLEAR = "UNCLEAR"
ELIG_RESTRICTED_OTHER = "RESTRICTED_OTHER_REGION"
ELIG_EXCLUDED_KENYA = "EXCLUDED_KENYA"

# Payment and upfront-cost verification labels.
PAY_UPFRONT_COST_DETECTED = "UPFRONT_COST_DETECTED"
PAY_UNPAID_OR_COMMISSION = "UNPAID_OR_COMMISSION_ONLY"
PAY_RANGE_LISTED = "LISTED_RANGE"
PAY_AMOUNT_LISTED = "LISTED_AMOUNT"
PAY_UNLISTED = "UNLISTED"

# Overall gated verdicts.
VERDICT_BLOCKED = "BLOCKED_SCAM_OR_COST"
VERDICT_INELIGIBLE = "INELIGIBLE_LOCATION"
VERDICT_HIGH_RISK = "HIGH_RISK_REVIEW"
VERDICT_PROMISING = "PROMISING_VERIFY"
VERDICT_REVIEW = "REVIEW"
VERDICT_LOW = "LOW_PRIORITY"

# Lifecycle statuses for tracked opportunities.
OPPORTUNITY_STATUSES = (
    "new",
    "shortlisted",
    "approved",
    "applied",
    "skipped",
    "archived",
    "blocked",
)

# Lifecycle statuses for experiments.
EXPERIMENT_STATUSES = (
    "planned",
    "active",
    "succeeded",
    "failed",
    "stopped",
)

# Strategy recommendations produced by the learning engine.
STRATEGY_SCALE = "SCALE"
STRATEGY_CONTINUE = "CONTINUE"
STRATEGY_PAUSE_REVIEW = "PAUSE_REVIEW"
STRATEGY_DISCONTINUE = "DISCONTINUE"
STRATEGY_EXPLORE = "EXPLORE"


@dataclass
class RawOpportunity:
    """Normalized listing fetched from a public opportunity source."""

    source_key: str
    source_name: str
    external_id: str
    canonical_url: str
    url: str
    title: str
    company: str
    location: str
    salary_text: str
    salary_min: float | None
    salary_max: float | None
    salary_currency: str
    published: str
    description: str
    tags: list[str] = field(default_factory=list)
    remote_flag: bool | None = None
    category: str = "general"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Evaluation:
    """Multi-dimensional assessment of an opportunity."""

    score: int
    base_score: int
    strategy_adjustment: int
    verdict: str
    category: str
    kenya_eligibility: str
    eligibility_evidence: list[str]
    payment_status: str
    payment_notes: list[str]
    effort_level: str
    expected_earnings_note: str
    positive_signals: list[str]
    barrier_signals: list[str]
    scam_flags: list[str]
    risk_flags: list[str]
    negated_flags_ignored: list[str]
    legitimacy_notes: list[str]
    requires_human_approval: bool = True
    checked_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EvaluatedOpportunity:
    """Combined normalized opportunity, evaluation, and tracking metadata."""

    opportunity: RawOpportunity
    evaluation: Evaluation
    is_new: bool = True
    times_seen: int = 1
    first_seen: str = ""
    last_seen: str = ""
    tracking_status: str = "new"

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.opportunity.to_dict(),
            **self.evaluation.to_dict(),
            "is_new": self.is_new,
            "times_seen": self.times_seen,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "tracking_status": self.tracking_status,
        }


@dataclass
class SourceStatus:
    """Outcome of polling a single source during a scan."""

    source_key: str
    source_name: str
    ok: bool
    fetched_count: int = 0
    error_type: str = ""
    error_message: str = ""
    http_status: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StrategyStats:
    """Historical performance rollup for a (source_key, category) strategy."""

    source_key: str
    category: str
    attempts: int
    successes: int
    failures: int
    active: int
    planned: int
    stopped: int
    consecutive_failures: int
    total_upfront_cost_ksh: float
    total_data_cost_ksh: float
    total_verified_earnings_ksh: float
    total_hours: float
    net_earnings_after_data_ksh: float
    earnings_per_hour_ksh: float | None
    win_rate: float | None
    recommendation: str
    score_adjustment: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
