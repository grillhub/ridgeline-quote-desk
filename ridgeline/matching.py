"""Matches one extracted line to a Ridgeline product.

Order: exact Ridgeline number, cross-reference, description. A part number is
returned only when exactly one product fits; otherwise the candidates go in the
note for the reviewer.
"""

import re
from dataclasses import dataclass, field
from datetime import date

from rapidfuzz import fuzz

from . import config
from .loaders import part_key
from .specs import ESSENTIAL, Specs, parse_specs, unexplained, unverified_qualifiers, wording

_HISTORY = re.compile(r"\b(?:same|as)\b.*\b(?:last|previous|prior)\s+(?:order|time|po)\b|\bthe usual\b|\bas usual\b|\busual\s+(?:order|stuff)\b", re.I)
_SAME_AS = re.compile(r"\bsame\b.*\b(?:as\s+(?:above|previous|prior)|(?:as\s+)?line\s*#?\s*(\d+))|\bditto\b", re.I)
_LINE_REF = re.compile(r"\bline\s*#?\s*(\d+)", re.I)
# Packaging units that are the product itself, e.g. a pail sold as EA.
_CONTAINER_WORDS = {"PAIL": "pail", "RL": "roll", "PK": "pack", "CS": "case", "BX": "box"}
_STOP = {"the", "and", "for", "with", "of", "in", "a", "x", "or", "to", "per", "if", "available"}


@dataclass
class Match:
    part_number: str = None
    method: str = None
    confidence: float = 0.0
    flags: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def flag(self, name, note=None):
        if name not in self.flags:
            self.flags.append(name)
        if note:
            self.notes.append(note)


def _label(product):
    return f"{product.part_number} ({product.description})"


