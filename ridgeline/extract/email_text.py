"""Email text: single messages, forwarded threads and informal lists."""

import re
from dataclasses import dataclass, field
from email.utils import parseaddr, parsedate_to_datetime

from ..schemas import RawLine, RawRfq
from ..specs import kind_of
from .quantity import parse_quantity

_SEPARATOR = re.compile(r"^\s*-{2,}.*\b(?:forwarded|original) message\b.*-{2,}\s*$|^On .+ wrote:\s*$", re.I)
_HEADER = re.compile(r"^(From|To|Cc|Date|Sent|Subject):\s*(.*)$", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•–]|\d{1,2}[.)])\s+")
_GREETING = re.compile(r"^(?:hi|hello|hey|dear|good (?:morning|afternoon))\b[^\d]{0,40}$", re.I)
_SIGN_OFF = re.compile(r"^(?:thanks|thank you|thx|regards|best|best regards|cheers|sincerely)\b[^\d]{0,30}$|^sent from my\b", re.I)
_REQUEST_WORD = re.compile(r"\b(?:also|need|add|include|please|quote|p\.?s)\b", re.I)
_BRACKETS = re.compile(r"\(([^()]*[A-Za-z]{2}[^()]*)\)")


@dataclass
class Message:
    headers: dict = field(default_factory=dict)
    body: list = field(default_factory=list)

    @property
    def sender(self):
        return parseaddr(self.headers.get("from", ""))


def split_messages(text):
    """Newest message first, as mail clients write threads."""
    messages, in_headers = [Message()], True
    for raw in text.splitlines():
        line = re.sub(r"^(?:>\s?)+", "", raw).rstrip()
        if _SEPARATOR.match(line):
            messages.append(Message())
            in_headers = True
            continue
        header = _HEADER.match(line) if in_headers else None
        if header:
            messages[-1].headers[header.group(1).lower()] = header.group(2)
        elif in_headers and not line.strip():
            in_headers = not messages[-1].headers
        else:
            in_headers = False
            messages[-1].body.append(line)
    return messages


def parse_item(text, part_pattern):
    """One free-text request line -> RawLine."""
    remarks = _BRACKETS.findall(text)
    main = re.sub(r"\s+", " ", _BRACKETS.sub(" ", text)).strip()
    parts = list(dict.fromkeys(m.group(0) for m in part_pattern.finditer(main)))
    flags = ["multiple_items"] if len(parts) > 1 else []
    # Hide the part number so its digits cannot be read as a quantity.
    masked = main
    for part in parts:
        masked = masked.replace(part, "PARTNO")
    quantity, unit, rest, q_flags = parse_quantity(masked)
    rest = re.sub(r"\s+", " ", rest.replace("PARTNO", " ")).strip(" ,-–")
    return RawLine(as_written=text, text=rest, part_number=parts[0] if len(parts) == 1 else None,
                   quantity=quantity, unit=unit, remark="; ".join(remarks), flags=flags + q_flags)


def read_items(body, part_pattern):
    """Return (items, other lines, had_bullets)."""
    items, other, signed_off = [], [], False
    has_bullets = any(_BULLET.match(x) for x in body)
    joined = []
    for raw in body:                                   # an indented line continues the bullet above
        if joined and _BULLET.match(joined[-1]) and re.match(r"\s+\S", raw) and not _BULLET.match(raw):
            joined[-1] = f"{joined[-1].rstrip()} {raw.strip()}"
        else:
            joined.append(raw)
    for raw in joined:
        line = raw.strip()
        if not line or _GREETING.match(line):
            continue
        if _SIGN_OFF.match(line):
            signed_off = True
            continue
        bullet = bool(_BULLET.match(raw))
        text = _BULLET.sub("", raw).strip()
        has_part = bool(part_pattern.search(text))
        if bullet:
            item = parse_item(text, part_pattern)
            if not has_part and not kind_of(text) and item.quantity is None:
                item.flags.append("unparsed_line")
            items.append(item)
        elif has_bullets and not has_part and kind_of(text) and re.search(r"\d", text) \
                and (not signed_off or _REQUEST_WORD.search(text)):
            item = parse_item(text, part_pattern)      # looks like a request outside the list
            item.flags.append("possible_item")
            items.append(item)
        elif signed_off and not has_part:
            continue                                   # signature block
        elif text.endswith((":", "?")):
            other.append(text)
        else:
            item = parse_item(text, part_pattern)
            sure_quantity = item.quantity is not None or "quantity_vague" in item.flags
            if has_part or (sure_quantity and (kind_of(text) or not has_bullets)) \
                    or (kind_of(text) and not has_bullets):
                items.append(item)
            else:
                other.append(text)
    return items, other, has_bullets


