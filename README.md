# AUTOMATON — Zero-Budget Opportunity Discovery & Experiment Platform

AUTOMATON is a free, zero-dependency Python 3.11+ system designed to help a solo operator in **Kenya** with a strict **KSh 0 upfront budget** discover legitimate remote opportunities, filter out location-restricted and risky listings, prevent duplicate recommendations, and learn from real, evidence-backed experiments.

> **Important honesty note:** AUTOMATON does **not** guarantee income, verify employer legitimacy automatically, apply to jobs, create accounts, message recruiters, or handle money. Every score is a transparent heuristic estimate, and human approval is required before any external action.

---

## Repository Status & Versions

| Version | File(s) | Status |
|---|---|---|
| **v1.0 (new)** | `automaton/`, `tests/`, `.github/workflows/automaton.yml` | Tested offline (`26` passing unit/integration tests). Ready for live GitHub Actions verification. |
| v0.6 (preserved) | `automaton_v0_6.py`, `.github/workflows/hunt-v06.yml` | Kept intact until v1.0 is live-verified on GitHub Actions. |
| v0.5 (preserved) | `automaton_v0_5.py`, `.github/workflows/hunt.yml` | Kept intact. Note: `hunt.yml` was auto-disabled by GitHub on `2026-12-13` after 60 days without repo activity. |

---

## What v1.0 Improves Over v0.5 / v0.6

1. **Accurate HTML & URL safety** (`automaton/sanitize.py`): Uses Python's stdlib `html.parser` to strip scripts, styles, comments, and HTML entities (fixing v0.5's double-escaped regex bug). Validates `http`/`https` URLs, strips tracking params (`utm_*`, `fbclid`, etc.), and escapes Markdown to prevent report injection.
2. **Kenya-aware location eligibility** (`automaton/evaluator.py`):
   - Word-boundary matching (`intern` no longer matches `internal`, `international`, or `internet`).
   - Detects qualified traps like `"anywhere in the US"` and `"US citizens only"` and hard-gates them as `INELIGIBLE_LOCATION`.
   - Distinguishes `ELIGIBLE_KENYA`, `LIKELY_ELIGIBLE_GLOBAL`, `UNCLEAR`, `RESTRICTED_OTHER_REGION`, and `EXCLUDED_KENYA`.
   - Only allows `PROMISING_VERIFY` when eligibility is Kenya/global — unclear listings stay in `REVIEW`.
3. **Negation-aware scam & payment checks**:
   - Phrases like `"We never charge an application fee"` are no longer falsely flagged as scams (and are shown transparently under *Negated phrases ignored*).
   - Active fee/scam phrases (`application fee`, `starter kit`, `money mule`, `reshipping`, `whatsapp only`, etc.) hard-block the listing as `BLOCKED_SCAM_OR_COST`.
   - Extracts Remote OK's `salary_min`/`salary_max` ranges (previously missed).
   - Eliminates synonym double-counting (`entry level` + `entry-level` no longer stack).
4. **Persistent history & duplicate suppression** (`automaton/storage.py`):
   - Single-file SQLite database (`data/automaton.db`, zero external dependencies).
   - Tracks `first_seen`, `last_seen`, `times_seen`, and `recommended_count` so already-recommended listings are suppressed on repeat scans.
5. **Experiment ledger & learning loop** (`automaton/learning.py`):
   - Enforces the **KSh 0 upfront cost** guardrail (rejects nonzero upfront costs unless explicitly overridden in code).
   - Tracks **internet/data costs separately** from upfront fees.
   - Refuses to record positive `verified_earnings_ksh` without an `evidence_note`.
   - Automatically flags strategy groups `(source, category)` as `SCALE`, `CONTINUE`, `PAUSE_REVIEW`, or `DISCONTINUE` (stops repeating strategies with 3+ consecutive failures and KSh 0 verified earnings).
6. **Reliable GitHub Actions workflow** (`.github/workflows/automaton.yml`):
   - Runs all automated tests before scanning.
   - Persists `data/automaton.db` via Actions cache + 90-day artifact backup.
   - Fails loudly (exit code `2`) if all sources fail, while still uploading the failure report.
   - Writes the daily report directly to the **GitHub Job Summary** so you can read it in the GitHub Android app without downloading a zip.

---

## Android-Only Setup (Beginner Guide)

### Option A — Free Cloud Scans Only (No App Install Needed)

1. Open this repository in Chrome or the **GitHub Android app**.
2. Tap the **Actions** tab.
3. If prompted to enable workflows, tap **Enable**.
4. Select **AUTOMATON v1.0 Opportunity Engine** → **Run workflow** → **Run workflow**.
5. Wait ~1 minute and tap the completed run.
6. Scroll down to **Summary** to read your daily report directly on your phone (uses very little mobile data!).
7. Optionally scroll to **Artifacts** to download the full `opportunities.json`, `daily_report.md`, `summary.txt`, and `data/automaton.db` snapshot (kept for 90 days).