class Matcher:
    def __init__(self, catalog):
        self.catalog = catalog
        # Product types with specs to compare; the rest can only match on wording.
        self.comparable = {s.kind for s in catalog.specs.values() if s.kind and s.values}

    # --- public -----------------------------------------------------------

    def match_all(self, lines, as_of=None):
        """Match in order, because a line may refer to an earlier one."""
        as_of = as_of or date.today()
        specs, wordings, results = [], [], []
        for index, line in enumerate(lines):
            result = Match()
            spec, target = self._line_specs(index, line, specs, result)
            words, numbers = wording(line.text, reference=target is not None)
            if target is not None:
                words |= wordings[target][0]      # "same as above" keeps that line's wording
            specs.append(spec)
            wordings.append((words, numbers))
            self._match(line, spec, result, as_of)
            self._check_wording(line, spec, words, numbers, result)
            results.append(result)
        return results

    # --- specs and context ------------------------------------------------

    def _line_specs(self, index, line, specs, result):
        """Return (specs, index of the line it refers to or None)."""
        own = parse_specs(line.text)
        # A notes column can hold specs too (1/16 thk, cs of 12), but only fill gaps.
        extra = parse_specs(line.remark, kind=own.kind) if line.remark and own.kind else Specs()
        clash = own.conflicts(extra)
        if clash:
            result.flag("spec_conflict", f"The line and its note disagree on {', '.join(clash)}")
        own.values = {**extra.values, **own.values}

        reference = _SAME_AS.search(line.text)
        if not reference:
            return own, None
        targets = {int(n) - 1 for n in _LINE_REF.findall(f"{line.text} {line.remark}")}
        if re.search(r"above|previous|prior|ditto", reference.group(0), re.I):
            targets.add(index - 1)
        target = targets.pop() if len(targets) == 1 else -1
        if not 0 <= target < index or not specs[target].kind:
            result.flag("context_unresolved", "Refers to another line that could not be identified")
            return Specs(), None
        base = specs[target]
        changes = parse_specs(line.text, kind=base.kind)
        changes.values = {**extra.values, **changes.values}
        result.flag("resolved_from_context", f"Read as line {target + 1} with the stated changes")
        merged = base.merged_with(changes)
        merged.inferred.add("context")
        return merged, target

    # --- matching ---------------------------------------------------------

    def _match(self, line, spec, result, as_of):
        if {"stub", "extraction_failed"} & set(line.flags):
            return
        if spec.multiple or "multiple_items" in line.flags:
            result.flag("multiple_items", "The line seems to name more than one item")
            return
        if "context_unresolved" in result.flags or "spec_conflict" in result.flags:
            result.flag("no_match")
            return
        if line.part_number:
            if re.fullmatch(r"RL\d{6}", part_key(line.part_number)):
                self._exact(line, spec, result)
                return
            rows = self.catalog.xref.get(part_key(line.part_number))
            if rows:
                self._cross_reference(line, spec, rows, result, as_of)
                return
            result.flag("cross_reference_missing", f"{line.part_number} is not in the cross-reference sheet")
        if _HISTORY.search(line.text):
            result.flag("needs_order_history", "Refers to an earlier order; order history is not available here")
            self._suggest(line, spec, result)
            return
        if not line.text:
            result.flag("no_match", "No description to match on")
            return
        self._description(line, spec, result)

    def _check_wording(self, line, spec, words, numbers, result):
        """Whatever the customer wrote must be accounted for by the product."""
        if not result.part_number:
            return
        description = self.catalog.products[result.part_number].description
        missing = unexplained(words, numbers, description) + unverified_qualifiers(line.remark, description)
        # A remark can change the request ("cancel this one"), so a person reads any we can't explain.
        remark = re.sub(r"\bif available\b", " ", _LINE_REF.sub(" ", line.remark), flags=re.I)
        if remark and unexplained(*wording(remark, reference=True), description):
            result.flag("customer_note")
        target = self.catalog.specs[result.part_number]
        if result.method == "description":
            essential = sorted(ESSENTIAL.get(target.kind, set()) & target.values.keys() - spec.values.keys())
            if essential:
                result.flag("essential_spec_unstated", f"Confirm with the customer: {', '.join(essential)}")
        if missing:
            result.flag("spec_unverified", f"Product description does not mention: {', '.join(missing)}")
            result.confidence = max(0.0, result.confidence - config.UNVERIFIED_SPEC * len(missing))

    def _exact(self, line, spec, result):
        number = part_key(line.part_number)
        if number not in self.catalog.products:
            result.flag("part_number_not_found", f"{number} is not in the product list")
            result.flag("no_match")
            return
        self._accept(number, "ridgeline_part_number", config.BASE_EXACT, spec, result)

    def _cross_reference(self, line, spec, rows, result, as_of):
        targets = list(dict.fromkeys(r.ridgeline_part_number for r in rows))
        if len(targets) > 1:
            # Two mappings: only a description that names the product type can decide.
            fitting = [t for t in targets if t in self.catalog.products and spec.kind
                       and self.catalog.specs[t].kind == spec.kind
                       and not spec.conflicts(self.catalog.specs[t])]
            result.flag("ambiguous_cross_reference",
                        f"{line.part_number} maps to {', '.join(targets)} in the cross-reference sheet")
            if len(fitting) != 1:
                result.flag("no_match")
                return
            rows = [r for r in rows if r.ridgeline_part_number == fitting[0]]
        row = rows[0]
        product = self.catalog.products.get(row.ridgeline_part_number)
        if not product:
            result.flag("part_number_not_found",
                        f"Cross-reference points to {row.ridgeline_part_number}, which is not in the product list")
            result.flag("no_match")
            return

        target = self.catalog.specs[product.part_number]
        confirmed = bool(spec.kind and spec.kind == target.kind and spec.values.keys() & target.values.keys())
        confidence = config.BASE_CROSS_REFERENCE
        if row.last_verified is None or (as_of - row.last_verified).days > config.XREF_STALE_DAYS:
            when = f"last verified {row.last_verified}" if row.last_verified else "never verified"
            result.flag("cross_reference_stale", f"Cross-reference row {when}")
            confidence -= config.STALE_XREF if confirmed else config.UNCONFIRMED_STALE_XREF
        self._apply_row_note(row.notes, spec, target, result)
        self._accept(product.part_number, "cross_reference", confidence, spec, result)

    @staticmethod
    def _apply_row_note(note, spec, target, result):
        if not note:
            return
        check = re.fullmatch(r"check (\w+)", note.strip(), re.I)
        if check:
            key = check.group(1).lower()
            if key in spec.values and spec.values[key] == target.values.get(key):
                result.notes.append(f'Cross-reference note "{note}": confirmed by the request')
                return
        flag = "close_substitute" if "sub" in note.lower() else "cross_reference_note"
        result.flag(flag, f'Cross-reference note: "{note}"')

    def _accept(self, number, method, confidence, spec, result):
        """Final checks shared by both part-number routes."""
        original = self.catalog.products[number]
        target = self.catalog.specs[number]
        clash = spec.conflicts(target) if spec.kind == target.kind else []
        if spec.kind and target.kind and spec.kind != target.kind:
            clash = ["product type"]
        if clash:
            result.flag("spec_conflict", f"Part number leads to {_label(original)}, "
                                         f"but the request differs on {', '.join(clash)}")
            result.flag("no_match")
            return
        product, replaced = self.catalog.resolve_active(number)
        if replaced and product is None:
            result.flag("discontinued", f"{_label(original)} is discontinued with no active replacement")
            result.flag("no_match")
            return
        if replaced:
            new = self.catalog.specs[product.part_number]
            differs = target.conflicts(new) + spec.conflicts(new)
            if differs or new.kind != target.kind:
                result.flag("spec_conflict", f"Replacement {_label(product)} differs from {_label(original)}")
                result.flag("no_match")
                return
            result.flag("discontinued_replaced",
                        f"{number} is discontinued; {_label(product)} replaces it. Confirm with the customer")
            confidence = min(confidence, 0.80)
        result.part_number, result.method, result.confidence = product.part_number, method, confidence

    # --- description fallback ---------------------------------------------

    def _candidates(self, line, spec):
        """Active products of the same kind with no conflicting spec."""
        found = [p for p in self.catalog.products.values()
                 if p.status == "active" and self.catalog.specs[p.part_number].kind == spec.kind
                 and not spec.conflicts(self.catalog.specs[p.part_number])]
        # The unit only separates otherwise equal products (grease by case or single).
        if len(found) > 1 and line.unit:
            same_unit = [p for p in found if p.unit == line.unit]
            found = same_unit or found
        return found

    def _suggest(self, line, spec, result):
        if spec.kind:
            found = self._candidates(line, spec)
            if 0 < len(found) <= 5:
                result.notes.append("Possible: " + "; ".join(map(_label, found)))

    def _description(self, line, spec, result):
        if spec.kind not in self.comparable:
            self._fuzzy(line, spec, result)
            return
        found = self._candidates(line, spec)
        if not found:
            result.flag("no_match", "No product fits every stated spec")
            return
        if not spec.values or len(found) > 1:
            ranked = sorted(found, key=lambda p: -fuzz.token_set_ratio(line.text.lower(), p.description.lower()))
            more = f" and {len(ranked) - 5} more" if len(ranked) > 5 else ""
            result.flag("ambiguous_match", "Not specific enough. Possible: " + "; ".join(map(_label, ranked[:5])) + more)
            result.flag("no_match")
            return

        product = found[0]
        target = self.catalog.specs[product.part_number]
        unstated = sorted(target.values.keys() - spec.values.keys() - {"pack_size", "light_duty_code"})
        unverified = sorted(spec.values.keys() - target.values.keys())
        confidence = (config.BASE_DESCRIPTION
                      + config.MAX_LEXICAL_BONUS * fuzz.token_set_ratio(line.text.lower(), product.description.lower()) / 100
                      - config.UNSTATED_SPEC * len(unstated)
                      - config.UNVERIFIED_SPEC * len(unverified)
                      - (config.INFERRED if spec.inferred else 0)
                      - (config.UNMAPPED_PART if "cross_reference_missing" in result.flags else 0))
        if unstated:
            result.flag("spec_unstated", f"Not stated by the customer: {', '.join(unstated)}")
        if unverified:
            result.flag("spec_unverified", f"Catalogue does not confirm: {', '.join(unverified)}")
        if spec.inferred - {"context"}:
            result.flag("spec_inferred", f"Read from loose wording: {', '.join(sorted(spec.inferred - {'context'}))}")
        result.part_number, result.method = product.part_number, "description"
        result.confidence = max(0.0, confidence)

    def _fuzzy(self, line, spec, result):
        """Text similarity, for products without spec rules. Capped below the review threshold."""
        words = [w for w in re.findall(r"[a-z0-9/.#-]*[a-z0-9]", line.text.lower()) if w not in _STOP]
        numbers = {w for w in words if re.search(r"\d", w)}
        scored = []
        for product in self.catalog.products.values():
            if product.status != "active" or self.catalog.specs[product.part_number].kind != spec.kind:
                continue
            have = re.findall(r"[a-z0-9/.#-]*[a-z0-9]", product.description.lower())
            if not words or not numbers <= set(have):
                continue
            hits = [max(fuzz.ratio(w, h) for h in have) for w in words]
            coverage = sum(h >= config.FUZZY_TOKEN_RATIO for h in hits) / len(words)
            if coverage >= config.FUZZY_MIN_COVERAGE and len(words) >= 2:
                scored.append((sum(hits) / len(hits) / 100 * coverage, product))
        scored.sort(key=lambda pair: -pair[0])
        if not scored:
            result.flag("no_match", "Nothing similar in the product list")
        elif len(scored) > 1 and scored[0][0] - scored[1][0] < config.FUZZY_MIN_MARGIN:
            result.flag("ambiguous_match", "Several products fit: " + "; ".join(_label(p) for _, p in scored[:5]))
            result.flag("no_match")
        else:
            score, product = scored[0]
            result.flag("text_similarity_only", "Matched on wording only")
            result.part_number, result.method = product.part_number, "description"
            result.confidence = min(config.FUZZY_MAX_CONFIDENCE, score)

    # --- units ------------------------------------------------------------

    def check_unit(self, line, result):
        """Validate the unit against the product. Returns the unit to report."""
        if isinstance(line.quantity, float) and line.unit != "FT":
            result.flag("quantity_fractional", f"{line.quantity} is not a whole number of units")
        if not result.part_number:
            return line.unit
        product = self.catalog.products[result.part_number]
        pack = self.catalog.specs[result.part_number].values.get("pack_size")
        sold = f"{product.unit}" + (f" of {pack}" if pack else "")
        if line.unit is None:
            if line.quantity is None:
                return None
            if product.unit == "EA" or result.method == "ridgeline_part_number":
                result.flag("unit_assumed", f"No unit given; assumed the selling unit ({sold})")
                return product.unit
            result.flag("pack_quantity_ambiguous", self._pack_note(line.quantity, sold, pack))
            return None
        if line.unit == product.unit:
            return line.unit
        word = _CONTAINER_WORDS.get(line.unit)
        if product.unit == "EA" and word and re.search(rf"\b{word}\b", product.description, re.I):
            # One pail is one EA of a product sold by the pail: report the selling unit.
            result.flag("unit_normalized", f"{line.unit} converted to the selling unit {product.unit}")
            return product.unit
        if line.unit == "EA" and pack:
            result.flag("pack_quantity_ambiguous", self._pack_note(line.quantity, sold, pack))
        else:
            result.flag("unit_mismatch", f"Requested in {line.unit}, sold by {sold}")
        return line.unit

    @staticmethod
    def _pack_note(quantity, sold, pack):
        note = f"Sold by {sold}; confirm whether {quantity} means pieces or packs"
        if pack and quantity:
            whole = quantity % pack == 0
            note += f" ({quantity} pieces = {quantity // pack if whole else round(quantity / pack, 2)} packs)"
        return note
