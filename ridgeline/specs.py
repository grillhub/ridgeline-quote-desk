"""Turns a description into comparable specs.

The same parser reads catalogue descriptions and customer wording. Two items
can only match when no spec conflicts, which is what stops near-identical text
such as 6204 / 6205 from being treated as the same product.
"""

import re
from dataclasses import dataclass, field
from fractions import Fraction

from rapidfuzz import fuzz

NUM = r"\d+[ -]\d+/\d+|\d+/\d+|\d+(?:\.\d+)?"
INCH = r"(?:\"|”|''|\s*in\b\.?|\s*inch(?:es)?\b)"

# First match wins, so narrower kinds come first.
KINDS = [
    ("pillow_block", r"pillow block"),
    ("flange_bearing", r"flange bearing"),
    ("sprocket", r"\bsprocket"),
    ("sheave", r"\bsheave|\bpulley"),
    ("bearing", r"\bbearings?\b|\bbrgs?\b|\b6\d{3}[- ]?(?:2rs|zz)\b"),
    ("sanding_belt", r"sanding belt"),
    ("v_belt", r"\bv[- ]?belts?\b|\b(?:[ab]-?|[45]l)\d{2}\b.*\bbelts?\b|\bbelts?\b.*\b(?:[ab]-?|[45]l)\d{2}\b"),
    ("chain", r"\bchains?\b|connecting link"),
    ("hose_clamp", r"hose clamp"),
    ("nut", r"\bhex nuts?\b"),
    ("washer", r"\bwashers?\b"),
    ("bolt", r"\bbolts?\b|cap screws?"),
    ("jic_fitting", r"\bjic\b"),
    ("push_fitting", r"push[- ](?:to[- ]connect|in)\b"),
    ("tubing", r"\btubing\b"),
    ("hydraulic_filter", r"(?:hyd|return).*\belements?\b|return filter"),
    ("air_filter", r"(?:pleated|air).*\bfilters?\b|\bfilters?\b.*\bmerv\b"),
    ("motor", r"\bmotors?\b"),
    ("ball_valve", r"ball valves?"),
    ("check_valve", r"check valves?"),
    ("solenoid_valve", r"solenoid"),
    ("cut_glove", r"(?:cut[- ]resistant|\ba\d\b).*\bgloves?\b|\bgloves?\b.*(?:cut[- ]resistant|\ba\d\b)"),
    ("disposable_glove", r"(?:nitrile|disposable).*\bgloves?\b|\bgloves?\b.*(?:nitrile|disposable)"),
    ("grease", r"\bgrease\b"),
    ("gear_oil", r"gear oil"),
    ("hydraulic_oil", r"\bhyd(?:raulic)?\.? (?:oil|fluid)|\baw ?-?\d{2}\b"),
    ("flange_gasket", r"\bgaskets?\b"),
    ("o_ring", r"\bo-?\s?rings?\b"),
]
# Wording to look for in free-form remarks, where most other words mean nothing.
QUALIFIERS = {name: re.compile(rx, re.IGNORECASE) for name, rx in {
    "stainless": r"stainless|\bss\b|\b30[24]\b|\b316\b", "bronze": r"\bbronze\b", "PVC": r"\bc?pvc\b",
    "carbon steel": r"\bcarbon\b", "cast iron": r"cast iron", "galvanized": r"\bgalv", "nylon": r"\bnylon\b",
    "PTFE": r"\bptfe\b|\bteflon\b", "graphite": r"\bgraphite\b|spiral[- ]wound", "metric": r"\bmetric\b|\bm\d{1,2}\b",
    "double": r"\b(?:double|duplex|2)[- ](?:strand|row)\b|\bduplex\b", "cogged": r"\bcogged\b",
    "reduced port": r"(?:reduced|standard) port", "left hand": r"\bleft[- ]hand", "female": r"\bfemale\b|\bfnpt\b",
    "high temperature": r"\bhi(?:gh)?[- ]temp", "C3 clearance": r"\bc3\b", "explosion proof": r"explosion",
}.items()}


def unverified_qualifiers(request, description):
    return [name for name, rx in QUALIFIERS.items() if rx.search(request) and not rx.search(description)]


# If the customer leaves one of these out, a person has to confirm it: the
# product list is only a sample, so "the only one we list" is not proof.
ESSENTIAL = {
    "jic_fitting": {"dash", "npt", "shape"}, "push_fitting": {"size", "npt", "shape"},
    "o_ring": {"material"}, "hydraulic_oil": {"gallons"}, "gear_oil": {"gallons"},
    "hydraulic_filter": {"micron", "media", "length"}, "ball_valve": {"size", "material"},
    "flange_gasket": {"size", "pressure_class"}, "motor": {"hp", "rpm", "phase", "enclosure"},
    "bolt": {"diameter", "length", "grade"}, "bearing": {"series", "seal"},
}

