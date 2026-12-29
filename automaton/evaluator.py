"""Multi-dimensional, Kenya-aware, negation-aware opportunity evaluator.

Scoring is intentionally transparent and heuristic-based. A high score or
absence of warning flags is NOT proof of legitimacy or hiring probability.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Pattern

from .models import (
    ELIG_EXCLUDED_KENYA,
    ELIG_GLOBAL_LIKELY,
    ELIG_KENYA_EXPLICIT,
    ELIG_RESTRICTED_OTHER,
    ELIG_UNCLEAR,
    PAY_AMOUNT_LISTED,
    PAY_RANGE_LISTED,
    PAY_UNLISTED,
    PAY_UNPAID_OR_COMMISSION,
    PAY_UPFRONT_COST_DETECTED,
    VERDICT_BLOCKED,
    VERDICT_HIGH_RISK,
    VERDICT_INELIGIBLE,
    VERDICT_LOW,
    VERDICT_PROMISING,
    VERDICT_REVIEW,
    Evaluation,
    RawOpportunity,
)


def _compile_terms(terms: tuple[str, ...]) -> list[tuple[str, Pattern[str]]]:
    compiled: list[tuple[str, Pattern[str]]] = []
    for term in terms:
        escaped = re.escape(term).replace(r"\ ", r"\s+")
        pattern = re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)
        compiled.append((term, pattern))
    return compiled


# Negation cues looked for shortly before a scam/fee/restriction phrase.
_NEGATION_RE = re.compile(
    r"\b(?:no|not|never|without|zero|free\s+of|don'?t|do\s+not|does\s+not|doesn'?t|"
    r"will\s+not|won'?t|cannot|can'?t|avoid|beware\s+of|report\s+any)\b"
    r"(?:\s+\w+){0,4}\s*$",
    re.IGNORECASE,
)

# Role category definitions (first highest-signal match wins).
_CATEGORY_PATTERNS: list[tuple[str, list[tuple[str, Pattern[str]]]]] = [
    ("customer_support", _compile_terms((
        "customer support", "customer service", "support specialist",
        "support agent", "help desk", "helpdesk", "client support",
        "technical support", "customer success", "chat support", "email support",
    ))),
    ("virtual_assistant", _compile_terms((
        "virtual assistant", "executive assistant", "admin assistant",
        "administrative assistant", "personal assistant", "online assistant",
    ))),
    ("data_tasks", _compile_terms((
        "data entry", "data labeling", "data labelling", "data annotation",
        "ai trainer", "ai tutor", "annotation", "transcription", "transcriber",
        "content moderator", "moderation", "research assistant", "web research",
    ))),
    ("content_writing", _compile_terms((
        "content writer", "copywriter", "technical writer", "writer",
        "editor", "proofreader", "blog writer", "ghostwriter", "copywriting",
    ))),
    ("translation", _compile_terms((
        "translator", "translation", "localization", "localisation",
        "interpreter", "swahili", "kiswahili", "subtitling", "captioning",
    ))),
    ("social_media_marketing", _compile_terms((
        "social media", "community manager", "digital marketing",
        "seo specialist", "seo", "email marketing", "content creator",
    ))),
    ("qa_testing", _compile_terms((
        "qa tester", "quality assurance", "manual tester", "software tester",
        "user testing", "usability tester", "beta tester", "bug tester",
    ))),
    ("design", _compile_terms((
        "canva", "graphic designer", "graphic design", "video editor",
        "ui designer", "ux designer", "illustrator", "thumbnail designer",
    ))),
    ("sales", _compile_terms((
        "sales representative", "sales development", "sdr", "bdr",
        "appointment setter", "lead generation", "account executive",
    ))),
    ("engineering_tech", _compile_terms((
        "software engineer", "backend engineer", "frontend engineer",
        "full stack", "fullstack", "devops", "sre", "platform engineer",
        "data engineer", "machine learning", "ml engineer", "kubernetes",
        "distributed systems", "architect", "embedded engineer", "security engineer",
    ))),
    ("operations_admin", _compile_terms((
        "operations coordinator", "project coordinator", "back office",
        "bookkeeper", "bookkeeping", "recruiter", "hr coordinator",
    ))),
]

# Grouped positive signals: each group awards points ONCE (prevents synonym stacking).
_POSITIVE_GROUPS: list[tuple[str, int, list[tuple[str, Pattern[str]]]]] = [
    ("entry_level", 14, _compile_terms((
        "entry level", "entry-level", "junior", "trainee", "apprentice",
        "graduate", "associate", "beginner friendly", "beginner-friendly",
    ))),
    ("no_experience", 12, _compile_terms((
        "no experience", "no prior experience", "training provided",
        "paid training", "onboarding provided", "no degree required",
    ))),
    ("internship", 5, _compile_terms(("intern", "internship"))),
    ("accessible_role", 10, _compile_terms((
        "customer support", "customer service", "virtual assistant",
        "data entry", "data labeling", "data labelling", "data annotation",
        "transcription", "translation", "swahili", "kiswahili",
        "content writer", "copywriter", "social media", "community manager",
        "research assistant", "qa tester", "content moderator",
        "appointment setter", "lead generation", "canva", "proofreader",
        "chat support", "email support", "ai trainer", "captioning",
    ))),
    ("flexible_work", 6, _compile_terms((
        "freelance", "contractor", "independent contractor",
        "part-time", "part time", "flexible hours", "async", "asynchronous",
    ))),
    ("remote_explicit", 5, _compile_terms((
        "remote", "work from home", "telecommute", "distributed team",
    ))),
]

# Experience / barrier penalties (grouped once per barrier type).
_BARRIER_GROUPS: list[tuple[str, int, list[tuple[str, Pattern[str]]]]] = [
    ("seniority_high", 16, _compile_terms((
        "principal", "staff engineer", "director", "vp of", "vice president",
        "head of", "chief", "cto", "cfo", "coo", "architect",
    ))),
    ("seniority_senior", 10, _compile_terms((
        "senior", "sr.", "lead engineer", "engineering manager", "tech lead",
    ))),
    ("years_heavy", 14, _compile_terms((
        "10+ years", "8+ years", "7+ years", "6+ years", "5+ years",
        "5-7 years", "7-10 years", "8-10 years", "minimum 5 years",
    ))),
    ("years_moderate", 6, _compile_terms((
        "3+ years", "4+ years", "3-5 years", "minimum 3 years",
    ))),
    ("advanced_degree", 10, _compile_terms((
        "phd required", "doctorate required", "masters required",
        "master's degree required", "cpa required", "bar admission",
        "medical license", "registered nurse", "nursing license",
    ))),
    ("security_or_visa_barrier", 12, _compile_terms((
        "security clearance", "top secret", "ts/sci", "no visa sponsorship",
        "visa sponsorship not available", "without sponsorship",
    ))),
]

# Scam / upfront-fee phrases (KSh 0 hard gate — negation-aware).
_SCAM_AND_FEE_PATTERNS = _compile_terms((
    "pay to apply", "application fee", "registration fee", "training fee",
    "onboarding fee", "verification fee", "processing fee", "activation fee",
    "starter kit", "deposit required", "upfront deposit", "upfront fee",
    "security deposit", "buy equipment from us", "pay for equipment before starting",
    "send us cryptocurrency", "send crypto", "send bitcoin", "wire transfer fee",
    "gift card", "guaranteed daily profit", "guaranteed income",
    "guaranteed returns", "double your money", "investment required",
    "money mule", "receive and forward money", "reshipping",
    "package forwarding", "check cashing", "buy our course",
    "whatsapp only", "telegram only", "interview on telegram",
    "pay a fee", "small fee required",
))

# Risk flags (warning, not automatically blocked unless combined).
_RISK_PATTERNS = _compile_terms((
    "unpaid training", "unpaid trial", "unpaid internship", "unpaid test project",
    "commission only", "commission-only", "100% commission",
    "must purchase", "crypto payment only", "paid in crypto only",
    "equity only", "revenue share only", "no base salary",
))

# Explicit zero-cost / no-fee wording (helpful note, NOT proof of legitimacy).
_NO_FEE_PATTERNS = _compile_terms((
    "never charge", "no application fee", "no registration fee",
    "no upfront fee", "no fee to apply", "free to apply",
))

# Kenya / Africa explicit exclusions.
_KENYA_EXCLUDED_PATTERNS = _compile_terms((
    "no kenya", "excluding kenya", "not open to kenya", "cannot hire in kenya",
    "no africa", "excluding africa", "outside africa", "not accepting applicants from africa",
))

# Explicit Kenya / East Africa / Africa eligibility.
_KENYA_EXPLICIT_PATTERNS = _compile_terms((
    "kenya", "nairobi", "mombasa", "kisumu", "east africa", "eastern africa",
    "sub-saharan africa", "ssa", "eat timezone", "gmt+3", "utc+3", "swahili", "kiswahili",
))
_AFRICA_GENERAL_PATTERNS = _compile_terms((
    "africa", "african countries", "pan-african",
))

# Country-restricted Africa phrases (NOT open to Kenya).
_OTHER_AFRICA_ONLY_PATTERNS = _compile_terms((
    "south africa only", "nigeria only", "egypt only", "morocco only",
    "ghana only", "must reside in south africa", "must be based in south africa",
    "must reside in nigeria", "must be based in nigeria", "south african citizens only",
))

# Global / worldwide eligibility phrases (checked for trailing qualifiers like "in the US").
_GLOBAL_PATTERNS = _compile_terms((
    "worldwide", "global remote", "remote worldwide", "remote - worldwide",
    "work from anywhere", "anywhere in the world", "any country",
    "location independent", "location-independent", "hire globally",
    "globally distributed", "all timezones", "any timezone", "anywhere",
))
_QUALIFIED_ANYWHERE_RE = re.compile(
    r"\banywhere\s+(?:in|within|across)\s+(?:the\s+)?"
    r"(?:us|u\.s\.|usa|united states|uk|u\.k\.|united kingdom|canada|eu|europe|"
    r"germany|france|spain|netherlands|australia|north america|latam|latin america|"
    r"india|philippines|apac|poland|ireland|switzerland|austria|belgium|italy|portugal)\b",
    re.IGNORECASE,
)

# Restrictive non-Kenya region patterns.
_RESTRICTED_REGION_PATTERNS = _compile_terms((
    "us only", "u.s. only", "usa only", "united states only",
    "us citizens only", "u.s. citizens only", "us citizen required",
    "us residents only", "must reside in the us", "must reside in the united states",
    "must be located in the us", "must be located in the united states",
    "must be based in the us", "must be based in the united states",
    "us-based only", "us based only", "authorized to work in the us",
    "authorized to work in the united states", "eligible to work in the us",
    "remote within the united states", "remote in the us only",
    "w2 only", "w-2 only", "1099 us only", "green card required",
    "uk only", "u.k. only", "uk residents only", "uk citizens only",
    "must reside in the uk", "must be based in the uk", "right to work in the uk",
    "eu only", "eu citizens only", "eu residents only", "europe only",
    "must reside in europe", "must be based in europe", "eu work permit",
    "european union only", "eea only", "dach only", "germany only",
    "must reside in germany", "must be based in germany", "fluent german required",
    "german fluency required", "must speak german", "c1 german", "c2 german",
    "canada only", "canadian residents only", "must reside in canada",
    "australia only", "australian citizens only", "must reside in australia",
    "north america only", "latam only", "latin america only",
    "apac only", "asia only", "india only", "philippines only",
    "remote - us", "remote (us)", "us remote only", "uk remote only", "eu remote only",
    "france only", "spain only", "netherlands only", "poland only",
    "singapore only", "japan only", "brazil only", "mexico only",
    "hybrid", "on-site", "onsite", "in-office", "in office",
))

_EMEA_PATTERNS = _compile_terms(("emea", "emea only"))

# Common non-Kenya city/country tokens when they appear specifically in `location`.
_NON_KENYA_LOCATION_TOKENS = _compile_terms((
    "united states", "usa", "us", "u.s.", "california", "san francisco",
    "new york", "austin", "seattle", "chicago", "boston", "texas", "florida",
    "united kingdom", "uk", "london", "manchester", "germany", "berlin",
    "munich", "hamburg", "frankfurt", "cologne", "stuttgart", "düsseldorf",
    "dusseldorf", "france", "paris", "netherlands", "amsterdam", "rotterdam",
    "spain", "madrid", "barcelona", "italy", "milan", "rome", "portugal",
    "lisbon", "poland", "warsaw", "ireland", "dublin", "switzerland", "zurich",
    "austria", "vienna", "sweden", "stockholm", "norway", "denmark", "copenhagen",
    "finland", "belgium", "brussels", "canada", "toronto", "vancouver",
    "australia", "sydney", "melbourne", "singapore", "japan", "tokyo",
    "india", "bangalore", "bengaluru", "mumbai", "brazil", "mexico",
    "south africa", "johannesburg", "cape town", "nigeria", "lagos", "egypt", "cairo",
    "north america", "latin america", "latam", "europe", "european union", "eu", "dach", "apac",
))

_SALARY_AMOUNT_RE = re.compile(
    r"(?:USD|EUR|GBP|CAD|AUD|KES|KSh|\$|€|£)\s?\d[\d,]*(?:\.\d{1,2})?"
    r"(?:\s*[kK])?(?:\s*(?:-|–|to)\s*(?:USD|EUR|GBP|CAD|AUD|KES|KSh|\$|€|£)?\s?\d[\d,]*(?:\.\d{1,2})?(?:\s*[kK])?)?",
    re.IGNORECASE,
)


def _is_negated(text: str, start: int) -> bool:
    window = text[max(0, start - 48):start]
    return bool(_NEGATION_RE.search(window))


def _find_matches(
    text: str,
    compiled: list[tuple[str, Pattern[str]]],
    *,
    check_negation: bool = False,
) -> tuple[list[str], list[str]]:
    """Return (active_hits, negated_hits) with unique term names preserving order."""
    active: list[str] = []
    negated: list[str] = []
    for term, pattern in compiled:
        for match in pattern.finditer(text):
            if check_negation and _is_negated(text, match.start()):
                if term not in negated:
                    negated.append(term)
                continue
            if term not in active:
                active.append(term)
            break
    return active, negated


def _detect_category(item: RawOpportunity, title_text: str, full_text: str) -> str:
    """Classify opportunity category prioritizing title matches."""
    for category, patterns in _CATEGORY_PATTERNS:
        hits, _ = _find_matches(title_text, patterns)
        if hits:
            return category
    for category, patterns in _CATEGORY_PATTERNS:
        hits, _ = _find_matches(full_text, patterns)
        if hits:
            return category
    return "general"


def _evaluate_location_eligibility(
    item: RawOpportunity,
    full_text: str,
) -> tuple[str, list[str]]:
    """Classify whether applicants in Kenya are likely eligible."""
    evidence: list[str] = []
    loc_text = item.location.lower()
    title_loc_text = f"{item.title} {item.location}".lower()

    # 1. Explicit exclusion of Kenya / Africa always wins.
    excluded, _ = _find_matches(full_text, _KENYA_EXCLUDED_PATTERNS)
    if excluded:
        return ELIG_EXCLUDED_KENYA, [f"Excluded: {', '.join(excluded)}"]

    # 2. Explicit Kenya / East Africa mention (negation-aware).
    kenya_hits, _ = _find_matches(full_text, _KENYA_EXPLICIT_PATTERNS, check_negation=True)
    if kenya_hits:
        evidence.append(f"Kenya/East Africa signal: {', '.join(kenya_hits)}")
        return ELIG_KENYA_EXPLICIT, evidence

    # 3. Single-country African restrictions that exclude Kenya.
    other_africa, _ = _find_matches(full_text, _OTHER_AFRICA_ONLY_PATTERNS)
    if other_africa:
        return ELIG_RESTRICTED_OTHER, [f"Other African country only: {', '.join(other_africa)}"]

    # 4. General Africa signal (if not negated).
    africa_hits, _ = _find_matches(full_text, _AFRICA_GENERAL_PATTERNS, check_negation=True)
    if africa_hits:
        evidence.append(f"Africa signal: {', '.join(africa_hits)}")
        return ELIG_KENYA_EXPLICIT, evidence

    # 5. Check explicit non-Kenya restrictions in title/location/body.
    restricted_hits, _ = _find_matches(full_text, _RESTRICTED_REGION_PATTERNS, check_negation=True)
    # Treat qualified "anywhere in the US/EU/UK..." as a restriction too.
    qual_matches = [m.group(0).strip() for m in _QUALIFIED_ANYWHERE_RE.finditer(full_text)]
    if qual_matches:
        restricted_hits.extend(q for q in qual_matches if q not in restricted_hits)

    # Filter out "hybrid"/"on-site" false match if listing is explicitly worldwide remote? No — hybrid implies physical presence.
    if restricted_hits:
        # Special case: some jobs list "hybrid" only in company boilerplate, check if global/remote doesn't cancel hard region locks.
        evidence.append(f"Restricted: {', '.join(restricted_hits[:4])}")
        return ELIG_RESTRICTED_OTHER, evidence

    # 6. Check global / worldwide phrases (excluding qualified "anywhere in the US" already caught).
    global_hits: list[str] = []
    for term, pattern in _GLOBAL_PATTERNS:
        for match in pattern.finditer(full_text):
            if term == "anywhere":
                # Ignore "anywhere in the US" etc. (already handled) and "anywhere from X to Y".
                trailing = full_text[match.end():match.end() + 24]
                if re.match(r"\s+(?:from|between)\b", trailing, re.IGNORECASE):
                    continue
                if _QUALIFIED_ANYWHERE_RE.match(full_text[match.start():match.end() + 36]):
                    continue
            if _is_negated(full_text, match.start()):
                continue
            global_hits.append(term)
            break

    # 7. Check if location field explicitly names a non-Kenya country/city.
    loc_foreign_hits, _ = _find_matches(loc_text, _NON_KENYA_LOCATION_TOKENS)
    if loc_foreign_hits and not global_hits:
        evidence.append(f"Location lists: {', '.join(loc_foreign_hits[:3])}")
        return ELIG_RESTRICTED_OTHER, evidence

    # 8. If remote_flag is explicitly False (e.g., Arbeitnow non-remote listing).
    if item.remote_flag is False and not global_hits:
        loc_note = item.location or "unspecified non-remote location"
        return ELIG_RESTRICTED_OTHER, [f"Marked non-remote ({loc_note})"]

    if global_hits:
        # If location also names a foreign country/city, downgrade to UNCLEAR for manual check.
        if loc_foreign_hits:
            return (
                ELIG_UNCLEAR,
                [
                    f"Conflicting location ({item.location}) vs global wording ({', '.join(global_hits[:2])})",
                ],
            )
        evidence.append(f"Global signal: {', '.join(global_hits[:3])}")
        return ELIG_GLOBAL_LIKELY, evidence

    emea_hits, _ = _find_matches(title_loc_text + " " + full_text, _EMEA_PATTERNS)
    if emea_hits:
        return ELIG_UNCLEAR, ["EMEA mentioned — confirm whether Kenya (EAT/GMT+3) is included"]

    return ELIG_UNCLEAR, ["No explicit Kenya or worldwide eligibility stated — verify before applying"]


def _evaluate_payment(
    item: RawOpportunity,
    full_text: str,
    scam_hits: list[str],
    risk_hits: list[str],
) -> tuple[str, list[str], str]:
    """Assess upfront-cost safety and pay transparency."""
    notes: list[str] = []

    if scam_hits:
        notes.append("Potential upfront fee or scam wording detected — do NOT pay or share info.")
        return PAY_UPFRONT_COST_DETECTED, notes, "Blocked — potential fee/scam signal"

    no_fee_hits, _ = _find_matches(full_text, _NO_FEE_PATTERNS)
    if no_fee_hits:
        notes.append(f"Listing states no fee ({no_fee_hits[0]}); still verify independently.")

    unpaid_or_commission = [
        h for h in risk_hits
        if any(k in h for k in ("unpaid", "commission", "equity only", "revenue share", "no base salary"))
    ]
    if unpaid_or_commission:
        notes.append(f"Pay risk: {', '.join(unpaid_or_commission)}")
        return PAY_UNPAID_OR_COMMISSION, notes, "Unpaid or variable/commission-only risk"

    if item.salary_min or item.salary_max:
        notes.append(f"Structured salary listed: {item.salary_text}")
        status = PAY_RANGE_LISTED if (item.salary_min and item.salary_max) else PAY_AMOUNT_LISTED
        notes.append("Confirm payout method works in Kenya (e.g. Wise, Payoneer, bank wire, Deel).")
        return status, notes, item.salary_text

    if item.salary_text:
        notes.append(f"Salary text listed: {item.salary_text}")
        status = PAY_RANGE_LISTED if ("-" in item.salary_text or "to" in item.salary_text.lower()) else PAY_AMOUNT_LISTED
        notes.append("Confirm payout method works in Kenya (e.g. Wise, Payoneer, bank wire, Deel).")
        return status, notes, item.salary_text

    match = _SALARY_AMOUNT_RE.search(item.description)
    if match:
        snippet = match.group(0).strip()
        notes.append(f"Possible pay mentioned in description: {snippet} (verify currency & period).")
        status = PAY_RANGE_LISTED if ("-" in snippet or "–" in snippet or "to" in snippet.lower()) else PAY_AMOUNT_LISTED
        return status, notes, f"{snippet} (unverified text mention)"

    notes.append("No salary or rate listed — verify pay and Kenya payout method before committing time.")
    return PAY_UNLISTED, notes, "Not listed"


def _estimate_effort(category: str, barriers: list[str], positive_signals: list[str]) -> str:
    if any(b.startswith(("seniority_", "years_heavy", "advanced_degree")) for b in barriers):
        return "high"
    if category in ("engineering_tech", "design") and "entry_level" not in positive_signals:
        return "high"
    if category in ("data_tasks", "qa_testing", "virtual_assistant", "customer_support", "translation"):
        if "entry_level" in positive_signals or "no_experience" in positive_signals:
            return "low"
        return "medium"
    return "medium"


def evaluate_opportunity(
    item: RawOpportunity,
    *,
    strategy_adjustment: int = 0,
    checked_at: str | None = None,
) -> Evaluation:
    """Evaluate a normalized opportunity across fit, Kenya eligibility, pay, and safety."""
    timestamp = checked_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    title_text = item.title.lower()
    tags_text = " ".join(item.tags).lower()
    full_text = " ".join((
        item.title,
        item.company,
        item.location,
        item.salary_text,
        tags_text,
        item.description,
    )).lower()

    category = _detect_category(item, title_text, full_text)
    item.category = category

    # Scam & fee detection (negation-aware).
    scam_hits, negated_scam = _find_matches(full_text, _SCAM_AND_FEE_PATTERNS, check_negation=True)
    risk_hits, negated_risk = _find_matches(full_text, _RISK_PATTERNS, check_negation=True)
    negated_ignored = [f"negated:{t}" for t in (negated_scam + negated_risk)]

    # Location eligibility (Kenya-focused).
    eligibility, elig_evidence = _evaluate_location_eligibility(item, full_text)

    # Payment & upfront-cost check.
    payment_status, payment_notes, earnings_note = _evaluate_payment(
        item, full_text, scam_hits, risk_hits
    )

    # Base heuristic score with grouped signals (no double counting).
    base_score = 30
    positive_signals: list[str] = []
    barrier_signals: list[str] = []

    for group_name, points, compiled in _POSITIVE_GROUPS:
        hits, _ = _find_matches(full_text, compiled)
        if hits:
            base_score += points
            positive_signals.append(f"{group_name} ({hits[0]})")

    for group_name, penalty, compiled in _BARRIER_GROUPS:
        hits, _ = _find_matches(full_text, compiled, check_negation=True)
        if hits:
            base_score -= penalty
            barrier_signals.append(f"{group_name} ({hits[0]})")

    # Location eligibility impact.
    if eligibility == ELIG_KENYA_EXPLICIT:
        base_score += 20
    elif eligibility == ELIG_GLOBAL_LIKELY:
        base_score += 14
    elif eligibility == ELIG_UNCLEAR:
        base_score -= 4
    elif eligibility in (ELIG_RESTRICTED_OTHER, ELIG_EXCLUDED_KENYA):
        base_score -= 30

    # Payment transparency impact.
    if payment_status in (PAY_RANGE_LISTED, PAY_AMOUNT_LISTED):
        base_score += 8
    elif payment_status == PAY_UNLISTED:
        base_score -= 3
    elif payment_status == PAY_UNPAID_OR_COMMISSION:
        base_score -= 18

    # Legitimacy / completeness notes (never claim legitimacy automatically).
    legitimacy_notes: list[str] = [
        "Verify employer website, domain age, and payout terms independently before applying.",
    ]
    if item.company.lower() in ("not listed", "confidential", "anonymous", "stealth", ""):
        base_score -= 8
        legitimacy_notes.append("Company name missing or hidden — higher caution required.")
    if len(item.description) < 120:
        base_score -= 5
        legitimacy_notes.append("Very short description — limited information to verify.")
    if scam_hits:
        legitimacy_notes.append(f"BLOCKED warning flags: {', '.join(scam_hits)}")
    if risk_hits:
        legitimacy_notes.append(f"Risk wording: {', '.join(risk_hits)}")

    # Apply bounded learning adjustment only when not hard-blocked/ineligible.
    clamped_adj = max(-20, min(10, int(strategy_adjustment)))
    raw_total = base_score + clamped_adj
    if scam_hits:
        score = min(10, max(0, raw_total - 50))
        verdict = VERDICT_BLOCKED
    elif eligibility in (ELIG_EXCLUDED_KENYA, ELIG_RESTRICTED_OTHER):
        score = min(25, max(0, raw_total))
        verdict = VERDICT_INELIGIBLE
    elif payment_status == PAY_UNPAID_OR_COMMISSION or len(risk_hits) >= 2:
        score = min(40, max(0, raw_total))
        verdict = VERDICT_HIGH_RISK
    else:
        score = max(0, min(100, raw_total))
        if score >= 65 and eligibility in (ELIG_KENYA_EXPLICIT, ELIG_GLOBAL_LIKELY):
            verdict = VERDICT_PROMISING
        elif score >= 48:
            verdict = VERDICT_REVIEW
        else:
            verdict = VERDICT_LOW

    effort = _estimate_effort(category, barrier_signals, [s.split(" ")[0] for s in positive_signals])

    return Evaluation(
        score=score,
        base_score=max(0, min(100, base_score)),
        strategy_adjustment=clamped_adj,
        verdict=verdict,
        category=category,
        kenya_eligibility=eligibility,
        eligibility_evidence=elig_evidence,
        payment_status=payment_status,
        payment_notes=payment_notes,
        effort_level=effort,
        expected_earnings_note=earnings_note,
        positive_signals=positive_signals,
        barrier_signals=barrier_signals,
        scam_flags=scam_hits,
        risk_flags=risk_hits,
        negated_flags_ignored=negated_ignored,
        legitimacy_notes=legitimacy_notes,
        requires_human_approval=True,
        checked_at=timestamp,
    )
