"""Paths, thresholds and scoring constants."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RFQ_DIR = ROOT / "rfqs"
OUTPUT_DIR = ROOT / "outputs"
PRODUCTS_CSV = ROOT / "products.csv"
CROSS_REFERENCE_CSV = ROOT / "cross_reference.csv"
CUSTOMERS_CSV = ROOT / "customers.csv"

# Lines below this confidence go to human review (override with --threshold).
REVIEW_THRESHOLD = 0.85

# Starting confidence per match method. These are judgement values, not
# probabilities; they need calibrating against labelled RFQs.
BASE_EXACT = 0.99
BASE_CROSS_REFERENCE = 0.97
BASE_DESCRIPTION = 0.92
MAX_LEXICAL_BONUS = 0.03

# Penalties
UNSTATED_SPEC = 0.02        # the product has a spec the customer did not mention
UNVERIFIED_SPEC = 0.10      # the customer asked for a spec the catalogue does not show
INFERRED = 0.04             # a spec came from context or loose wording
UNMAPPED_PART = 0.08        # competitor number unknown, so only the description supports the match
STALE_XREF = 0.04           # cross-reference row old or never verified
UNCONFIRMED_STALE_XREF = 0.15  # ...and no description to check it against
XREF_STALE_DAYS = 730

# Generic text matching, for products with no spec rules. Always reviewed.
FUZZY_MIN_COVERAGE = 0.75
FUZZY_TOKEN_RATIO = 85
FUZZY_MIN_MARGIN = 0.05
FUZZY_MAX_CONFIDENCE = 0.80

# Any of these flags sends the line to review whatever its confidence.
REVIEW_FLAGS = frozenset({
    "stub", "extraction_failed", "unparsed_line", "multiple_items", "no_match",
    "customer_unresolved", "needs_order_history", "context_unresolved",
    "quantity_missing", "quantity_vague", "quantity_ambiguous", "quantity_invalid",
    "quantity_fractional", "customer_note", "possible_item",
    "unit_mismatch", "unit_unrecognized", "pack_quantity_ambiguous",
    "spec_conflict", "spec_unverified", "essential_spec_unstated", "ambiguous_match", "ambiguous_cross_reference",
    "cross_reference_note", "close_substitute", "part_number_not_found",
    "discontinued", "discontinued_replaced",
    "revised_in_thread", "revision_unclear", "removal_requested", "added_in_thread",
})
