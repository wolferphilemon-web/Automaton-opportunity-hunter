"""Command-line interface for AUTOMATON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import DEFAULT_DB_PATH, DEFAULT_OUTPUT_DIR, DEFAULT_SOURCES, VERSION
from .evaluator import evaluate_opportunity
from .learning import (
    compute_strategy_stats,
    discontinued_strategies,
    strategy_adjustment_map,
)
from .models import (
    EXPERIMENT_STATUSES,
    OPPORTUNITY_STATUSES,
    VERDICT_BLOCKED,
    VERDICT_INELIGIBLE,
    VERDICT_PROMISING,
    VERDICT_REVIEW,
    EvaluatedOpportunity,
    Evaluation,
    RawOpportunity,
    SourceStatus,
)
from .reporter import (
    build_json_report,
    build_next_actions,
    render_markdown_report,
    render_mobile_summary,
    write_reports,
)
from .sources import Fetcher, fetch_all_sources, fetch_json
from .storage import OpportunityStore, utc_now


def run_scan(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    summary_file: Path | None = None,
    fetcher: Fetcher = fetch_json,
    delay_seconds: float = 1.0,
    allow_all_sources_failed: bool = False,
) -> int:
    """Execute one full discovery, evaluation, persistence, and reporting cycle."""
    started_at = utc_now()
    raw_items, source_statuses = fetch_all_sources(
        DEFAULT_SOURCES,
        fetcher=fetcher,
        delay_seconds=delay_seconds,
    )

    with OpportunityStore(db_path) as store:
        experiments = store.list_experiments()
        strategy_stats = compute_strategy_stats(experiments)
        adj_map = strategy_adjustment_map(strategy_stats)
        stopped_groups = discontinued_strategies(strategy_stats)
        previously_recommended = store.get_recommended_urls()

        evaluated: list[EvaluatedOpportunity] = []
        new_count = 0
        duplicate_count = 0

        for item in raw_items:
            # Determine initial category via an unadjusted evaluation, then apply matching strategy adjustment.
            prelim = evaluate_opportunity(item, strategy_adjustment=0, checked_at=started_at)
            adj = adj_map.get((item.source_key, prelim.category), 0)
            ev = prelim if adj == 0 else evaluate_opportunity(item, strategy_adjustment=adj, checked_at=started_at)

            is_new, times_seen, first_seen, last_seen, tracking_status = store.upsert_opportunity(
                item, ev, seen_at=started_at
            )
            if is_new:
                new_count += 1
            else:
                duplicate_count += 1

            evaluated.append(
                EvaluatedOpportunity(
                    opportunity=item,
                    evaluation=ev,
                    is_new=is_new,
                    times_seen=times_seen,
                    first_seen=first_seen,
                    last_seen=last_seen,
                    tracking_status=tracking_status,
                )
            )

        evaluated.sort(
            key=lambda e: (
                e.evaluation.score,
                e.is_new,
                bool(e.opportunity.salary_text),
                e.opportunity.published,
            ),
            reverse=True,
        )

        # Suppress duplicate recommendations and strategies marked DISCONTINUE.
        new_promising: list[EvaluatedOpportunity] = []
        review_items: list[EvaluatedOpportunity] = []
        suppressed_count = 0

        for entry in evaluated:
            url = entry.opportunity.canonical_url
            group_key = (entry.opportunity.source_key, entry.evaluation.category)
            already_recommended = url in previously_recommended
            is_user_closed = entry.tracking_status in ("skipped", "applied", "archived", "blocked")

            if entry.evaluation.verdict == VERDICT_PROMISING:
                if already_recommended or is_user_closed:
                    suppressed_count += 1
                elif group_key in stopped_groups:
                    suppressed_count += 1
                else:
                    new_promising.append(entry)
            elif entry.evaluation.verdict == VERDICT_REVIEW and not already_recommended and not is_user_closed:
                if group_key not in stopped_groups:
                    review_items.append(entry)

        store.mark_recommended(
            [e.opportunity.canonical_url for e in new_promising[:20]],
            when=started_at,
        )

        finished_at = utc_now()
        blocked_count = sum(1 for e in evaluated if e.evaluation.verdict == VERDICT_BLOCKED)
        ineligible_count = sum(1 for e in evaluated if e.evaluation.verdict == VERDICT_INELIGIBLE)
        promising_total = sum(1 for e in evaluated if e.evaluation.verdict == VERDICT_PROMISING)

        store.record_scan(
            version=VERSION,
            started_at=started_at,
            finished_at=finished_at,
            source_statuses=source_statuses,
            total_unique=len(evaluated),
            new_count=new_count,
            duplicate_count=duplicate_count,
            promising_count=promising_total,
            blocked_count=blocked_count,
            ineligible_count=ineligible_count,
        )

        counts = store.summary_counts()
        financials = counts["financials"]
        active_exps = sum(1 for r in experiments if r.get("status") == "active")

    next_actions = build_next_actions(
        new_promising=new_promising,
        source_statuses=source_statuses,
        strategy_stats=strategy_stats,
        active_experiments=active_exps,
    )

    json_report = build_json_report(
        generated_at=finished_at,
        source_statuses=source_statuses,
        evaluated=evaluated,
        new_count=new_count,
        duplicate_count=duplicate_count,
        previously_recommended_skipped=suppressed_count,
        strategy_stats=strategy_stats,
        financials=financials,
        next_actions=next_actions,
    )
    md_report = render_markdown_report(
        generated_at=finished_at,
        source_statuses=source_statuses,
        new_promising=new_promising,
        review_items=review_items,
        all_evaluated=evaluated,
        new_count=new_count,
        duplicate_count=duplicate_count,
        suppressed_count=suppressed_count,
        strategy_stats=strategy_stats,
        financials=financials,
        next_actions=next_actions,
    )
    mobile_summary = render_mobile_summary(
        generated_at=finished_at,
        all_evaluated=evaluated,
        new_promising=new_promising,
        new_count=new_count,
        suppressed_count=suppressed_count,
        source_statuses=source_statuses,
        next_actions=next_actions,
    )

    write_reports(
        output_dir,
        json_report=json_report,
        markdown_report=md_report,
        mobile_summary=mobile_summary,
    )

    if summary_file is not None:
        summary_file.parent.mkdir(parents=True, exist_ok=True)
        with summary_file.open("a", encoding="utf-8") as fh:
            fh.write(md_report + "\n")

    print(mobile_summary, end="")

    all_failed = bool(source_statuses) and all(not s.ok for s in source_statuses)
    if all_failed and not allow_all_sources_failed:
        print("ERROR: All sources failed to fetch.", file=sys.stderr)
        return 2
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    with OpportunityStore(Path(args.db)) as store:
        print(json.dumps(store.summary_counts(), indent=2))
    return 0


def _cmd_strategies(args: argparse.Namespace) -> int:
    with OpportunityStore(Path(args.db)) as store:
        stats = compute_strategy_stats(store.list_experiments())
    print(json.dumps([s.to_dict() for s in stats], indent=2))
    return 0


def _cmd_exp_add(args: argparse.Namespace) -> int:
    with OpportunityStore(Path(args.db)) as store:
        exp_id = store.add_experiment(
            title=args.title,
            hypothesis=args.hypothesis,
            source_key=args.source,
            category=args.category,
            opportunity_url=args.url or None,
            status=args.status,
            upfront_cost_ksh=args.upfront_cost,
            internet_data_cost_ksh=args.data_cost,
            hours_spent=args.hours,
            verified_earnings_ksh=args.earnings,
            evidence_note=args.evidence,
            outcome_notes=args.notes,
        )
    print(f"Created experiment #{exp_id}")
    return 0


def _cmd_exp_update(args: argparse.Namespace) -> int:
    with OpportunityStore(Path(args.db)) as store:
        store.update_experiment(
            args.id,
            status=args.status,
            internet_data_cost_ksh=args.data_cost,
            hours_spent=args.hours,
            verified_earnings_ksh=args.earnings,
            evidence_note=args.evidence,
            outcome_notes=args.notes,
        )
    print(f"Updated experiment #{args.id}")
    return 0


def _cmd_exp_list(args: argparse.Namespace) -> int:
    with OpportunityStore(Path(args.db)) as store:
        rows = store.list_experiments(status=args.status)
    print(json.dumps(rows, indent=2))
    return 0


def _cmd_opp_status(args: argparse.Namespace) -> int:
    with OpportunityStore(Path(args.db)) as store:
        updated = store.set_opportunity_status(args.url, args.status, args.note)
    if not updated:
        print(f"Opportunity not found: {args.url}", file=sys.stderr)
        return 1
    print(f"Updated {args.url} -> {args.status}")
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    """Regenerate reports from stored SQLite state without using internet data."""
    with OpportunityStore(Path(args.db)) as store:
        rows = store.list_top_opportunities(limit=100)
        experiments = store.list_experiments()
        strategy_stats = compute_strategy_stats(experiments)
        counts = store.summary_counts()
        financials = counts["financials"]

    entries: list[EvaluatedOpportunity] = []
    for r in rows:
        opp = RawOpportunity(
            source_key=r["source_key"],
            source_name=r["source_name"],
            external_id=r["external_id"],
            canonical_url=r["canonical_url"],
            url=r["canonical_url"],
            title=r["title"],
            company=r["company"],
            location=r["location"],
            salary_text=r["salary_text"],
            salary_min=None,
            salary_max=None,
            salary_currency="",
            published=r["published"],
            description="",
            tags=[],
            category=r["category"],
        )
        ev = Evaluation(
            score=int(r["score"]),
            base_score=int(r["base_score"]),
            strategy_adjustment=int(r["score"]) - int(r["base_score"]),
            verdict=r["verdict"],
            category=r["category"],
            kenya_eligibility=r["kenya_eligibility"],
            eligibility_evidence=json.loads(r["eligibility_evidence_json"]),
            payment_status=r["payment_status"],
            payment_notes=json.loads(r["payment_notes_json"]),
            effort_level=r["effort_level"],
            expected_earnings_note=r["salary_text"] or "Not listed",
            positive_signals=json.loads(r["positive_signals_json"]),
            barrier_signals=[],
            scam_flags=json.loads(r["scam_flags_json"]),
            risk_flags=json.loads(r["risk_flags_json"]),
            negated_flags_ignored=[],
            legitimacy_notes=[],
            checked_at=r["last_seen"],
        )
        entries.append(
            EvaluatedOpportunity(
                opportunity=opp,
                evaluation=ev,
                is_new=int(r["times_seen"]) == 1,
                times_seen=int(r["times_seen"]),
                first_seen=r["first_seen"],
                last_seen=r["last_seen"],
                tracking_status=r["tracking_status"],
            )
        )

    promising = [e for e in entries if e.evaluation.verdict == VERDICT_PROMISING]
    review = [e for e in entries if e.evaluation.verdict == VERDICT_REVIEW]
    active_exps = sum(1 for x in experiments if x.get("status") == "active")
    now_ts = utc_now()
    statuses = [SourceStatus(source_key="cache", source_name="Stored SQLite DB", ok=True, fetched_count=len(entries))]
    actions = build_next_actions(
        new_promising=promising,
        source_statuses=statuses,
        strategy_stats=strategy_stats,
        active_experiments=active_exps,
    )
    json_report = build_json_report(
        generated_at=now_ts,
        source_statuses=statuses,
        evaluated=entries,
        new_count=sum(1 for e in entries if e.is_new),
        duplicate_count=sum(1 for e in entries if not e.is_new),
        previously_recommended_skipped=0,
        strategy_stats=strategy_stats,
        financials=financials,
        next_actions=actions,
    )
    md_report = render_markdown_report(
        generated_at=now_ts,
        source_statuses=statuses,
        new_promising=promising,
        review_items=review,
        all_evaluated=entries,
        new_count=sum(1 for e in entries if e.is_new),
        duplicate_count=sum(1 for e in entries if not e.is_new),
        suppressed_count=0,
        strategy_stats=strategy_stats,
        financials=financials,
        next_actions=actions,
    )
    summary = render_mobile_summary(
        generated_at=now_ts,
        all_evaluated=entries,
        new_promising=promising,
        new_count=sum(1 for e in entries if e.is_new),
        suppressed_count=0,
        source_statuses=statuses,
        next_actions=actions,
    )
    write_reports(Path(args.out), json_report=json_report, markdown_report=md_report, mobile_summary=summary)
    print(summary, end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="automaton",
        description="AUTOMATON — zero-budget, Kenya-aware opportunity discovery and experiment tracker.",
    )
    parser.add_argument("--version", action="version", version=f"AUTOMATON {VERSION}")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database file.")
    parser.add_argument("--out", default=str(DEFAULT_OUTPUT_DIR), help="Directory for generated reports.")

    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Fetch public feeds, evaluate, persist, and generate reports.")
    p_scan.add_argument("--summary-file", default="", help="Optional file (e.g. GITHUB_STEP_SUMMARY) to append Markdown report.")
    p_scan.add_argument("--allow-all-sources-failed", action="store_true", help="Exit 0 even if every source fails.")

    sub.add_parser("status", help="Show tracked counts, financial ledger, and latest scan metadata.")
    sub.add_parser("strategies", help="Show learning metrics and recommendations per source/category.")
    sub.add_parser("report", help="Regenerate reports from stored SQLite DB (offline, saves mobile data).")

    p_ea = sub.add_parser("experiment-add", help="Record a new income experiment (strict KSh 0 upfront).")
    p_ea.add_argument("--title", required=True)
    p_ea.add_argument("--hypothesis", required=True)
    p_ea.add_argument("--source", default="manual")
    p_ea.add_argument("--category", default="general")
    p_ea.add_argument("--url", default="")
    p_ea.add_argument("--status", choices=EXPERIMENT_STATUSES, default="planned")
    p_ea.add_argument("--upfront-cost", type=float, default=0.0)
    p_ea.add_argument("--data-cost", type=float, default=0.0)
    p_ea.add_argument("--hours", type=float, default=0.0)
    p_ea.add_argument("--earnings", type=float, default=0.0)
    p_ea.add_argument("--evidence", default="")
    p_ea.add_argument("--notes", default="")

    p_eu = sub.add_parser("experiment-update", help="Update an existing experiment's outcome or costs.")
    p_eu.add_argument("--id", type=int, required=True)
    p_eu.add_argument("--status", choices=EXPERIMENT_STATUSES)
    p_eu.add_argument("--data-cost", type=float)
    p_eu.add_argument("--hours", type=float)
    p_eu.add_argument("--earnings", type=float)
    p_eu.add_argument("--evidence")
    p_eu.add_argument("--notes")

    p_el = sub.add_parser("experiment-list", help="List tracked experiments.")
    p_el.add_argument("--status", choices=EXPERIMENT_STATUSES)

    p_os = sub.add_parser("opportunity-status", help="Update tracking status for a stored opportunity.")
    p_os.add_argument("--url", required=True)
    p_os.add_argument("--status", choices=OPPORTUNITY_STATUSES, required=True)
    p_os.add_argument("--note", default="")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "scan":
            summary_path = Path(args.summary_file) if args.summary_file else None
            return run_scan(
                db_path=Path(args.db),
                output_dir=Path(args.out),
                summary_file=summary_path,
                allow_all_sources_failed=args.allow_all_sources_failed,
            )
        if args.command == "status":
            return _cmd_status(args)
        if args.command == "strategies":
            return _cmd_strategies(args)
        if args.command == "report":
            return _cmd_report(args)
        if args.command == "experiment-add":
            return _cmd_exp_add(args)
        if args.command == "experiment-update":
            return _cmd_exp_update(args)
        if args.command == "experiment-list":
            return _cmd_exp_list(args)
        if args.command == "opportunity-status":
            return _cmd_opp_status(args)
        parser.error(f"Unknown command: {args.command}")
        return 2
    except ValueError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