# Trade shorthand -> the catalogue word it stands for.
SYNONYMS = {
    "brg": "bearing", "brgs": "bearing", "ss": "stainless", "bolt": "screw", "bolts": "screw",
    "fp": "full", "thk": "thick", "gr": "grade", "master": "connecting", "nbr": "buna", "class": "lb",
    "ph": "phase", "vbelt": "belt", "vbelts": "belt", "fluid": "oil", "degree": "deg", "degrees": "deg",
    "large": "size", "medium": "size", "small": "size", "xl": "size", "single": "phase", "three": "phase",
    "poly": "polyurethane",
}
_NOISE = set("""a an and the for with of or to in inch inches x by per as is it we our please need needs quote
    qty quantity ea each pc pcs box boxes bx case cases cs pack packs pk pair pairs pr pail pails roll rolls
    new item part no type size style""".split())
_REFERENCE_WORDS = set("same above previous prior line ditto but except spec specs".split())


def wording(text, reference=False):
    """(words, numbers) of a request that a matching product has to account for."""
    low = text.lower()
    numbers = {number(m) for m in re.findall(NUM, low)}
    words = {w for w in re.findall(r"[a-z]{2,}", low)} - _NOISE
    return (words - _REFERENCE_WORDS if reference else words), numbers


def unexplained(words, numbers, description):
    """Request words and numbers the product description does not account for."""
    have, have_numbers = set(re.findall(r"[a-z]+", description.lower())), wording(description)[1]

    def known(word):
        word = SYNONYMS.get(word, word)
        return any(word == h or (len(word) >= 3 and h.startswith(word)) or
                   (len(word) >= 4 and fuzz.ratio(word, h) >= 85) for h in have)

    return sorted(w for w in words if not known(w)) + [str(n) for n in sorted(numbers - have_numbers)]


_KINDS = [(name, re.compile(rx, re.IGNORECASE)) for name, rx in KINDS]


@dataclass
class Specs:
    kind: str = None
    values: dict = field(default_factory=dict)
    inferred: set = field(default_factory=set)   # read from loose wording
    multiple: bool = False                       # the text seems to name several items

    def conflicts(self, other):
        return sorted(k for k in self.values.keys() & other.values.keys()
                      if self.values[k] != other.values[k])

    def merged_with(self, changes):
        """These specs with `changes` on top ("same as above but 1/2 in")."""
        return Specs(changes.kind or self.kind, {**self.values, **changes.values},
                     self.inferred | changes.inferred, self.multiple or changes.multiple)


def number(text):
    parts = re.split(r"[ -]", text.strip())
    return sum(Fraction(p) for p in parts)


def kind_of(text):
    return next((name for name, rx in _KINDS if rx.search(text)), None)


def _pack_size(text):
    m = re.search(r"\b(?:box|bx|case|cs|pack|pk)\s+of\s+(\d+)\b", text, re.IGNORECASE)
    return int(m.group(1)) if m else None


