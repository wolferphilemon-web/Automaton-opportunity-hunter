"""Persistent SQLite storage for opportunity history, scans, and experiments.

Uses DELETE journal mode (single portable .db file) so backups on Android
and persistence in GitHub Actions caches never leave split WAL/SHM files.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import MAX_UPFRONT_COST_KSH
from .models import (
    EXPERIMENT_STATUSES,
    OPPORTUNITY_STATUSES,
    Evaluation,
    RawOpportunity,
    SourceStatus,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class OpportunityStore:
    """SQLite-backed history and experiment ledger."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._conn.execute("PRAGMA journal_mode = DELETE;")
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> OpportunityStore:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS opportunities (
                canonical_url TEXT PRIMARY KEY,
                external_id TEXT NOT NULL,
                source_key TEXT NOT NULL,
                source_name TEXT NOT NULL,
                title TEXT NOT NULL,
                company TEXT NOT NULL,
                location TEXT NOT NULL,
                salary_text TEXT NOT NULL,
                published TEXT NOT NULL,
                category TEXT NOT NULL,
                score INTEGER NOT NULL,
                base_score INTEGER NOT NULL,
                verdict TEXT NOT NULL,
                kenya_eligibility TEXT NOT NULL,
                payment_status TEXT NOT NULL,
                effort_level TEXT NOT NULL,
                scam_flags_json TEXT NOT NULL,
                risk_flags_json TEXT NOT NULL,
                positive_signals_json TEXT NOT NULL,
                eligibility_evidence_json TEXT NOT NULL,
                payment_notes_json TEXT NOT NULL,
                tracking_status TEXT NOT NULL DEFAULT 'new',
                recommended_count INTEGER NOT NULL DEFAULT 0,
                last_recommended_at TEXT,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                times_seen INTEGER NOT NULL DEFAULT 1,
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS scans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                version TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                sources_checked INTEGER NOT NULL,
                sources_failed INTEGER NOT NULL,
                source_statuses_json TEXT NOT NULL,
                total_unique INTEGER NOT NULL,
                new_count INTEGER NOT NULL,
                duplicate_count INTEGER NOT NULL,
                promising_count INTEGER NOT NULL,
                blocked_count INTEGER NOT NULL,
                ineligible_count INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS experiments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                opportunity_url TEXT,
                source_key TEXT NOT NULL,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                hypothesis TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'planned',
                upfront_cost_ksh REAL NOT NULL DEFAULT 0.0,
                internet_data_cost_ksh REAL NOT NULL DEFAULT 0.0,
                hours_spent REAL NOT NULL DEFAULT 0.0,
                verified_earnings_ksh REAL NOT NULL DEFAULT 0.0,
                evidence_note TEXT NOT NULL DEFAULT '',
                outcome_notes TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                ended_at TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (opportunity_url) REFERENCES opportunities(canonical_url) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_opp_verdict ON opportunities(verdict);
            CREATE INDEX IF NOT EXISTS idx_opp_source_cat ON opportunities(source_key, category);
            CREATE INDEX IF NOT EXISTS idx_exp_source_cat ON experiments(source_key, category);
            """
        )
        self._conn.commit()

    def upsert_opportunity(
        self,
        item: RawOpportunity,
        ev: Evaluation,
        *,
        seen_at: str | None = None,
    ) -> tuple[bool, int, str, str, str]:
        """Insert or update an opportunity.

        Returns (is_new, times_seen, first_seen, last_seen, tracking_status).
        """
        ts = seen_at or utc_now()
        row = self._conn.execute(
            "SELECT first_seen, times_seen, tracking_status FROM opportunities WHERE canonical_url = ?",
            (item.canonical_url,),
        ).fetchone()

        if row is None:
            initial_status = "blocked" if ev.verdict == "BLOCKED_SCAM_OR_COST" else "new"
            self._conn.execute(
                """
                INSERT INTO opportunities (
                    canonical_url, external_id, source_key, source_name, title,
                    company, location, salary_text, published, category,
                    score, base_score, verdict, kenya_eligibility, payment_status,
                    effort_level, scam_flags_json, risk_flags_json,
                    positive_signals_json, eligibility_evidence_json, payment_notes_json,
                    tracking_status, first_seen, last_seen, times_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    item.canonical_url,
                    item.external_id,
                    item.source_key,
                    item.source_name,
                    item.title,
                    item.company,
                    item.location,
                    item.salary_text,
                    item.published,
                    ev.category,
                    ev.score,
                    ev.base_score,
                    ev.verdict,
                    ev.kenya_eligibility,
                    ev.payment_status,
                    ev.effort_level,
                    json.dumps(ev.scam_flags),
                    json.dumps(ev.risk_flags),
                    json.dumps(ev.positive_signals),
                    json.dumps(ev.eligibility_evidence),
                    json.dumps(ev.payment_notes),
                    initial_status,
                    ts,
                    ts,
                ),
            )
            self._conn.commit()
            return True, 1, ts, ts, initial_status

        times_seen = int(row["times_seen"]) + 1
        first_seen = str(row["first_seen"])
        tracking_status = str(row["tracking_status"])
        if ev.verdict == "BLOCKED_SCAM_OR_COST" and tracking_status == "new":
            tracking_status = "blocked"

        self._conn.execute(
            """
            UPDATE opportunities SET
                external_id = ?,
                source_key = ?,
                source_name = ?,
                title = ?,
                company = ?,
                location = ?,
                salary_text = ?,
                published = ?,
                category = ?,
                score = ?,
                base_score = ?,
                verdict = ?,
                kenya_eligibility = ?,
                payment_status = ?,
                effort_level = ?,
                scam_flags_json = ?,
                risk_flags_json = ?,
                positive_signals_json = ?,
                eligibility_evidence_json = ?,
                payment_notes_json = ?,
                tracking_status = ?,
                last_seen = ?,
                times_seen = ?
            WHERE canonical_url = ?
            """,
            (
                item.external_id,
                item.source_key,
                item.source_name,
                item.title,
                item.company,
                item.location,
                item.salary_text,
                item.published,
                ev.category,
                ev.score,
                ev.base_score,
                ev.verdict,
                ev.kenya_eligibility,
                ev.payment_status,
                ev.effort_level,
                json.dumps(ev.scam_flags),
                json.dumps(ev.risk_flags),
                json.dumps(ev.positive_signals),
                json.dumps(ev.eligibility_evidence),
                json.dumps(ev.payment_notes),
                tracking_status,
                ts,
                times_seen,
                item.canonical_url,
            ),
        )
        self._conn.commit()
        return False, times_seen, first_seen, ts, tracking_status

    def mark_recommended(self, urls: list[str], *, when: str | None = None) -> None:
        if not urls:
            return
        ts = when or utc_now()
        self._conn.executemany(
            """
            UPDATE opportunities
            SET recommended_count = recommended_count + 1,
                last_recommended_at = ?
            WHERE canonical_url = ?
            """,
            [(ts, u) for u in urls],
        )
        self._conn.commit()

    def get_recommended_urls(self) -> set[str]:
        rows = self._conn.execute(
            "SELECT canonical_url FROM opportunities WHERE recommended_count > 0"
        ).fetchall()
        return {str(r["canonical_url"]) for r in rows}

    def set_opportunity_status(self, canonical_url: str, status: str, note: str = "") -> bool:
        if status not in OPPORTUNITY_STATUSES:
            raise ValueError(f"Invalid opportunity status {status!r}; expected one of {OPPORTUNITY_STATUSES}")
        cur = self._conn.execute(
            """
            UPDATE opportunities
            SET tracking_status = ?,
                notes = CASE WHEN ? != '' THEN ? ELSE notes END
            WHERE canonical_url = ?
            """,
            (status, note, note, canonical_url),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def record_scan(
        self,
        *,
        version: str,
        started_at: str,
        finished_at: str,
        source_statuses: list[SourceStatus],
        total_unique: int,
        new_count: int,
        duplicate_count: int,
        promising_count: int,
        blocked_count: int,
        ineligible_count: int,
    ) -> int:
        failed = sum(1 for s in source_statuses if not s.ok)
        cur = self._conn.execute(
            """
            INSERT INTO scans (
                version, started_at, finished_at, sources_checked, sources_failed,
                source_statuses_json, total_unique, new_count, duplicate_count,
                promising_count, blocked_count, ineligible_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version,
                started_at,
                finished_at,
                len(source_statuses),
                failed,
                json.dumps([s.to_dict() for s in source_statuses]),
                total_unique,
                new_count,
                duplicate_count,
                promising_count,
                blocked_count,
                ineligible_count,
            ),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def add_experiment(
        self,
        *,
        title: str,
        hypothesis: str,
        source_key: str = "manual",
        category: str = "general",
        opportunity_url: str | None = None,
        status: str = "planned",
        upfront_cost_ksh: float = 0.0,
        internet_data_cost_ksh: float = 0.0,
        hours_spent: float = 0.0,
        verified_earnings_ksh: float = 0.0,
        evidence_note: str = "",
        outcome_notes: str = "",
        allow_nonzero_upfront_cost: bool = False,
    ) -> int:
        """Create an experiment row enforcing KSh 0 budget and earnings-evidence rules."""
        if status not in EXPERIMENT_STATUSES:
            raise ValueError(f"Invalid experiment status {status!r}; expected one of {EXPERIMENT_STATUSES}")
        if upfront_cost_ksh < 0 or internet_data_cost_ksh < 0 or hours_spent < 0 or verified_earnings_ksh < 0:
            raise ValueError("Costs, hours, and earnings must be non-negative.")
        if upfront_cost_ksh > MAX_UPFRONT_COST_KSH and not allow_nonzero_upfront_cost:
            raise ValueError(
                f"Upfront cost KSh {upfront_cost_ksh:.2f} violates the strict KSh 0 budget guardrail."
            )
        if verified_earnings_ksh > 0 and not evidence_note.strip():
            raise ValueError(
                "Recording verified earnings requires a non-empty evidence_note (never fabricate earnings)."
            )

        linked_url = opportunity_url
        if linked_url:
            exists = self._conn.execute(
                "SELECT 1 FROM opportunities WHERE canonical_url = ?",
                (linked_url,),
            ).fetchone()
            if exists is None:
                raise ValueError(f"Linked opportunity URL not found in database: {linked_url}")

        ts = utc_now()
        ended_at = ts if status in ("succeeded", "failed", "stopped") else None
        cur = self._conn.execute(
            """
            INSERT INTO experiments (
                opportunity_url, source_key, category, title, hypothesis, status,
                upfront_cost_ksh, internet_data_cost_ksh, hours_spent,
                verified_earnings_ksh, evidence_note, outcome_notes,
                started_at, ended_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                linked_url,
                source_key.strip().lower() or "manual",
                category.strip().lower() or "general",
                title.strip(),
                hypothesis.strip(),
                status,
                float(upfront_cost_ksh),
                float(internet_data_cost_ksh),
                float(hours_spent),
                float(verified_earnings_ksh),
                evidence_note.strip(),
                outcome_notes.strip(),
                ts,
                ended_at,
                ts,
            ),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def update_experiment(
        self,
        experiment_id: int,
        *,
        status: str | None = None,
        internet_data_cost_ksh: float | None = None,
        hours_spent: float | None = None,
        verified_earnings_ksh: float | None = None,
        evidence_note: str | None = None,
        outcome_notes: str | None = None,
    ) -> None:
        row = self._conn.execute(
            "SELECT * FROM experiments WHERE id = ?",
            (experiment_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Experiment #{experiment_id} not found.")

        new_status = status if status is not None else str(row["status"])
        if new_status not in EXPERIMENT_STATUSES:
            raise ValueError(f"Invalid experiment status {new_status!r}; expected one of {EXPERIMENT_STATUSES}")

        new_data_cost = float(row["internet_data_cost_ksh"]) if internet_data_cost_ksh is None else float(internet_data_cost_ksh)
        new_hours = float(row["hours_spent"]) if hours_spent is None else float(hours_spent)
        new_earnings = float(row["verified_earnings_ksh"]) if verified_earnings_ksh is None else float(verified_earnings_ksh)
        new_evidence = str(row["evidence_note"]) if evidence_note is None else evidence_note.strip()
        new_outcome = str(row["outcome_notes"]) if outcome_notes is None else outcome_notes.strip()

        if new_data_cost < 0 or new_hours < 0 or new_earnings < 0:
            raise ValueError("Costs, hours, and earnings must be non-negative.")
        if new_earnings > 0 and not new_evidence:
            raise ValueError("Recording verified earnings requires a non-empty evidence_note.")

        ts = utc_now()
        ended_at = row["ended_at"]
        if new_status in ("succeeded", "failed", "stopped") and not ended_at:
            ended_at = ts

        self._conn.execute(
            """
            UPDATE experiments SET
                status = ?,
                internet_data_cost_ksh = ?,
                hours_spent = ?,
                verified_earnings_ksh = ?,
                evidence_note = ?,
                outcome_notes = ?,
                ended_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                new_status,
                new_data_cost,
                new_hours,
                new_earnings,
                new_evidence,
                new_outcome,
                ended_at,
                ts,
                experiment_id,
            ),
        )
        self._conn.commit()

    def list_experiments(self, status: str | None = None) -> list[dict[str, Any]]:
        if status:
            rows = self._conn.execute(
                "SELECT * FROM experiments WHERE status = ? ORDER BY id DESC",
                (status,),
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM experiments ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    def summary_counts(self) -> dict[str, Any]:
        opp_total = int(self._conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0])
        scan_total = int(self._conn.execute("SELECT COUNT(*) FROM scans").fetchone()[0])
        exp_total = int(self._conn.execute("SELECT COUNT(*) FROM experiments").fetchone()[0])
        verdicts = {
            str(r["verdict"]): int(r["cnt"])
            for r in self._conn.execute(
                "SELECT verdict, COUNT(*) AS cnt FROM opportunities GROUP BY verdict"
            ).fetchall()
        }
        financials = self._conn.execute(
            """
            SELECT
                COALESCE(SUM(upfront_cost_ksh), 0.0) AS upfront,
                COALESCE(SUM(internet_data_cost_ksh), 0.0) AS data_cost,
                COALESCE(SUM(verified_earnings_ksh), 0.0) AS earnings,
                COALESCE(SUM(hours_spent), 0.0) AS hours
            FROM experiments
            """
        ).fetchone()
        latest_scan = self._conn.execute(
            "SELECT * FROM scans ORDER BY id DESC LIMIT 1"
        ).fetchone()

        return {
            "opportunities_tracked": opp_total,
            "scans_recorded": scan_total,
            "experiments_recorded": exp_total,
            "verdicts": verdicts,
            "financials": {
                "upfront_cost_ksh": round(float(financials["upfront"]), 2),
                "internet_data_cost_ksh": round(float(financials["data_cost"]), 2),
                "verified_earnings_ksh": round(float(financials["earnings"]), 2),
                "net_after_data_ksh": round(
                    float(financials["earnings"]) - float(financials["data_cost"]) - float(financials["upfront"]),
                    2,
                ),
                "hours_spent": round(float(financials["hours"]), 2),
            },
            "latest_scan": dict(latest_scan) if latest_scan else None,
        }

    def list_top_opportunities(
        self,
        *,
        limit: int = 20,
        verdicts: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        if verdicts:
            placeholders = ",".join("?" for _ in verdicts)
            rows = self._conn.execute(
                f"SELECT * FROM opportunities WHERE verdict IN ({placeholders}) "
                "ORDER BY score DESC, last_seen DESC LIMIT ?",
                (*verdicts, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM opportunities ORDER BY score DESC, last_seen DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
