"""Runs RFQ files through extraction, matching and review rules."""

import json
import os
from pathlib import Path

from . import config
from .extract import EXTRACTORS
from .loaders import find_customer, load_catalog, load_customers
from .matching import Matcher
from .schemas import DraftLine, DraftRfq, RawLine, RawRfq


def review_needed(part_number, quantity, confidence, flags, threshold):
    """The one review rule, shared by the pipeline and the threshold analysis."""
    return (part_number is None or quantity is None or confidence < threshold
            or bool(config.REVIEW_FLAGS & set(flags)))


class Pipeline:
    def __init__(self, threshold=config.REVIEW_THRESHOLD, catalog=None, customers=None):
        if not 0 <= threshold <= 1:
            raise ValueError("threshold must be between 0 and 1")
        self.threshold = threshold
        self.catalog = catalog or load_catalog()
        self.customers = customers if customers is not None else load_customers()
        self.matcher = Matcher(self.catalog)

    def extract(self, path):
        """Never raises: a file that cannot be read becomes one flagged line."""
        path = Path(path)
        extractor = EXTRACTORS.get(path.suffix.lower())
        if extractor is None:
            return self._failed(path, f"Unsupported file type {path.suffix or '(none)'}")
        try:
            raw = extractor(path, self.catalog)
        except Exception as exc:  # one bad file must not stop the rest
            return self._failed(path, f"Could not read the file: {type(exc).__name__}: {exc}")
        if not raw.lines:
            failed = self._failed(path, "No line items found")
            return raw.model_copy(update={"lines": failed.lines})
        return raw

    @staticmethod
    def _failed(path, reason):
        return RawRfq(rfq_id=path.stem, lines=[
            RawLine(as_written="entire RFQ", flags=["extraction_failed"], notes=[reason])])

    def draft(self, raw):
        customer = find_customer(self.customers, raw.identity_text, raw.sender_domain)
        whole_file = any({"stub", "extraction_failed"} & set(x.flags) for x in raw.lines)
        lines = []
        for number, (line, match) in enumerate(
                zip(raw.lines, self.matcher.match_all(raw.lines, raw.rfq_date)), 1):
            unit = self.matcher.check_unit(line, match)
            flags = list(dict.fromkeys(line.flags + match.flags))
            notes = line.notes + match.notes
            if line.remark:
                notes.append(f"Customer note: {line.remark}")
            if customer is None and not whole_file:
                flags.append("customer_unresolved")
            confidence = round(match.confidence, 2)
            review = review_needed(match.part_number, line.quantity, confidence, flags, self.threshold)
            lines.append(DraftLine(
                line=number, as_written=line.as_written, quantity=line.quantity, unit=unit,
                ridgeline_part_number=match.part_number, match_method=match.method,
                confidence=confidence, needs_review=review, flags=flags,
                note=". ".join(n.rstrip(".") for n in notes) or None))
        return DraftRfq(rfq_id=raw.rfq_id, customer_id=customer.customer_id if customer else None,
                        customer_name=customer.name if customer else None,
                        lines=lines, non_item_rows=raw.non_item_rows)

    def process(self, path):
        return self.draft(self.extract(path))


def write_draft(draft, output_dir=config.OUTPUT_DIR):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"{draft.rfq_id}.json"
    partial = target.with_suffix(".json.tmp")
    partial.write_text(json.dumps(draft.model_dump(), indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8", newline="\n")
    os.replace(partial, target)
    return target
