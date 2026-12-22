"""PDF, Excel and image RFQs."""

import re
from datetime import datetime

import openpyxl
import pdfplumber
from rapidfuzz import fuzz

from ..schemas import RawLine, RawRfq
from .email_text import read_items
from .quantity import normalize_unit, to_number

# Columns are found by meaning, not position, so a reordered layout still works.
COLUMNS = {
    "line": ["line", "line no", "ln", "no", "#"],
    "part": ["supplier part #", "part #", "part number", "part no", "item #", "item number", "item no", "sku", "mfr part", "catalog #"],
    "description": ["description", "desc", "item description", "product", "material"],
    "quantity": ["qty", "quantity", "order qty", "qty required"],
    "unit": ["uom", "unit", "units", "u/m", "unit of measure"],
    "notes": ["notes", "note", "comments", "remarks"],
}


def _clean(value):
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def map_header(row):
    """Return {column name: index} if the row is a table header, else None."""
    mapping = {}
    for index, cell in enumerate(row):
        label = _clean(cell).lower().rstrip(".:")
        if not label or len(label) > 30:
            continue
        name, score = max(((n, max(fuzz.ratio(label, s) for s in names)) for n, names in COLUMNS.items()),
                          key=lambda pair: pair[1])
        if score >= 85 and name not in mapping:
            mapping[name] = index
    return mapping if "quantity" in mapping and ({"part", "description"} & mapping.keys()) else None


def _table_line(row, columns):
    """One table row -> (RawLine or None, plain text of the row)."""
    get = lambda name: _clean(row[columns[name]]) if name in columns and columns[name] < len(row) else ""
    plain = " ".join(filter(None, map(_clean, row)))
    part, description, quantity = get("part"), get("description"), get("quantity")
    if not plain or not (part or quantity):
        return None, plain
    flags, value = [], None
    if not quantity:
        flags.append("quantity_missing")
    else:
        m = re.fullmatch(r"(\d[\d,]*(?:\.\d+)?)", quantity)
        value = to_number(m.group(1)) if m else None
        if not value:
            value = None
            flags.append("quantity_invalid")
    unit, known = normalize_unit(get("unit"))
    if not known:
        flags.append("unit_unrecognized")
    if not part and not description:
        flags.append("unparsed_line")
    return RawLine(as_written=" ".join(filter(None, (part, description))) or plain, text=description,
                   part_number=part or None, quantity=value, unit=unit, remark=get("notes"), flags=flags), plain


def read_table(rows):
    """Return (lines, non-item rows) or None when the rows hold no item table."""
    columns, lines, other = None, [], []
    for row in rows:
        header = map_header(row)
        if header:
            columns = header
        elif columns:
            line, plain = _table_line(row, columns)
            if line:
                lines.append(line)
            elif plain:
                other.append(plain)
    return (lines, other) if columns else None


def _us_date(text):
    m = re.search(r"\bDate:?\s*(\d{1,2}/\d{1,2}/\d{4})", text, re.I)
    try:
        return datetime.strptime(m.group(1), "%m/%d/%Y").date() if m else None
    except ValueError:
        return None


def extract_pdf(path, catalog):
    lines, other, text, columns_seen = [], [], [], False
    with pdfplumber.open(path) as pdf:
        header = None
        for page in pdf.pages:
            tables = page.find_tables()
            text.append(page.extract_text() or "")
            bottom = 0
            for table in tables:
                rows = table.extract()
                # A table continued on the next page may not repeat its header.
                if rows and not any(map_header(r) for r in rows) and header and len(rows[0]) == len(header):
                    rows = [header, *rows]
                parsed = read_table(rows)
                if parsed:
                    columns_seen = True
                    header = next(r for r in rows if map_header(r))
                    lines += parsed[0]
                    other += parsed[1]
                    bottom = max(bottom, table.bbox[3])
            if bottom and bottom < page.height:
                below = page.crop((0, bottom, page.width, page.height)).extract_text() or ""
                other += [x.strip() for x in below.splitlines() if x.strip()]
    full = "\n".join(text)
    if not columns_seen:                       # no usable table: read it as plain text
        lines, other, _ = read_items(full.splitlines(), catalog.part_pattern)
    return RawRfq(rfq_id=path.stem, identity_text=full, rfq_date=_us_date(full), lines=lines, non_item_rows=other)


def extract_excel(path, catalog):
    lines, other, text = [], [], []
    workbook = openpyxl.load_workbook(path, data_only=True)
    try:
        for sheet in workbook.worksheets:
            rows = [list(r) for r in sheet.iter_rows(values_only=True)]
            text += [" ".join(filter(None, map(_clean, r))) for r in rows]
            parsed = read_table(rows)
            if parsed:
                lines += parsed[0]
                other += parsed[1]
    finally:
        workbook.close()
    full = "\n".join(filter(None, text))
    return RawRfq(rfq_id=path.stem, identity_text=full, rfq_date=_us_date(full), lines=lines, non_item_rows=other)


def extract_image(path, catalog):
    """Stub: images are not read. Production would use OCR or a vision model."""
    return RawRfq(rfq_id=path.stem, lines=[RawLine(
        as_written="entire RFQ", flags=["stub"],
        notes=["Photo source: needs OCR or a vision model. Nothing was read from the image; "
               "a specialist must enter this RFQ by hand."])])
