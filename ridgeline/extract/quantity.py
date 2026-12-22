"""Quantities and units in free text."""

import re

UNITS = {
    "EA": "ea each pc pcs piece pieces unit units",
    "BX": "bx box boxes", "CS": "cs case cases", "PR": "pr pair pairs prs",
    "PK": "pk pack packs pkg pkgs", "PAIL": "pail pails", "RL": "rl roll rolls",
    "FT": "ft feet foot", "DZ": "dz doz dozen",
}
_LOOKUP = {word: code for code, words in UNITS.items() for word in words.split()}
_WORDS = "|".join(sorted((w for w in _LOOKUP if _LOOKUP[w] != "FT"), key=len, reverse=True))
_N = r"(\d[\d,]*(?:\.\d+)?)"
_U = rf"(?:\s*({_WORDS})\b\.?)"
_MEASURE = r"(?:hp|in|inch|inches|mm|cm|gal|gallon|oz|ft|feet|foot|micron|phase|ph|rpm|lb|lbs|ton|mil|v|vac|way|bolt)\b"

_EXPLICIT = [
    re.compile(rf"(?:[-,–]\s*)?\b(?:qty|quantity)\b\s*[:.=]?\s*{_N}{_U}?", re.I),
    re.compile(rf"^{_N}{_U}(?:\s+of\b)?", re.I),                       # 20 ea ...
    re.compile(rf"(?:,\s*|\s[-–:]\s+){_N}{_U}?\s*$", re.I),            # ..., 2 boxes / ... - 300
    re.compile(rf"\s{_N}{_U}\s*$", re.I),                              # ... 2 boxes
]
_TIMES = re.compile(rf"(?:^|(?<=\s))x\s?{_N}{_U}?\s*$", re.I)          # ... x 3
_LEADING_TIMES = re.compile(rf"^{_N}\s*x\s+(?=[A-Za-z])", re.I)       # 3 x ...
_VAGUE = re.compile(rf"(?:[-,–]\s*)?\b(?:a few|a couple(?: of)?|some|several)\b{_U}?", re.I)
_LEADING = re.compile(rf"^{_N}\s+(?!{_MEASURE})(?=[A-Za-z#])", re.I)   # 10 A42 v-belts
_DIMENSION = re.compile(r"(?:^|\s)(?:\d+/\d+(?:-\d+)?|\d{1,3}(?:\.\d+)?)(?:\"|in)?\s*$", re.I)
_SERIES = re.compile(r"6\d{3}$")


def normalize_unit(text):
    """Return (unit code, recognised)."""
    word = (text or "").strip().strip(".").lower()
    if not word:
        return None, True
    return (_LOOKUP[word], True) if word in _LOOKUP else (word.upper(), False)


def to_number(text):
    if re.search(r",(?!\d{3}(?:\D|$))", text):
        return None
    value = float(text.replace(",", ""))
    return int(value) if value.is_integer() else value


def parse_quantity(text):
    """Return (quantity, unit, remaining text, flags). Never guesses."""
    found, rest = [], text.strip()

    def take(match):
        nonlocal rest
        found.append((to_number(match.group(1)), _LOOKUP.get((match.group(2) or "").lower())
                      if match.re.groups > 1 else None))
        rest = (rest[:match.start()] + " " + rest[match.end():]).strip(" ,-–")

    for pattern in _EXPLICIT:
        m = pattern.search(rest)
        if m:
            take(m)
    m = _TIMES.search(rest)
    # "3/8 x 2" is a size, not two of something.
    if m and not _DIMENSION.search(rest[:m.start()]):
        take(m)
    m = _LEADING_TIMES.search(rest)
    if m:
        take(m)

    if not found:
        m = _VAGUE.search(rest)
        if m:
            unit = _LOOKUP.get((m.group(1) or "").lower())
            rest = (rest[:m.start()] + " " + rest[m.end():]).strip(" ,-–")
            return None, unit, rest, ["quantity_vague"]
        m = _LEADING.search(rest)
        if m and not _SERIES.match(m.group(1)):
            take(m)
    if not found:
        return None, None, rest, ["quantity_missing"]

    values = {q for q, _ in found}
    units = {u for _, u in found if u}
    if len(values) > 1 or len(units) > 1:
        return None, None, rest, ["quantity_ambiguous"]
    value = values.pop()
    unit = units.pop() if units else None
    if value is None or value <= 0:
        return None, unit, rest, ["quantity_invalid"]
    return value, unit, rest, []