def parse_specs(text, kind=None):
    text = re.sub(r"\s+", " ", text)
    low = text.lower()
    spec = Specs(kind_of(text) or kind)
    v = spec.values

    def first(key, pattern, convert=lambda s: s):
        found = list(dict.fromkeys(convert(m) for m in re.findall(pattern, low)))
        if found:
            v[key] = found[0]
            if len(found) > 1:
                spec.multiple = True

    def one(key, pattern, convert=lambda s: s):
        m = re.search(pattern, low)
        if m:
            v[key] = convert(m.group(1))

    def nominal_size(source):
        m = (re.search(rf"(?<![\d/x-])({NUM}){INCH}", source)
             or re.search(r"(?<![\d/x-])(\d+[ -]\d+/\d+|\d+/\d+)(?![\d/])", source))
        if m:
            v["size"] = number(m.group(1))

    def shape():
        for name, rx in (("elbow 45", r"\b45\b"), ("elbow", r"\belbows?\b|\b90\b"), ("tee", r"\btees?\b"), ("straight", r"\bstraight\b")):
            if re.search(rx, low):
                v["shape"] = name
                return

    k = spec.kind
    if k == "bearing":
        first("series", r"\b(6\d{3})(?=\b|2rs|zz)")
        if re.search(r"2rs", low):
            v["seal"] = "2RS"
        elif re.search(r"zz|\d-?2z\b|\bshielded\b", low):
            v["seal"] = "ZZ"
        elif re.search(r"\bsealed\b", low):
            v["seal"] = "2RS"
            spec.inferred.add("seal")
        if re.search(r"2rs", low) and re.search(r"zz|shielded", low):
            spec.multiple = True
    elif k == "v_belt":
        first("belt", r"\b([ab]x?-?\d{2,3})\b", lambda s: s.replace("-", ""))
        first("light_duty_code", r"\b([45]l\d{2,3})\b")          # A42 is also sold as 4L44
    elif k == "chain":
        first("chain", r"#\s?(\d{2,3})\b")
        v["form"] = "link" if "link" in low else "chain"
    elif k == "bolt":
        m = re.search(rf"(?<![\d/])(\d+/\d+|\d+)(?:-(\d+))?\s*x\s*({NUM})", low)
        if m:
            v["diameter"], v["length"] = number(m.group(1)), number(m.group(3))
            if m.group(2):
                v["thread"] = int(m.group(2))
        first("grade", r"\bgr(?:ade)?\.?\s*(\d)\b")
        if re.search(r"stainless|\bss\b", low):
            v["material"] = "stainless"
        elif "zinc" in low:
            v["material"] = "zinc"
    elif k in ("nut", "washer"):
        nominal_size(low)
        first("grade", r"\bgr(?:ade)?\.?\s*(\d)\b")
    elif k == "jic_fitting":
        one("dash", r"(?:jic\s*)?-\s?(\d{2})\b", int)
        m = re.search(rf"({NUM})(?:{INCH})?\s*npt", low)
        if m:
            v["npt"] = number(m.group(1))
        shape()
        if "stainless" in low:
            v["material"] = "stainless"
        elif "steel" in low:
            v["material"] = "steel"
    elif k in ("push_fitting", "tubing"):
        nominal_size(low)
        one("npt", rf"({NUM})(?:{INCH})?\s*npt", number)
        shape()
    elif k == "hydraulic_filter":
        first("micron", r"(\d+)\s*(?:micron|um\b|µm)", int)
        if "cellulose" in low:
            v["media"] = "cellulose"
        elif re.search(r"glass", low):
            v["media"] = "glass"
        one("length", r"(\d+(?:\.\d+)?)\s*(?:in\b|\")\s*(?:length|long)", Fraction)
    elif k == "air_filter":
        first("dimensions", r"\b(\d+\s?x\s?\d+\s?x\s?\d+)\b", lambda s: s.replace(" ", ""))
        first("merv", r"merv\s*-?(\d+)", int)
    elif k == "motor":
        first("hp", r"(\d+(?:\.\d+)?)\s*-?\s*hp\b", Fraction)
        first("rpm", r"(\d{3,4})\s*rpm", int)
        one("phase", r"(\d|single|three)[- ]?(?:phase|ph\b)",
            lambda s: {"single": 1, "three": 3}.get(s) or int(s))
        for enclosure in ("tefc", "odp", "tenv"):
            if enclosure in low:
                v["enclosure"] = enclosure
    elif k in ("ball_valve", "check_valve"):
        nominal_size(low)
        if re.search(r"stainless|\bss\b|\b316\b|\b304\b", low):
            v["material"] = "stainless"
            one("alloy", r"\b(304|316)\b")
        elif "brass" in low:
            v["material"] = "brass"
        if re.search(r"full port|\bfp\b", low):
            v["port"] = "full"
    elif k in ("cut_glove", "disposable_glove"):
        sizes = set(re.findall(r"\b(XXL|XL|S|M|L)\b", text) or
                    [s.upper() for s in re.findall(r"\bsize\s+(xxl|xl|s|m|l)\b", low)])
        words = {"small": "S", "medium": "M", "large": "L"}
        if sizes:
            v["glove_size"] = sorted(sizes)[0]
            spec.multiple = len(sizes) > 1
        elif re.search(r"x-large|extra large", low):
            v["glove_size"] = "XL"
        else:
            one("glove_size", r"\b(small|medium|large)\b", words.get)
        one("cut_level", r"\b(a\d)\b")
        one("mil", r"(\d+)\s*mil\b", int)
    elif k == "grease":
        if re.search(r"food[- ]grade|\bh1\b", low):
            v["type"] = "food-grade"
        elif "lithium" in low:
            v["type"] = "lithium"
        one("nlgi", r"(?:nlgi\s*#?|#)\s?(\d)\b", int)
        one("ounces", r"(\d+)\s*oz\b", int)
    elif k == "hydraulic_oil":
        first("viscosity", r"\b(?:aw|iso)\s?-?(\d+)\b", int)
        one("gallons", r"(\d+)\s*gal", int)
    elif k == "gear_oil":
        first("viscosity", r"\biso\s?(?:vg\s?)?(\d+)\b", int)
        one("gallons", r"(\d+)\s*gal", int)
    elif k == "flange_gasket":
        thick = re.search(rf"({NUM})(?:{INCH})?\s*(?:thk|thick)", low)
        if thick:
            v["thickness"] = number(thick.group(1))
            low = low.replace(thick.group(0), " ")
        one("pressure_class", r"\b(\d{3})\s*(?:#|lb)", int)
        nominal_size(low)
    elif k == "o_ring":
        found = re.findall(r"(?:as568-?|(?<![\w/])-?)(\d{3})\b", low)
        if found:
            v["dash"] = found[0]
            spec.multiple = len(set(found)) > 1
        if re.search(r"buna|nitrile|\bnbr\b", low):
            v["material"] = "buna"
        elif re.search(r"viton|\bfkm\b", low):
            v["material"] = "viton"
        elif re.search(r"epdm|silicone", low):
            v["material"] = "other"

    pack = _pack_size(low)
    if pack:
        v["pack_size"] = pack
    return spec
