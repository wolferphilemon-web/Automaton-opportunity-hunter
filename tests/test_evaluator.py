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

    # --- Issue 1: Foreign restrictions vs incidental Kenya mentions & conflicts ---

    def test_incidental_kenya_mention_does_not_override_us_restriction(self) -> None:
        opp = _make_opp(
            location="Remote",
            description=(
                "US citizens only. Our customer support team works with enterprise clients in Kenya "
                "and helps Swahili speakers worldwide."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_RESTRICTED_OTHER)
        self.assertEqual(ev.verdict, VERDICT_INELIGIBLE)
        self.assertLessEqual(ev.score, 25)
        self.assertTrue(any("incidental" in note.lower() for note in ev.eligibility_evidence))

    def test_incidental_kenya_mention_does_not_override_foreign_location_field(self) -> None:
        opp = _make_opp(
            location="London, UK",
            description="Support clients across East Africa and partner organizations in Nairobi, Kenya.",
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_RESTRICTED_OTHER)
        self.assertEqual(ev.verdict, VERDICT_INELIGIBLE)

    def test_incidental_kenya_mention_alone_remains_unclear(self) -> None:
        opp = _make_opp(
            location="Remote",
            description=(
                "Entry level research assistant supporting projects about education in Kenya. "
                "No prior experience needed. Training provided."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_UNCLEAR)
        self.assertNotEqual(ev.verdict, VERDICT_PROMISING)
        self.assertTrue(any("incidental" in note.lower() for note in ev.eligibility_evidence))

    def test_conflicting_kenya_and_us_statements_yield_unclear(self) -> None:
        opp = _make_opp(
            location="Remote",
            description="US citizens only. Also open to applicants in Kenya.",
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_UNCLEAR)
        self.assertNotEqual(ev.verdict, VERDICT_PROMISING)
        self.assertTrue(any("conflict" in note.lower() for note in ev.eligibility_evidence))

    def test_conflicting_us_location_field_and_hiring_in_kenya_yield_unclear(self) -> None:
        opp = _make_opp(
            location="United States",
            description="Junior customer support specialist. Hiring in Kenya with flexible hours.",
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_UNCLEAR)
        self.assertNotEqual(ev.verdict, VERDICT_PROMISING)
        self.assertTrue(any("conflict" in note.lower() for note in ev.eligibility_evidence))

    def test_conflicting_nairobi_location_and_us_citizens_only_yield_unclear(self) -> None:
        opp = _make_opp(
            location="Nairobi, Kenya",
            description="Entry level support role. US citizens only.",
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_UNCLEAR)
        self.assertNotEqual(ev.verdict, VERDICT_PROMISING)
        self.assertTrue(any("conflict" in note.lower() for note in ev.eligibility_evidence))

    def test_inside_and_outside_kenya_not_falsely_excluded(self) -> None:
        opp = _make_opp(
            location="Worldwide",
            description=(
                "Remote worldwide role open to applicants inside and outside Kenya. "
                "Entry level support with training provided."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertNotEqual(ev.kenya_eligibility, ELIG_EXCLUDED_KENYA)
        self.assertEqual(ev.kenya_eligibility, ELIG_GLOBAL_LIKELY)

    # --- Issue 2: German language requirement vs geographic restriction ---

    def test_german_language_requirement_not_geographic_restriction(self) -> None:
        opp = _make_opp(
            location="Worldwide",
            description=(
                "Remote worldwide customer support specialist. Fluent German required. "
                "Must speak German and English. Training provided."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_GLOBAL_LIKELY)
        self.assertNotEqual(ev.verdict, VERDICT_INELIGIBLE)
        self.assertTrue(any(b.startswith("language_requirement") for b in ev.barrier_signals))

    def test_german_language_plus_germany_residency_still_restricted(self) -> None:
        opp = _make_opp(
            location="Remote",
            description="Fluent German required. Must reside in Germany.",
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_RESTRICTED_OTHER)
        self.assertEqual(ev.verdict, VERDICT_INELIGIBLE)

    # --- Issue 3: Hybrid / onsite / in-office depend on established location ---

    def test_hybrid_in_nairobi_kenya_is_eligible(self) -> None:
        opp = _make_opp(
            location="Nairobi, Kenya",
            remote_flag=False,
            description=(
                "Junior customer support specialist. Hybrid role with 2 days in-office "
                "at our Nairobi office. Training provided."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_KENYA_EXPLICIT)
        self.assertNotEqual(ev.verdict, VERDICT_INELIGIBLE)
        self.assertTrue(any("physical presence" in note.lower() for note in ev.eligibility_evidence))

    def test_hybrid_or_onsite_without_foreign_location_is_unclear(self) -> None:
        opp = _make_opp(
            location="",
            remote_flag=None,
            description=(
                "Entry level virtual assistant. Hybrid schedule, occasional on-site meetings. "
                "Training provided."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_UNCLEAR)
        self.assertNotEqual(ev.verdict, VERDICT_INELIGIBLE)
        self.assertNotEqual(ev.verdict, VERDICT_PROMISING)

    def test_non_remote_without_location_is_unclear(self) -> None:
        opp = _make_opp(
            location="",
            remote_flag=False,
            description="Customer support agent. Full-time team member with training provided.",
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_UNCLEAR)
        self.assertNotEqual(ev.verdict, VERDICT_INELIGIBLE)

    def test_hybrid_in_berlin_still_ineligible(self) -> None:
        opp = _make_opp(
            location="Berlin, Germany",
            remote_flag=False,
            description="Hybrid support role working 3 days in-office in Berlin.",
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.kenya_eligibility, ELIG_RESTRICTED_OTHER)
        self.assertEqual(ev.verdict, VERDICT_INELIGIBLE)

    # --- Issue 4: Improved trailing & clause-bounded negation detection ---

    def test_trailing_negation_phrases_not_flagged_as_scams(self) -> None:
        opp = _make_opp(
            description=(
                "Worldwide remote entry level support role open to Kenya. "
                "An application fee is not required and no fee is necessary to apply. "
                "Registration fee is never charged. Training fee: none. Deposit required: $0."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.scam_flags, [])
        self.assertNotEqual(ev.payment_status, PAY_UPFRONT_COST_DETECTED)
        self.assertNotEqual(ev.verdict, VERDICT_BLOCKED)
        self.assertIn("negated:application fee", ev.negated_flags_ignored)
        self.assertIn("negated:registration fee", ev.negated_flags_ignored)
        self.assertIn("negated:training fee", ev.negated_flags_ignored)
        self.assertTrue(any("states no fee" in n.lower() for n in ev.payment_notes))

    def test_negation_does_not_leak_across_sentence_or_clause_boundaries(self) -> None:
        opp1 = _make_opp(
            description="We do not require experience. Application fee required before onboarding.",
        )
        ev1 = evaluate_opportunity(opp1)
        self.assertIn("application fee", ev1.scam_flags)
        self.assertEqual(ev1.verdict, VERDICT_BLOCKED)
        self.assertLessEqual(ev1.score, 10)

        opp2 = _make_opp(
            description="Application fee is not required; registration fee is required.",
        )
        ev2 = evaluate_opportunity(opp2)
        self.assertIn("registration fee", ev2.scam_flags)
        self.assertIn("negated:application fee", ev2.negated_flags_ignored)
        self.assertEqual(ev2.verdict, VERDICT_BLOCKED)

    # --- Issue 5: WhatsApp-only / Telegram-only trigger risk review, not fraud block ---

    def test_whatsapp_or_telegram_only_triggers_manual_review_not_fraud_block(self) -> None:
        for phrase in ("WhatsApp only", "Telegram only", "Interview on Telegram"):
            with self.subTest(phrase=phrase):
                opp = _make_opp(
                    description=(
                        f"Remote worldwide entry level customer support open to Kenya. "
                        f"Training provided. Contact via {phrase}."
                    ),
                )
                ev = evaluate_opportunity(opp)
                self.assertEqual(ev.scam_flags, [])
                self.assertNotEqual(ev.payment_status, PAY_UPFRONT_COST_DETECTED)
                self.assertNotEqual(ev.verdict, VERDICT_BLOCKED)
                self.assertNotEqual(ev.verdict, VERDICT_PROMISING)
                self.assertEqual(ev.verdict, VERDICT_HIGH_RISK)
                self.assertLessEqual(ev.score, 45)
                self.assertTrue(len(ev.risk_flags) >= 1)
                self.assertTrue(
                    any("not automatically fraud" in n.lower() for n in ev.legitimacy_notes)
                )
                self.assertTrue(ev.requires_human_approval)

    def test_whatsapp_only_plus_real_fee_still_blocked(self) -> None:
        opp = _make_opp(
            description=(
                "Entry level remote role open to Kenya. Contact via WhatsApp only. "
                "Pay a registration fee before training starts."
            ),
        )
        ev = evaluate_opportunity(opp)
        self.assertEqual(ev.payment_status, PAY_UPFRONT_COST_DETECTED)
        self.assertEqual(ev.verdict, VERDICT_BLOCKED)
        self.assertLessEqual(ev.score, 10)
        self.assertIn("registration fee", ev.scam_flags)
        self.assertIn("whatsapp only", ev.risk_flags)


if __name__ == "__main__":
    unittest.main()
