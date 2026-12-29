import unittest

from automaton.sanitize import (
    canonicalize_url,
    clean_html,
    extract_domain,
    md_escape,
    md_link,
)


class SanitizeTests(unittest.TestCase):
    def test_clean_html_strips_scripts_styles_comments_and_entities(self) -> None:
        raw = (
            "<p>Hello &amp;   world</p>"
            "<script>alert(1)</script>"
            "<style>.x{color:red}</style>"
            "<!-- secret comment -->"
            "<div>&lt;script&gt;evil()&lt;/script&gt;Next\n  line</div>"
        )
        cleaned = clean_html(raw)
        self.assertEqual(cleaned, "Hello & world Next line")
        self.assertNotIn("alert", cleaned)
        self.assertNotIn("color:red", cleaned)
        self.assertNotIn("secret comment", cleaned)
        self.assertNotIn("evil", cleaned)

    def test_canonicalize_url_strips_tracking_and_normalizes(self) -> None:
        url = "HTTPS://Example.COM/jobs/123/?utm_source=feed&fbclid=abc&role=support#top"
        self.assertEqual(canonicalize_url(url), "https://example.com/jobs/123?role=support")

    def test_canonicalize_url_rejects_unsafe_schemes_and_userinfo(self) -> None:
        for bad in (
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "ftp://example.com/file",
            "https://user:pass@example.com/job",
            "not a url",
            "",
        ):
            self.assertIsNone(canonicalize_url(bad), f"Expected None for {bad!r}")

    def test_extract_domain(self) -> None:
        self.assertEqual(extract_domain("https://WWW.Example.ORG/careers"), "www.example.org")
        self.assertEqual(extract_domain("javascript:void(0)"), "")

    def test_md_escape_and_safe_link(self) -> None:
        evil_title = "# Fake [link](https://evil.test)\n<img src=x>"
        escaped = md_escape(evil_title)
        self.assertNotIn("\n", escaped)
        self.assertTrue(escaped.startswith("\\#"))
        self.assertIn("\\[link\\]", escaped)
        self.assertIn("\\<img", escaped)
        self.assertNotIn("javascript:", md_link("Click", "javascript:alert(1)"))
        self.assertEqual(
            md_link("Open", "https://example.com/job_(1)"),
            "[Open](https://example.com/job_%281%29)",
        )


if __name__ == "__main__":
    unittest.main()
