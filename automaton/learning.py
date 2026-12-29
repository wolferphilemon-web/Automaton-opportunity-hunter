"""Explainable strategy evaluation and learning from recorded experiments.

All metrics derive strictly from recorded, evidence-backed experiment rows.
No earnings or success rates are ever inferred or fabricated.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .config import (
    DISCONTINUE_CONSECUTIVE_FAILURES,
    MAX_STRATEGY_SCORE_ADJUSTMENT,
    MIN_STRATEGY_SCORE_ADJUSTMENT,
    PAUSE_MIN_ATTEMPTS,
    SCALE_MIN_SUCCESSES,
)
from .models import (
    STRATEGY_CONTINUE,
    STRATEGY_DISCONTINUE,
    STRATEGY_EXPLORE,
    STRATEGY_PAUSE_REVIEW,
    STRATEGY_SCALE,
    StrategyStats,
)


def compute_strategy_stats(experiments: list[dict[str, Any]]) -> list[StrategyStats]:
    """Aggregate experiment rows by (source_key, category) and issue recommendations."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in experiments:
        key = (
            str(row.get("source_key") or "manual").strip().lower(),
            str(row.get("category") or "general").strip().lower(),
        )
        grouped[key].append(row)

    stats: list[StrategyStats] = []
    for (source_key, category), rows in sorted(grouped.items()):
        # Sort chronologically by ended_at/started_at/id for streak calculation.
        ordered = sorted(
            rows,
            key=lambda r: (
                str(r.get("ended_at") or r.get("started_at") or ""),
                int(r.get("id") or 0),
            ),
        )
        successes = 0
        failures = 0
        active = 0
        planned = 0
        stopped = 0
        consecutive_failures = 0
        total_upfront = 0.0
        total_data = 0.0
        total_earnings = 0.0
        total_hours = 0.0

        for r in ordered:
            status = str(r.get("status") or "planned").lower()
            total_upfront += float(r.get("upfront_cost_ksh") or 0.0)
            total_data += float(r.get("internet_data_cost_ksh") or 0.0)
            total_earnings += float(r.get("verified_earnings_ksh") or 0.0)
            total_hours += float(r.get("hours_spent") or 0.0)

            if status == "succeeded":
                successes += 1
                consecutive_failures = 0
            elif status == "failed":
                failures += 1
                consecutive_failures += 1
            elif status == "active":
                active += 1
            elif status == "planned":
                planned += 1
            elif status == "stopped":
                stopped += 1

        attempts = successes + failures
        net_after_data = round(total_earnings - total_data - total_upfront, 2)
        earnings_per_hour = (
            round(net_after_data / total_hours, 2) if total_hours > 0 else None
        )
        win_rate = round(successes / attempts, 3) if attempts > 0 else None

        recommendation, adjustment, reason = _classify_strategy(
            attempts=attempts,
            successes=successes,
            failures=failures,
            consecutive_failures=consecutive_failures,
            total_earnings=total_earnings,
            net_after_data=net_after_data,
        )

        stats.append(
            StrategyStats(
                source_key=source_key,
                category=category,
                attempts=attempts,
                successes=successes,
                failures=failures,
                active=active,
                planned=planned,
                stopped=stopped,
                consecutive_failures=consecutive_failures,
                total_upfront_cost_ksh=round(total_upfront, 2),
                total_data_cost_ksh=round(total_data, 2),
                total_verified_earnings_ksh=round(total_earnings, 2),
                total_hours=round(total_hours, 2),
                net_earnings_after_data_ksh=net_after_data,
                earnings_per_hour_ksh=earnings_per_hour,
                win_rate=win_rate,
                recommendation=recommendation,
                score_adjustment=adjustment,
                reason=reason,
            )
        )

    return stats


def _classify_strategy(
    *,
    attempts: int,
    successes: int,
    failures: int,
    consecutive_failures: int,
    total_earnings: float,
    net_after_data: float,
) -> tuple[str, int, str]:
    if attempts == 0:
        return (
            STRATEGY_EXPLORE,
            0,
            "No completed experiments yet; gather evidence before scaling or dropping.",
        )

    if consecutive_failures >= DISCONTINUE_CONSECUTIVE_FAILURES and total_earnings <= 0:
        return (
            STRATEGY_DISCONTINUE,
            MIN_STRATEGY_SCORE_ADJUSTMENT,
            f"{consecutive_failures} consecutive failures with KSh 0 verified earnings — stop repeating.",
        )

    if successes >= SCALE_MIN_SUCCESSES and net_after_data > 0:
        bonus = min(MAX_STRATEGY_SCORE_ADJUSTMENT, 4 + successes * 2)
        return (
            STRATEGY_SCALE,
            bonus,
            f"{successes} verified successes with KSh {net_after_data:,.2f} net after data costs.",
        )

    if attempts >= PAUSE_MIN_ATTEMPTS and successes == 0:
        return (
            STRATEGY_PAUSE_REVIEW,
            max(MIN_STRATEGY_SCORE_ADJUSTMENT, -12),
            f"{failures} failed attempts and 0 successes — pause and review approach.",
        )

    if successes > 0 and net_after_data <= 0:
        return (
            STRATEGY_PAUSE_REVIEW,
            -4,
            "Had success(es), but verified earnings have not yet covered internet/data costs.",
        )

    if successes > 0:
        return (
            STRATEGY_CONTINUE,
            min(MAX_STRATEGY_SCORE_ADJUSTMENT, 3),
            f"{successes} success / {failures} failure — promising, gather more evidence.",
        )

    return (
        STRATEGY_CONTINUE,
        -2,
        f"{attempts} completed attempt(s) so far; monitor closely before continuing.",
    )


def strategy_adjustment_map(stats: list[StrategyStats]) -> dict[tuple[str, str], int]:
    """Return {(source_key, category): score_adjustment} lookup for scoring."""
    return {(s.source_key, s.category): s.score_adjustment for s in stats}


def discontinued_strategies(stats: list[StrategyStats]) -> set[tuple[str, str]]:
    """Return strategy keys currently flagged to stop repeating."""
    return {
        (s.source_key, s.category)
        for s in stats
        if s.recommendation == STRATEGY_DISCONTINUE
    }
