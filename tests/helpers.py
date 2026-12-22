"""Shared fixtures. Test inputs are invented; the answer key is never used."""

import tempfile
from datetime import date
from pathlib import Path

from ridgeline.extract.email_text import extract_email, parse_item
from ridgeline.loaders import load_catalog
from ridgeline.matching import Matcher
from ridgeline.pipeline import Pipeline

CATALOG = load_catalog()
AS_OF = date(2026, 10, 1)


def match(*texts):
    """Match free-text request lines; returns [(RawLine, Match, unit)]."""
    lines = [parse_item(t, CATALOG.part_pattern) for t in texts]
    matcher = Matcher(CATALOG)
    return [(x, m, matcher.check_unit(x, m)) for x, m in zip(lines, matcher.match_all(lines, AS_OF))]


def email(text, name="test.txt"):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / name
        path.write_text(text, encoding="utf-8")
        return extract_email(path, CATALOG)


def draft(raw):
    return Pipeline(catalog=CATALOG).draft(raw)
