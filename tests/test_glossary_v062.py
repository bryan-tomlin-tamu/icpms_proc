"""v0.6.2 unit tests for structured glossary dataset and offline UI rendering."""

from __future__ import annotations

import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from icpms_proc import (
    GLOSSARY_CATEGORIES,
    GLOSSARY_ENTRIES,
    __version__,
    get_glossary_by_category,
    search_glossary,
)


class TestGlossaryV062(unittest.TestCase):
    def test_version_is_062(self) -> None:
        self.assertEqual(__version__, "0.6.2")

    def test_entries_complete_and_unique(self) -> None:
        self.assertGreaterEqual(len(GLOSSARY_ENTRIES), 60)
        seen_codes: set[str] = set()
        seen_terms: set[str] = set()
        valid_cats = set(GLOSSARY_CATEGORIES)
        for entry in GLOSSARY_ENTRIES:
            self.assertTrue(entry.code.strip(), f"Empty code in {entry}")
            self.assertTrue(entry.term.strip(), f"Empty term in {entry}")
            self.assertTrue(entry.definition.strip(), f"Empty definition in {entry}")
            self.assertIn(entry.category, valid_cats, f"Invalid category: {entry.category}")
            self.assertNotIn(entry.code.lower(), seen_codes, f"Duplicate code: {entry.code}")
            self.assertNotIn(entry.term.lower(), seen_terms, f"Duplicate term: {entry.term}")
            seen_codes.add(entry.code.lower())
            seen_terms.add(entry.term.lower())

        grouped = get_glossary_by_category()
        self.assertEqual(set(grouped.keys()), valid_cats)
        self.assertEqual(sum(len(v) for v in grouped.values()), len(GLOSSARY_ENTRIES))

    def test_search_glossary_filtering(self) -> None:
        res_blank = search_glossary("BLANK_CPS_CHECK")
        self.assertEqual(len(res_blank), 1)
        self.assertEqual(res_blank[0].code, "BLANK_CPS_CHECK")

        res_ked = search_glossary("KED", category="Instrument & Acquisition Terms")
        self.assertTrue(any(e.code == "KED" for e in res_ked))
        self.assertTrue(all(e.category == "Instrument & Acquisition Terms" for e in res_ked))

    def test_offline_jinja2_render_glossary_and_nav(self) -> None:
        tmpl_dir = Path(__file__).resolve().parents[1] / "icpms_proc" / "web" / "templates"
        env = Environment(loader=FileSystemLoader(str(tmpl_dir)))
        env.globals["url_for"] = lambda endpoint, **kw: f"/{endpoint}"
        env.globals["get_flashed_messages"] = lambda with_categories=False: []

        tmpl = env.get_template("glossary.html")
        html = tmpl.render(
            grouped=get_glossary_by_category(),
            total_count=len(GLOSSARY_ENTRIES),
        )
        # Main nav link present from base.html
        self.assertIn("/icpms.glossary_view", html)
        self.assertIn(">Glossary<", html)
        # Zero external CDN dependencies
        self.assertNotIn("https://", html)
        self.assertNotIn("http://", html)
        # Required key terms present
        for key in (
            "BLANK_CPS_CHECK",
            "EXPECTED_LOW_LEVEL_RSD",
            "35-Rule",
            "KED",
            "u_c",
            "default_unverified",
            "UNIT_OVERRIDE",
        ):
            self.assertIn(key, html)
        # Expanded uncertainty symbol `U` present in its code tag
        self.assertIn("<code>U</code>", html)


if __name__ == "__main__":
    unittest.main()