# --- Revisions made in replies -------------------------------------------------

_VALUE = r"(\d+(?:[./]\d+)?)\s*(hp|in|inch|micron|rpm|\")?"
_REPLACE = re.compile(rf"\b(?:make|change)\s+(?:the\s+)?(?P<item>[a-z][a-z -]*?)\s+(?:to\s+)?{_VALUE},?\s+(?:not|instead of)\s+(?:a\s+|the\s+)?{_VALUE}", re.I)
_SET_QTY = re.compile(r"\b(?:bump|change|increase|raise|reduce|lower|drop|make|update)\s+(?:the\s+)?(?P<item>[a-z][a-z -]*?)\s+(?:qty\s+|quantity\s+)?(?:up\s+|down\s+)?to\s+(\d[\d,]*)(?!\s*(?:[\"/\d]|\.\d|hp\b|in\b|inch|micron|rpm))", re.I)
_REMOVE = re.compile(r"\b(?:remove|cancel|delete|skip|scratch|drop)\s+(?:the\s+)?(?P<item>[a-z][a-z -]*?)(?=[,.!]|\s*$)", re.I)
_ADD = re.compile(r"\b(?:also add|add)\s+(?P<item>\d.*)$", re.I)
_KEEP = re.compile(r"\b(?:fine|ok|okay|good|unchanged|as is|correct)\b", re.I)
_VERBS = r"(?:make|change|bump|increase|raise|reduce|lower|drop|update|remove|cancel|delete|skip|scratch|add|swap|replace)\b"
# One sentence can hold several changes: "make X 5 not 3 and bump Y to 40".
_CLAUSES = re.compile(rf"(?<=[.!?;])\s+|,?\s+(?:and|also|then)\s+(?={_VERBS})|,\s+(?={_VERBS})", re.I)
_CHANGE_WORD = re.compile(r"\b(?:make|change|bump|increase|raise|reduce|lower|drop|remove|cancel|delete|skip|scratch|add|swap|replace|switch|instead|not|need|only)\b", re.I)


def _stems(text):
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in re.findall(r"[a-z]{3,}", text.lower())}


def _targets(phrase, lines):
    wanted = _stems(phrase) - {"the", "and", "qty", "quantity"}
    return [x for x in lines if wanted and wanted <= _stems(x.as_written)]


def _mark(line, flag, note):
    if flag not in line.flags:
        line.flags.append(flag)
    line.notes.append(note)


