"""The methods page's benchmark numbers come from the case file, not from a report.

The page quoted counts from an audit report that disagreed with the repository
(12, 12 with two unrunnable, 10). It now quotes numbers derived by
scripts/benchmark_ranking_counts.py from app/data/benchmark_ranking_cases.json,
and this test is what keeps the page and the file from drifting apart.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "app" / "static" / "methods.html"
SCRIPT = ROOT / "scripts" / "benchmark_ranking_counts.py"


def _counts() -> dict:
    spec = importlib.util.spec_from_file_location("benchmark_ranking_counts", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    import json

    cases = json.loads((ROOT / "app" / "data" / "benchmark_ranking_cases.json").read_text())
    return module.counts(cases)


WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve"}


def _says(page: str, number: int, rest: str) -> bool:
    """The page may write a count as a digit or as a word; both are the same claim."""

    lowered = page.lower()
    return f"{number} {rest}" in lowered or f"{WORDS.get(number, str(number))} {rest}" in lowered


def test_the_page_quotes_the_counts_the_file_derives() -> None:
    counts = _counts()
    page = re.sub(r"<[^>]+>", " ", PAGE.read_text())
    page = re.sub(r"\s+", " ", page)
    assert _says(page, counts["cases"], "documented cases")
    assert _says(page, counts["ran"], "ran with a usable window")
    exits = counts["published_wallet_at_exit_hop"]
    ran = counts["ran"]
    forms = [
        f"{a} of the {b} landed the published wallet at the exit hop"
        for a in (str(exits), WORDS.get(exits, str(exits)))
        for b in (str(ran), WORDS.get(ran, str(ran)))
    ]
    assert any(form in page.lower() for form in forms), forms
    assert _says(page, counts["could_not_run"], "could not run")


def test_every_case_is_in_the_table_with_its_own_row() -> None:
    import json

    cases = json.loads((ROOT / "app" / "data" / "benchmark_ranking_cases.json").read_text())
    page = PAGE.read_text()
    for case in cases["cases"]:
        assert f"<td>{case['id']}</td>" in page, f"{case['id']} has no row on the methods page"


def test_the_named_cases_are_the_ones_the_file_names() -> None:
    counts = _counts()
    page = PAGE.read_text()
    for case_id in counts["at_exit_hop_ids"]:
        assert case_id in page
    for case_id in counts["not_found_ids"]:
        assert case_id in page
