import tempfile
import unittest
from pathlib import Path

from automaton.evaluator import evaluate_opportunity
from automaton.learning import (
    compute_strategy_stats,
    discontinued_strategies,
    strategy_adjustment_map,
)
from automaton.models import (
    STRATEGY_DISCONTINUE,
    STRATEGY_PAUSE_REVIEW,
    STRATEGY_SCALE,
    RawOpportunity,
)
from automaton.storage import OpportunityStore


def _sample_opp(url: str = "https://example.com/job/10") -> RawOpportunity:
    return RawOpportunity(
        source_key="remoteok",
        source_name="Remote OK",
        external_id="remoteok:10",
        canonical_url=url,
        url=url,
        title="Entry Level Support Specialist",
        company="Legit Co",
        location="Worldwide",
        salary_text="USD 20,000 - 28,000",
        salary_min=20000.0,
        salary_max=28000.0,
        salary_currency="USD",
        published="2026-12-20T00:00:00+00:00",
        description="Remote worldwide customer support open to Kenya. Training provided.",
        tags=["support"],
        remote_flag=True,
    )


class StorageAndLearningTests(unittest.TestCase):
    def test_persistence_and_deduplication_across_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "automaton.db"
            opp = _sample_opp()
            ev = evaluate_opportunity(opp)

            with OpportunityStore(db) as store:
                is_new, count, *_ = store.upsert_opportunity(opp, ev)
                self.assertTrue(is_new)
                self.assertEqual(count, 1)
                store.mark_recommended([opp.canonical_url])

            # Confirm single portable DB file (no dangling -wal/-shm files).
            self.assertFalse(Path(str(db) + "-wal").exists())

            with OpportunityStore(db) as store:
                is_new2, count2, *_ = store.upsert_opportunity(opp, ev)
                self.assertFalse(is_new2)
                self.assertEqual(count2, 2)
                self.assertIn(opp.canonical_url, store.get_recommended_urls())

    def test_enforces_zero_upfront_budget_and_evidence_for_earnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "automaton.db"
            with OpportunityStore(db) as store:
                with self.assertRaises(ValueError):
                    store.add_experiment(
                        title="Paid directory",
                        hypothesis="Pay to unlock leads",
                        upfront_cost_ksh=500.0,
                    )
                with self.assertRaises(ValueError):
                    store.add_experiment(
                        title="Unverified claim",
                        hypothesis="Test task",
                        status="succeeded",
                        verified_earnings_ksh=1500.0,
                        evidence_note="",
                    )
                exp_id = store.add_experiment(
                    title="Verified transcription task",
                    hypothesis="Swahili audio gigs convert",
                    source_key="remoteok",
                    category="translation",
                    status="succeeded",
                    upfront_cost_ksh=0.0,
                    internet_data_cost_ksh=120.0,
                    hours_spent=2.0,
                    verified_earnings_ksh=1500.0,
                    evidence_note="Payment confirmation ref #TXN-901",
                )
                self.assertGreater(exp_id, 0)
                fin = store.summary_counts()["financials"]
                self.assertEqual(fin["upfront_cost_ksh"], 0.0)
                self.assertEqual(fin["internet_data_cost_ksh"], 120.0)
                self.assertEqual(fin["verified_earnings_ksh"], 1500.0)
                self.assertEqual(fin["net_after_data_ksh"], 1380.0)

    def test_strategy_learning_scales_winners_and_stops_losers(self) -> None:
        experiments = [
            # 3 consecutive failures -> DISCONTINUE
            {"id": 1, "source_key": "arbeitnow", "category": "sales", "status": "failed", "internet_data_cost_ksh": 50, "hours_spent": 1, "verified_earnings_ksh": 0},
            {"id": 2, "source_key": "arbeitnow", "category": "sales", "status": "failed", "internet_data_cost_ksh": 50, "hours_spent": 1, "verified_earnings_ksh": 0},
            {"id": 3, "source_key": "arbeitnow", "category": "sales", "status": "failed", "internet_data_cost_ksh": 50, "hours_spent": 1, "verified_earnings_ksh": 0},
            # 2 successes net positive -> SCALE
            {"id": 4, "source_key": "remoteok", "category": "customer_support", "status": "succeeded", "internet_data_cost_ksh": 100, "hours_spent": 2, "verified_earnings_ksh": 1200},
            {"id": 5, "source_key": "remoteok", "category": "customer_support", "status": "succeeded", "internet_data_cost_ksh": 100, "hours_spent": 2, "verified_earnings_ksh": 1800},
            # 1 success but net negative after data cost -> PAUSE_REVIEW
            {"id": 6, "source_key": "remoteok", "category": "data_tasks", "status": "succeeded", "internet_data_cost_ksh": 300, "hours_spent": 3, "verified_earnings_ksh": 150},
        ]
        stats = {
            (s.source_key, s.category): s
            for s in compute_strategy_stats(experiments)
        }
        self.assertEqual(stats[("arbeitnow", "sales")].recommendation, STRATEGY_DISCONTINUE)
        self.assertEqual(stats[("remoteok", "customer_support")].recommendation, STRATEGY_SCALE)
        self.assertEqual(stats[("remoteok", "data_tasks")].recommendation, STRATEGY_PAUSE_REVIEW)
        self.assertIn(("arbeitnow", "sales"), discontinued_strategies(list(stats.values())))
        adj = strategy_adjustment_map(list(stats.values()))
        self.assertEqual(adj[("arbeitnow", "sales")], -20)
        self.assertGreater(adj[("remoteok", "customer_support")], 0)


if __name__ == "__main__":
    unittest.main()
