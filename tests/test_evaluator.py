import unittest

from automaton.evaluator import evaluate_opportunity
from automaton.models import (
    ELIG_EXCLUDED_KENYA,
    ELIG_GLOBAL_LIKELY,
    ELIG_KENYA_EXPLICIT,
    ELIG_RESTRICTED_OTHER,
    ELIG_UNCLEAR,
    PAY_RANGE_LISTED,
    PAY_UNPAID_OR_COMMISSION,
    PAY_UPFRONT_COST_DETECTED,
    VERDICT_BLOCKED,
    VERDICT_HIGH_RISK,
    VERDICT_INELIGIBLE,
    VERDICT_PROMISING,
    VERDICT_REVIEW,
    RawOpportunity,
)


def _make_opp(**overrides) -> RawOpportunity:
    defaults = dict(
        source_key="remoteok",
        source_name="Remote OK",
        external_id="remoteok:1",
        canonical_url="https://example.com/job/1",
        url="https://example.com/job/1",
        title="Entry Level Customer Support Specialist",
        company="Acme Global Ltd",
        location="Worldwide",
        salary_text="USD 24,000 - 30,000",
        salary_min=24000.0,
        salary_max=30000.0,
        salary_currency="USD",
        published="2026-12-20T00:00:00+00:00",
        description=(
            "We are hiring a junior remote customer support specialist open to applicants worldwide "
            "including Kenya. Training provided. We never charge an application fee. "
            "Please apply through our official website."
        ),
        tags=["customer support", "remote"],
        remote_flag=True,
    )
    defaults.update(overrides)
    return RawOpportunity(**defaults)


class EvaluatorTests(unittest.TestCase):
    def test_legitimate_kenya_eligible_job_with_negated_fee_is_promising(self) -> None:
        ev = evaluate_opportunity(_make_opp())
        self.assertEqual(ev.kenya_eligibility, ELIG_KENYA_EXPLICIT)
        self.assertEqual(ev.payment_status, PAY_RANGE_LISTED)
        self.assertEqual(ev.scam_flags, [])
        self.assertIn("negated:application fee", ev.negated_flags_ignored)
        self.assertEqual(ev.verdict, VERDICT_PROMISING)
        self.assertGreaterEqual(ev.score, 75)
        self.assertTrue(ev.requires_human_approval)

    def test_intern_does_not_match_internal_international_or_internet(self) -> None:
        opp = _make_opp(
            title="Senior Staff Distributed Systems Architect (Internal Platform)",
            company="BigCorp International",
            location="San Francisco, CA",
            description=(
                "Build internal internet infrastructure for international teams. "
                "Remote-first in North America only. No Africa. 5-7 years experience. No visa sponsorship."
            ),
            tags=["go", "kubernetes"],
        )
        ev = evaluate_opportunity(opp)
        self.assertFalse(any("internship" in s for s in ev.positive_signals))
        self.assertEqual(ev.kenya_eligibility, ELIG_EXCLUDED_KENYA)
        self.assertEqual(ev.verdict, VERDICT_INELIGIBLE)
        self.assertLessEqual(ev.score, 25)

    def test_anywhere_in_the_us_is_blocked_as_ineligible(self) -> None:
        opp = _make_opp(
            title="Customer Support Representative",
            company="US Co",
            location="United States",
            description=(
                "Work from anywhere in the US! Remote within the United States only. "
                "US-based candidates only. Must be authorized to work in the US."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_RESTRICTED_OTHER)
        self.assertEqual(ev.verdict, VERDICT_INELIGIBLE)
        self.assertLessEqual(ev.score, 25)

    def test_upfront_fee_or_scam_is_hard_blocked(self) -> None:
        opp = _make_opp(
            description=(
                "Great worldwide remote entry level job! Applicants must pay a registration fee "
                "and buy a starter kit before onboarding. Guaranteed daily profit."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.payment_status, PAY_UPFRONT_COST_DETECTED)
        self.assertEqual(ev.verdict, VERDICT_BLOCKED)
        self.assertLessEqual(ev.score, 10)
        self.assertTrue(len(ev.scam_flags) >= 2)

    def test_south_africa_only_does_not_match_africa_for_kenya(self) -> None:
        opp = _make_opp(
            location="Remote",
            description="Junior virtual assistant role. South Africa only. Must reside in South Africa.",
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_RESTRICTED_OTHER)
        self.assertEqual(ev.verdict, VERDICT_INELIGIBLE)

    def test_commission_only_is_high_risk_review(self) -> None:
        opp = _make_opp(
            title="Appointment Setter",
            salary_text="",
            salary_min=None,
            salary_max=None,
            description=(
                "Worldwide remote entry level appointment setter. Commission-only compensation, "
                "no base salary. Flexible hours."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.payment_status, PAY_UNPAID_OR_COMMISSION)
        self.assertEqual(ev.verdict, VERDICT_HIGH_RISK)
        self.assertLessEqual(ev.score, 40)

    def test_unclear_location_never_becomes_promising(self) -> None:
        opp = _make_opp(
            location="Remote",
            description=(
                "Entry level virtual assistant and customer support role. No prior experience needed. "
                "Flexible part-time hours. Training provided for motivated applicants."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_UNCLEAR)
        self.assertNotEqual(ev.verdict, VERDICT_PROMISING)
        self.assertEqual(ev.verdict, VERDICT_REVIEW)

    def test_synonym_stacking_does_not_double_count_score(self) -> None:
        plain = _make_opp(
            location="Worldwide",
            description="Entry level customer support specialist. Remote worldwide with training provided.",
        )
        stuffed = _make_opp(
            location="Worldwide",
            description=(
                "Entry level entry-level junior trainee graduate associate customer support "
                "customer service virtual assistant data entry part-time part time freelance "
                "remote work from home worldwide anywhere global remote."
            ),
        )
        ev_plain = evaluate_opportunity(plain)
        ev_stuffed = evaluate_opportunity(stuffed)
        self.assertEqual(ev_plain.kenya_eligibility, ELIG_GLOBAL_LIKELY)
        # Stuffed keywords add at most the missing flexible_work group (+6), never +60.
        self.assertLessEqual(ev_stuffed.base_score - ev_plain.base_score, 8)

    def test_non_remote_arbeitnow_listing_is_ineligible(self) -> None:
        opp = _make_opp(
            source_key="arbeitnow",
            source_name="Arbeitnow",
            location="Munich",
            remote_flag=False,
            description="Support team member joining our Munich team. Great benefits and training provided.",
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_RESTRICTED_OTHER)
        self.assertEqual(ev.verdict, VERDICT_INELIGIBLE)


if __name__ == "__main__":
    unittest.main()