> **Important GitHub rule:** For **public** repositories, GitHub disables scheduled (`cron`) workflows after **60 days with no repository activity**. If scans stop arriving, open **Actions** → select the workflow → tap **Enable workflow**.

> **Privacy rule:** This repository is **public**. Never upload passwords, M-Pesa PINs, IDs, OTPs, personal earnings logs, or private messages to GitHub. Keep personal experiment tracking on your phone (Option B below).

### Option B — Local Experiment & Earnings Tracking on Android (Termux)

If you want to track personal experiments, internet/data spend, and verified earnings privately on your phone:

1. Install **Termux** from F-Droid (recommended free source; do not use outdated Play Store builds).
2. Inside Termux, install Python and Git (free, ~100–150 MB data once):
   ```bash
   pkg update && pkg install python git
   ```
3. Clone this repository:
   ```bash
   git clone https://github.com/wolferphilemon-web/Automaton-opportunity-hunter.git
   cd Automaton-opportunity-hunter
   ```
4. Verify everything works offline (no extra `pip install` needed — zero third-party packages!):
   ```bash
   python3 -m unittest discover -s tests -v
   ```
5. Run a scan and view the compact mobile summary:
   ```bash
   python3 -m automaton scan
   ```
   *(Pass `--db` or `--out` before the subcommand if using custom paths, e.g. `python3 -m automaton --db my.db status`.)*
6. Track a real experiment (strict KSh 0 upfront cost, internet/data tracked separately):
   ```bash
   python3 -m automaton experiment-add \
     --title "Remote support application #1" \
     --hypothesis "Entry-level global support roles respond within 7 days" \
     --source remoteok \
     --category customer_support \
     --status active \
     --data-cost 50
   ```
7. Update the outcome once you have real evidence:
   ```bash
   python3 -m automaton experiment-update \
     --id 1 \
     --status succeeded \
     --hours 2.5 \
     --earnings 1500 \
     --evidence "Payment confirmation ref #XYZ123"
   ```
   *(To record a failed attempt: `--status failed --earnings 0 --notes "No reply after 14 days"`.)*
8. Check what AUTOMATON has learned about your strategies:
   ```bash
   python3 -m automaton strategies
   python3 -m automaton status
   python3 -m automaton report   # offline, regenerates output/ using zero data
   ```

Your local `data/automaton.db` and `output/` are listed in `.gitignore`, so they won't accidentally be committed to the public repository.

---

## Project Structure

```text
automaton/
  config.py      # Budget constraints (KSh 0), timeouts, default sources
  models.py      # Dataclasses & status/verdict constants
  sanitize.py    # HTML parser, URL canonicalizer, Markdown escaper
  sources.py     # HTTPS Remote OK & Arbeitnow adapters with retry/backoff
  evaluator.py   # Multi-dimensional Kenya-aware, negation-aware scorer
  storage.py     # Portable single-file SQLite history & experiment ledger
  learning.py    # Strategy stats: SCALE / CONTINUE / PAUSE_REVIEW / DISCONTINUE
  reporter.py    # Markdown, JSON, and compact Android text summaries
  cli.py         # CLI commands: scan, status, strategies, report, experiment-*
tests/           # 26 stdlib unittest checks (zero external dependencies)
.github/workflows/
  automaton.yml  # v1.0 test + scheduled scan + cache + Job Summary
  hunt.yml       # Preserved v0.5 workflow (currently disabled_inactivity)
  hunt-v06.yml   # Preserved v0.6 manual workflow
```

---

## Safety Rules

- Never pay an application, registration, training, verification, or equipment fee.
- Never share OTPs, passwords, PINs, ID copies, or banking/M-Pesa logins.
- Never receive and forward money or packages (money-mule / reshipping scam).
- Verify employer identity, domain, and Kenya payout rail (Wise, Payoneer, Deel, bank wire, M-Pesa) before committing time.
- Remember that **zero warning flags is not proof of legitimacy**.

---

## Known Limitations

- Currently polls two verified public job feeds (`Remote OK` and `Arbeitnow`), not the entire internet.
- Arbeitnow has strong European/German location bias; most listings will accurately be filtered out as ineligible for Kenya.
- Live HTTP calls could not be verified inside an offline audit sandbox — trigger `.github/workflows/automaton.yml` via **Actions → Run workflow** to verify live feed output and tune scoring thresholds further from real listings.
- GitHub Actions cache entries expire if unused for 7 days; scheduled twice-daily runs keep it warm, and every run also uploads a 90-day artifact copy of `data/automaton.db`.
