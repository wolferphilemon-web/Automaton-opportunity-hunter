"""Report generators for Markdown, JSON, and mobile-friendly text summaries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import JSON_OPPORTUNITY_LIMIT, REPORT_TOP_LIMIT, VERSION
from .models import (
    STRATEGY_DISCONTINUE,
    STRATEGY_SCALE,
    VERDICT_BLOCKED,
    VERDICT_HIGH_RISK,
    VERDICT_INELIGIBLE,
    VERDICT_PROMISING,
    VERDICT_REVIEW,
    EvaluatedOpportunity,
    SourceStatus,
    StrategyStats,
)
from .sanitize import md_escape, md_link


def build_json_report(
    *,
    generated_at: str,
    source_statuses: list[SourceStatus],
    evaluated: list[EvaluatedOpportunity],
    new_count: int,
    duplicate_count: int,
    previously_recommended_skipped: int,
    strategy_stats: list[StrategyStats],
    financials: dict[str, Any],
    next_actions: list[str],
) -> dict[str, Any]:
    """Assemble the machine-readable JSON report."""
    counts = _count_verdicts(evaluated)
    return {
        "version": VERSION,
        "generated_at": generated_at,
        "starting_budget_ksh": 0,
        "disclaimer": (
            "Scores are transparent heuristic estimates, NOT proof of legitimacy "
            "or hiring probability. Human approval is required before any external action."
        ),
        "sources": [s.to_dict() for s in source_statuses],
        "summary": {
            "total_unique": len(evaluated),
            "new_this_scan": new_count,
            "previously_seen": duplicate_count,
            "previously_recommended_suppressed": previously_recommended_skipped,
            "by_verdict": counts,
        },
        "financials": financials,
        "strategies": [s.to_dict() for s in strategy_stats],
        "next_actions": next_actions,
        "opportunities": [item.to_dict() for item in evaluated[:JSON_OPPORTUNITY_LIMIT]],
    }


def build_next_actions(
    *,
    new_promising: list[EvaluatedOpportunity],
    source_statuses: list[SourceStatus],
    strategy_stats: list[StrategyStats],
    active_experiments: int,
) -> list[str]:
    """Produce concise, practical, human-approval-gated next actions."""
    actions: list[str] = []
    failed = [s.source_name for s in source_statuses if not s.ok]
    if failed:
        actions.append(
            f"Check source failure(s) for {', '.join(failed)} before concluding no opportunities exist."
        )

    if new_promising:
        top = new_promising[0]
        actions.append(
            f"Review top new match '{top.opportunity.title}' ({top.opportunity.company}, "
            f"score {top.evaluation.score}/100). Verify the employer domain, Kenya eligibility, "
            "and payout method before manually deciding whether to apply."
        )
    else:
        actions.append(
            "No new high-confidence Kenya-eligible listings in this scan. Inspect the REVIEW section "
            "only if you have spare time, or wait for the next scheduled run."
        )

    if active_experiments > 0:
        actions.append(
            f"Update outcomes, hours, and internet/data costs for {active_experiments} active experiment(s)."
        )

    discontinued = [s for s in strategy_stats if s.recommendation == STRATEGY_DISCONTINUE]
    if discontinued:
        names = ", ".join(f"{s.source_key}/{s.category}" for s in discontinued[:3])
        actions.append(f"Stop repeating consistently failing strategy group(s): {names}.")

    scaling = [s for s in strategy_stats if s.recommendation == STRATEGY_SCALE]
    if scaling:
        names = ", ".join(f"{s.source_key}/{s.category}" for s in scaling[:3])
        actions.append(f"Prioritize proven net-positive strategy group(s): {names}.")

    actions.append(
        "Human approval required: never pay fees, share OTPs/PINs/passwords, create accounts, "
        "or submit applications automatically."
    )
    return actions


def render_markdown_report(
    *,
    generated_at: str,
    source_statuses: list[SourceStatus],
    new_promising: list[EvaluatedOpportunity],
    review_items: list[EvaluatedOpportunity],
    all_evaluated: list[EvaluatedOpportunity],
    new_count: int,
    duplicate_count: int,
    suppressed_count: int,
    strategy_stats: list[StrategyStats],
    financials: dict[str, Any],
    next_actions: list[str],
) -> str:
    """Render a clean, escaped Markdown report suitable for GitHub Job Summary and Android."""
    counts = _count_verdicts(all_evaluated)
    lines: list[str] = [
        f"# AUTOMATON v{VERSION} — Daily Opportunity Report",
        "",
        f"**Generated (UTC):** {generated_at}",
        "**Budget Rule:** KSh 0 upfront (internet/data costs tracked separately)",
        "",
        "> Scores are heuristic estimates, **not** proof of legitimacy or hiring probability.",
        "> Human approval is required before applying, creating accounts, or sharing information.",
        "",
        "## Scan Summary",
        "",
        f"- **Unique listings processed:** {len(all_evaluated)}",
        f"- **New this scan:** {new_count}",
        f"- **Previously seen (tracked):** {duplicate_count}",
        f"- **Duplicate recommendations suppressed:** {suppressed_count}",
        f"- **Promising (Kenya/global, verify):** {counts.get(VERDICT_PROMISING, 0)}",
        f"- **Needs review (unclear eligibility/fit):** {counts.get(VERDICT_REVIEW, 0)}",
        f"- **Ineligible location (filtered out):** {counts.get(VERDICT_INELIGIBLE, 0)}",
        f"- **High risk (unpaid/commission/risky):** {counts.get(VERDICT_HIGH_RISK, 0)}",
        f"- **Blocked (scam/upfront-cost flags):** {counts.get(VERDICT_BLOCKED, 0)}",
        "",
        "### Source Health",
        "",
    ]

    for s in source_statuses:
        if s.ok:
            lines.append(f"- ✅ **{md_escape(s.source_name)}**: fetched {s.fetched_count} listing(s)")
        else:
            code = f" HTTP {s.http_status}" if s.http_status else ""
            lines.append(
                f"- ❌ **{md_escape(s.source_name)}**: failed "
                f"({md_escape(s.error_type)}{code}) — {md_escape(s.error_message, 120)}"
            )

    lines.extend(["", "## New Promising Opportunities (Verify Before Acting)", ""])
    if not new_promising:
        lines.append(
            "_No new promising Kenya-eligible listings were found in this scan._"
        )
    else:
        for idx, entry in enumerate(new_promising[:REPORT_TOP_LIMIT], 1):
            lines.extend(_format_opportunity_md(idx, entry))

    if review_items:
        lines.extend(["", "## Additional Listings to Review (Unclear Fit or Eligibility)", ""])
        for idx, entry in enumerate(review_items[:10], 1):
            lines.extend(_format_opportunity_md(idx, entry))

    lines.extend([
        "",
        "## Experiments & Financial Ledger",
        "",
        f"- **Upfront cost spent:** KSh {financials.get('upfront_cost_ksh', 0.0):,.2f}",
        f"- **Internet/data cost logged:** KSh {financials.get('internet_data_cost_ksh', 0.0):,.2f}",
        f"- **Verified earnings (evidence required):** KSh {financials.get('verified_earnings_ksh', 0.0):,.2f}",
        f"- **Net after data costs:** KSh {financials.get('net_after_data_ksh', 0.0):,.2f}",
        f"- **Hours logged:** {financials.get('hours_spent', 0.0):,.2f}",
        "",
        "## Strategy Learning Summary",
        "",
    ])

    if not strategy_stats:
        lines.append("_No experiments recorded yet. Use `python3 -m automaton experiment-add` locally to track outcomes._")
    else:
        lines.append("| Source / Category | Recommendation | W/L | Consec. Fails | Net (KSh) | Score Adj | Reason |")
        lines.append("|---|---|---:|---:|---:|---:|---|")
        for st in strategy_stats:
            lines.append(
                f"| `{md_escape(st.source_key)}/{md_escape(st.category)}` "
                f"| **{st.recommendation}** "
                f"| {st.successes}/{st.failures} "
                f"| {st.consecutive_failures} "
                f"| {st.net_earnings_after_data_ksh:,.2f} "
                f"| {st.score_adjustment:+d} "
                f"| {md_escape(st.reason, 120)} |"
            )

    lines.extend(["", "## Recommended Next Actions", ""])
    for idx, action in enumerate(next_actions, 1):
        lines.append(f"{idx}. {md_escape(action, 260)}")

    lines.extend([
        "",
        "## Safety Rules",
        "",
        "- Never pay an application, registration, training, equipment, or verification fee.",
        "- Never share OTPs, passwords, PINs, IDs, or banking/M-Pesa credentials.",
        "- Never receive and forward money or packages (money-mule/reshipping scam).",
        "- Missing warning flags do **not** guarantee a listing is legitimate.",
        "- AUTOMATON never creates accounts, submits applications, sends messages, or handles money.",
        "",
    ])
    return "\n".join(lines)


def render_mobile_summary(
    *,
    generated_at: str,
    all_evaluated: list[EvaluatedOpportunity],
    new_promising: list[EvaluatedOpportunity],
    new_count: int,
    suppressed_count: int,
    source_statuses: list[SourceStatus],
    next_actions: list[str],
) -> str:
    """Render a compact plain-text summary easy to read on an Android phone."""
    counts = _count_verdicts(all_evaluated)
    failed = [s.source_name for s in source_statuses if not s.ok]
    lines = [
        f"AUTOMATON v{VERSION} | {generated_at}",
        f"Unique: {len(all_evaluated)} | New: {new_count} | Dupes skipped: {suppressed_count}",
        (
            f"Promising: {counts.get(VERDICT_PROMISING, 0)} | "
            f"Review: {counts.get(VERDICT_REVIEW, 0)} | "
            f"Ineligible: {counts.get(VERDICT_INELIGIBLE, 0)} | "
            f"Blocked: {counts.get(VERDICT_BLOCKED, 0)}"
        ),
    ]
    if failed:
        lines.append(f"FAILED SOURCES: {', '.join(failed)}")
    if new_promising:
        lines.append("Top New Matches:")
        for idx, e in enumerate(new_promising[:5], 1):
            lines.append(
                f"  {idx}. [{e.evaluation.score}] {e.opportunity.title} @ {e.opportunity.company} "
                f"({e.evaluation.kenya_eligibility}) - {e.opportunity.url}"
            )
    else:
        lines.append("Top New Matches: None in this scan.")
    if next_actions:
        lines.append(f"Next: {next_actions[0]}")
    return "\n".join(lines) + "\n"


def write_reports(
    output_dir: Path,
    *,
    json_report: dict[str, Any],
    markdown_report: str,
    mobile_summary: str,
) -> None:
    """Write report artifacts to disk safely."""
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "opportunities.json").write_text(
        json.dumps(json_report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (output_dir / "daily_report.md").write_text(markdown_report, encoding="utf-8")
    (output_dir / "summary.txt").write_text(mobile_summary, encoding="utf-8")


def _format_opportunity_md(idx: int, entry: EvaluatedOpportunity) -> list[str]:
    opp = entry.opportunity
    ev = entry.evaluation
    lines = [
        f"### {idx}. [{ev.score}/100] {md_escape(opp.title, 180)}",
        f"- **Company:** {md_escape(opp.company, 120)} | **Source:** {md_escape(opp.source_name, 60)} | **Category:** `{ev.category}`",
        f"- **Kenya Eligibility:** `{ev.kenya_eligibility}` — {md_escape('; '.join(ev.eligibility_evidence), 200)}",
        f"- **Pay:** `{ev.payment_status}` — {md_escape(ev.expected_earnings_note, 140)}",
        f"- **Effort:** `{ev.effort_level}` | **Verdict:** `{ev.verdict}` | **Approval:** human review required",
        f"- **Link:** {md_link('Open listing', opp.url)}",
    ]
    if ev.positive_signals:
        lines.append(f"- **Fit signals:** {md_escape(', '.join(ev.positive_signals[:6]), 200)}")
    if ev.barrier_signals:
        lines.append(f"- **Barriers:** {md_escape(', '.join(ev.barrier_signals[:4]), 200)}")
    if ev.risk_flags:
        lines.append(f"- **Risk flags:** {md_escape(', '.join(ev.risk_flags), 200)}")
    if ev.negated_flags_ignored:
        lines.append(
            f"- **Negated phrases ignored (check manually):** {md_escape(', '.join(ev.negated_flags_ignored), 160)}"
        )
    lines.append("")
    return lines


def _count_verdicts(items: list[EvaluatedOpportunity]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        v = item.evaluation.verdict
        counts[v] = counts.get(v, 0) + 1
    return counts
