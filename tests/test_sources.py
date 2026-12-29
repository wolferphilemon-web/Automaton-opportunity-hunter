import unittest
import urllib.error

from automaton.config import SourceConfig
from automaton.sources import (
    deduplicate_opportunities,
    fetch_all_sources,
    fetch_json,
    normalize_arbeitnow,
    normalize_remoteok,
)


class SourcesTests(unittest.TestCase):
    def test_normalize_remoteok_extracts_salary_range_and_skips_notice(self) -> None:
        source = SourceConfig("remoteok", "Remote OK", "https://remoteok.com/api", "remoteok")
        raw = [
            {"legal": "API terms notice — not a job"},
            {
                "id": 101,
                "position": "Junior Support Agent",
                "company": "Acme Global",
                "url": "https://remoteok.com/remote-jobs/101?utm_source=rss",
                "location": "Worldwide",
                "salary_min": 24000,
                "salary_max": 36000,
                "date": "2026-12-20T10:00:00+00:00",
                "description": "<p>Help users &amp; answer tickets.</p><script>bad()</script>",
                "tags": ["Support", "support", "remote"],
            },
            {
                "id": 102,
                "position": "Malicious Link Job",
                "url": "javascript:alert(1)",
            },
        ]
        rows = normalize_remoteok(source, raw)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.canonical_url, "https://remoteok.com/remote-jobs/101")
        self.assertEqual(row.salary_min, 24000.0)
        self.assertEqual(row.salary_max, 36000.0)
        self.assertEqual(row.salary_text, "USD 24,000 - 36,000")
        self.assertEqual(row.description, "Help users & answer tickets.")
        self.assertEqual(row.tags, ["support", "remote"])
        self.assertTrue(row.remote_flag)

    def test_normalize_arbeitnow_handles_epoch_and_remote_flag(self) -> None:
        source = SourceConfig("arbeitnow", "Arbeitnow", "https://www.arbeitnow.com/api/job-board-api", "arbeitnow")
        raw = {
            "data": [
                {
                    "slug": "support-berlin",
                    "title": "Customer Support Specialist",
                    "company_name": "Berlin GmbH",
                    "url": "https://www.arbeitnow.com/jobs/support-berlin/",
                    "location": "Berlin, Germany",
                    "remote": False,
                    "created_at": 1766188800,
                    "description": "<div>German language support.</div>",
                    "tags": ["Customer Service"],
                }
            ]
        }
        rows = normalize_arbeitnow(source, raw)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].canonical_url, "https://www.arbeitnow.com/jobs/support-berlin")
        self.assertFalse(rows[0].remote_flag)
        self.assertTrue(rows[0].published.startswith("2025-12-20"))

    def test_deduplicate_keeps_richer_copy(self) -> None:
        source = SourceConfig("remoteok", "Remote OK", "https://remoteok.com/api", "remoteok")
        thin = normalize_remoteok(source, [{
            "id": 1, "position": "VA", "url": "https://example.com/job/1?utm_source=a",
            "description": "Short",
        }])[0]
        rich = normalize_remoteok(source, [{
            "id": 1, "position": "VA", "url": "https://example.com/job/1/",
            "salary_min": 18000, "salary_max": 24000,
            "description": "Full detailed description with requirements.",
        }])[0]
        deduped = deduplicate_opportunities([thin, rich])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0].salary_text, "USD 18,000 - 24,000")

    def test_fetch_json_rejects_non_https_source(self) -> None:
        with self.assertRaises(ValueError):
            fetch_json("http://example.com/api")

    def test_fetch_all_sources_handles_partial_failure(self) -> None:
        sources = (
            SourceConfig("good", "Good", "https://example.com/good", "remoteok"),
            SourceConfig("bad", "Bad", "https://example.com/bad", "arbeitnow"),
        )

        def fake_fetch(url: str):
            if "bad" in url:
                raise urllib.error.URLError("DNS error")
            return [{
                "id": 5, "position": "Data Entry Assistant", "url": "https://example.com/5",
                "company": "Good Co", "description": "Remote worldwide entry level role.",
            }]

        items, statuses = fetch_all_sources(sources, fetcher=fake_fetch, delay_seconds=0)
        self.assertEqual(len(items), 1)
        self.assertTrue(statuses[0].ok)
        self.assertFalse(statuses[1].ok)
        self.assertEqual(statuses[1].error_type, "URLError")


if __name__ == "__main__":
    unittest.main()
