import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from automaton.cli import main, run_scan
from automaton.storage import OpportunityStore


class PipelineAndCLITests(unittest.TestCase):
    def _fake_fetcher(self, url: str):
        if "remoteok" in url:
            return [
                {"legal": "notice"},
                {
                    "id": 1,
                    "position": "Junior Customer Support [Kenya Welcome]",
                    "company": "Good Remote Co",
                    "url": "https://remoteok.com/remote-jobs/1?utm_source=test",
                    "location": "Worldwide",
                    "salary_min": 25000,
                    "salary_max": 32000,
                    "date": "2026-12-21T00:00:00+00:00",
                    "description": (
                        "Entry level customer support open to Kenya and worldwide applicants. "
                        "Training provided. We never charge an application fee."
                    ),
                    "tags": ["customer support"],
                },
                {
                    "id": 2,
                    "position": "Work From Anywhere Support",
                    "company": "US Only Co",
                    "url": "https://remoteok.com/remote-jobs/2",
                    "location": "United States",
                    "salary_min": 40000,
                    "salary_max": 50000,
                    "date": "2026-12-21T00:00:00+00:00",
                    "description": "Work from anywhere in the US! US citizens only.",
                    "tags": ["support"],
                },
            ]
        return {
            "data": [
                {
                    "slug": "scam-offer",
                    "title": "Guaranteed Daily Profit Task",
                    "company_name": "Unknown",
                    "url": "https://www.arbeitnow.com/jobs/scam-offer",
                    "location": "Remote",
                    "remote": True,
                    "created_at": 1766275200,
                    "description": "Pay a registration fee and receive and forward money for daily returns.",
                    "tags": ["remote"],
                }
            ]
        }

    def test_two_scans_suppress_duplicate_recommendations_and_write_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "automaton.db"
            out = Path(tmp) / "output"
            step_summary = Path(tmp) / "step_summary.md"

            rc1 = run_scan(
                db_path=db,
                output_dir=out,
                summary_file=step_summary,
                fetcher=self._fake_fetcher,
                delay_seconds=0,
            )
            self.assertEqual(rc1, 0)
            report1 = json.loads((out / "opportunities.json").read_text(encoding="utf-8"))
            self.assertEqual(report1["summary"]["total_unique"], 3)
            self.assertEqual(report1["summary"]["new_this_scan"], 3)
            self.assertEqual(report1["summary"]["by_verdict"]["PROMISING_VERIFY"], 1)
            self.assertEqual(report1["summary"]["by_verdict"]["INELIGIBLE_LOCATION"], 1)
            self.assertEqual(report1["summary"]["by_verdict"]["BLOCKED_SCAM_OR_COST"], 1)
            self.assertIn("\\[Kenya Welcome\\]", (out / "daily_report.md").read_text(encoding="utf-8"))
            self.assertTrue(step_summary.exists())

            # Second scan on same data suppresses duplicate recommendation.
            rc2 = run_scan(
                db_path=db,
                output_dir=out,
                fetcher=self._fake_fetcher,
                delay_seconds=0,
            )
            self.assertEqual(rc2, 0)
            report2 = json.loads((out / "opportunities.json").read_text(encoding="utf-8"))
            self.assertEqual(report2["summary"]["new_this_scan"], 0)
            self.assertEqual(report2["summary"]["previously_seen"], 3)
            self.assertEqual(report2["summary"]["previously_recommended_suppressed"], 1)

    def test_discontinued_strategy_suppresses_recommendations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "automaton.db"
            out = Path(tmp) / "output"
            with OpportunityStore(db) as store:
                for i in range(3):
                    store.add_experiment(
                        title=f"Support attempt {i}",
                        hypothesis="Apply via Remote OK",
                        source_key="remoteok",
                        category="customer_support",
                        status="failed",
                        internet_data_cost_ksh=30.0,
                    )

            rc = run_scan(db_path=db, output_dir=out, fetcher=self._fake_fetcher, delay_seconds=0)
            self.assertEqual(rc, 0)
            report = json.loads((out / "opportunities.json").read_text(encoding="utf-8"))
            self.assertEqual(report["summary"]["previously_recommended_suppressed"], 1)
            self.assertIn("DISCONTINUE", (out / "daily_report.md").read_text(encoding="utf-8"))

    def test_all_sources_failed_exits_nonzero_and_writes_report(self) -> None:
        def failing_fetcher(_url: str):
            raise urllib.error.URLError("offline")

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "automaton.db"
            out = Path(tmp) / "output"
            rc = run_scan(db_path=db, output_dir=out, fetcher=failing_fetcher, delay_seconds=0)
            self.assertEqual(rc, 2)
            self.assertIn("FAILED SOURCES", (out / "summary.txt").read_text(encoding="utf-8"))

    def test_cli_experiment_and_status_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "automaton.db")
            out = str(Path(tmp) / "output")
            self.assertEqual(
                main([
                    "--db", db, "--out", out, "experiment-add",
                    "--title", "Swahili captioning",
                    "--hypothesis", "Local language edge",
                    "--source", "manual",
                    "--category", "translation",
                    "--status", "active",
                    "--data-cost", "50",
                ]),
                0,
            )
            self.assertEqual(
                main([
                    "--db", db, "--out", out, "experiment-update",
                    "--id", "1",
                    "--status", "succeeded",
                    "--earnings", "1200",
                    "--evidence", "M-Pesa receipt #ABC123",
                    "--hours", "3",
                ]),
                0,
            )
            self.assertEqual(main(["--db", db, "--out", out, "strategies"]), 0)
            self.assertEqual(main(["--db", db, "--out", out, "status"]), 0)
            self.assertEqual(main(["--db", db, "--out", out, "report"]), 0)
            self.assertTrue((Path(out) / "daily_report.md").exists())


if __name__ == "__main__":
    unittest.main()
