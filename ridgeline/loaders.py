"""Reference data: products, cross-reference and customers."""

import csv
import re
from collections import defaultdict
from datetime import datetime

from . import config
from .schemas import CrossReference, Customer, Product
from .specs import parse_specs


def _rows(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            yield {k: (v or "").strip() for k, v in row.items() if k}


def parse_date(text):
    """ISO as supplied, or day-first as Excel re-saves it. Anything else counts as never verified."""
    for pattern in ("%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            pass
    return None


def part_key(value):
    """Compare part numbers without regard to case, spaces or dashes."""
    return re.sub(r"[^A-Z0-9]", "", value.upper())


class Catalog:
    def __init__(self, products, cross_references):
        self.products = {p.part_number: p for p in products}
        self.specs = {p.part_number: parse_specs(p.description) for p in products}
        self.xref = defaultdict(list)
        for row in cross_references:
            self.xref[part_key(row.competitor_part_number)].append(row)
        # Part-number shapes come from the data, so a new competitor needs no code change.
        prefixes = {re.match(r"[A-Za-z]+", r.competitor_part_number).group(0).upper()
                    for r in cross_references if re.match(r"[A-Za-z]+", r.competitor_part_number)}
        alternatives = "|".join(sorted(map(re.escape, prefixes), key=len, reverse=True))
        competitor = rf"|(?:{alternatives})-?(?=[A-Z0-9-]*\d)[A-Z0-9]+(?:-[A-Z0-9]+)*" if prefixes else ""
        self.part_pattern = re.compile(rf"\b(?:RL[- ]?\d{{6}}{competitor})\b", re.IGNORECASE)

    def resolve_active(self, part_number):
        """Follow replaced_by links. Returns (active product or None, was_replaced)."""
        seen, current = set(), self.products.get(part_number)
        while current and current.status == "discontinued":
            if current.part_number in seen or not current.replaced_by:
                return None, True
            seen.add(current.part_number)
            current = self.products.get(current.replaced_by)
        return current, bool(seen)


def load_catalog(products_csv=config.PRODUCTS_CSV, xref_csv=config.CROSS_REFERENCE_CSV):
    products = [
        Product(part_number=r["part_number"], description=r["description"], category=r["category"],
                unit=r["unit"], status=r["status"], replaced_by=r["replaced_by"] or None)
        for r in _rows(products_csv)
    ]
    xrefs = [
        CrossReference(
            competitor=r["competitor"], competitor_part_number=r["competitor_part_number"],
            ridgeline_part_number=r["ridgeline_part_number"], notes=r["notes"],
            last_verified=parse_date(r["last_verified"]))
        for r in _rows(xref_csv)
    ]
    return Catalog(products, xrefs)


def load_customers(path=config.CUSTOMERS_CSV):
    return [Customer(customer_id=r["customer_id"], name=r["name"]) for r in _rows(path)]


_SUFFIXES = {"co", "inc", "llc", "ltd", "corp", "company"}


def _words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def find_customer(customers, identity_text, sender_domain=None):
    """Return the one customer supported by the document, or None if unsure."""
    haystack = f" {' '.join(_words(identity_text))} "
    by_name, by_domain = set(), set()
    domain = re.sub(r"[^a-z0-9]", "", (sender_domain or "").lower().split(".")[0])
    for customer in customers:
        words = [w for w in _words(customer.name) if w not in _SUFFIXES]
        if f" {' '.join(words)} " in haystack:
            by_name.add(customer.customer_id)
        if len(domain) >= 6 and "".join(words).startswith(domain):
            by_domain.add(customer.customer_id)
    found = by_name | by_domain
    if len(found) != 1:
        return None
    return next(c for c in customers if c.customer_id in found)