def apply_revisions(message, lines, part_pattern):
    """Apply one newer message to the list. Anything unclear is flagged, not applied."""
    who = message.sender[0] or message.sender[1] or "a later message"
    body = " ".join(x.strip() for x in message.body if x.strip() and not _SIGN_OFF.match(x.strip()))
    for sentence in filter(None, (s.strip() for s in _CLAUSES.split(body))):
        quote = f'{who}: "{sentence.rstrip(".")}"'
        replace, set_qty = _REPLACE.search(sentence), _SET_QTY.search(sentence)
        remove, add = _REMOVE.search(sentence), _ADD.search(sentence)
        if replace:
            _, new, new_unit, old, old_unit = replace.groups()
            targets = _targets(replace.group("item"), lines)
            if len(targets) == 1 and _replace_value(targets[0], new, new_unit, old, old_unit):
                _mark(targets[0], "revised_in_thread", f"Changed {old} to {new} per {quote}")
                continue
        elif set_qty:
            targets = _targets(set_qty.group("item"), lines)
            value = int(set_qty.group(2).replace(",", ""))
            if len(targets) == 1 and value > 0:
                old = targets[0].quantity
                targets[0].quantity = value
                targets[0].flags = [f for f in targets[0].flags if not f.startswith("quantity_")]
                _mark(targets[0], "revised_in_thread", f"Quantity changed from {old} to {value} per {quote}")
                continue
        elif add:
            item = parse_item(add.group("item").rstrip(".!"), part_pattern)
            _mark(item, "added_in_thread", f"Added per {quote}")
            lines.append(item)
            continue
        elif remove:
            targets = _targets(remove.group("item"), lines)
            if len(targets) == 1:
                _mark(targets[0], "removal_requested", f"Removal requested by {quote}")
                continue
        elif _KEEP.search(sentence) and not _CHANGE_WORD.search(sentence):
            continue
        # Not understood: flag the lines it may affect, so nothing is lost silently.
        words = _stems(sentence)
        affected = [x for x in lines if kind_words(x) & words]
        if not affected and (kind_of(sentence) or part_pattern.search(sentence)):
            item = parse_item(sentence.rstrip(".!"), part_pattern)
            _mark(item, "added_in_thread", f"Possible new item in {quote}")
            lines.append(item)
        elif replace or set_qty or remove or affected:
            for line in affected or lines:
                _mark(line, "revision_unclear", f"Check this change, not applied: {quote}")


def kind_words(line):
    """Words that name the item, e.g. motor, gasket."""
    generic = {"grade", "food", "phase", "flange", "qty", "case", "box", "size", "the", "and", "for", "with"}
    return _stems(line.text) - generic


def _replace_value(line, new, new_unit, old, old_unit):
    unit = new_unit or old_unit
    if unit:
        pattern = re.compile(rf"(?<![\d/.]){re.escape(old)}(\s*){re.escape(unit)}(?!\w)", re.I)
        if len(pattern.findall(line.text)) != 1:
            return False
        line.text = pattern.sub(lambda m: f"{new}{m.group(1)}{unit}", line.text)
        return True
    if line.quantity is not None and str(line.quantity) == old and new.isdigit() and int(new) > 0:
        line.quantity = int(new)
        return True
    return False


# --- Entry point ---------------------------------------------------------------

def extract_email(path, catalog):
    messages = split_messages(path.read_text(encoding="utf-8-sig", errors="replace"))
    read = [read_items(m.body, catalog.part_pattern) for m in messages]
    # The base list is the newest bulleted one. Without bullets, use the oldest
    # message with items, because replies tend to comment on it. Newer ones revise it.
    with_items = [i for i, (items, _, _) in enumerate(read) if items]
    base = next((i for i in with_items if read[i][2]), with_items[-1] if with_items else None)
    lines, other = [], []
    if base is not None:
        lines, other = read[base][0], read[base][1]
        for message in reversed(messages[:base]):
            apply_revisions(message, lines, catalog.part_pattern)
        other = [x for i in range(base) for x in read[i][1]] + other
        for i in with_items:
            if i > base:                       # a re-sent list may be partial
                for line in lines:
                    _mark(line, "revision_unclear", f"An earlier message lists {len(read[i][0])} item(s); "
                                                    "check that nothing is missing")

    top = messages[0]
    address = top.sender[1]
    try:
        rfq_date = parsedate_to_datetime(top.headers.get("date", "")).date()
    except (TypeError, ValueError):
        rfq_date = None
    return RawRfq(rfq_id=path.stem, rfq_date=rfq_date,
                  identity_text="\n".join([top.sender[0], *top.body]),
                  sender_domain=address.rsplit("@", 1)[-1] if "@" in address else None,
                  lines=lines, non_item_rows=other)
