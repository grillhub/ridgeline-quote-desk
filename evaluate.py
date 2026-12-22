"""Score outputs/ against the answer keys and write evaluation/results.json.

    python evaluate.py [--output FILE]

This is the only file allowed to read answer_key/. It scores the draft files
that main.py wrote; nothing here feeds back into the pipeline.

Definitions, over all labelled lines:
  extraction accuracy  lines read with the right quantity AND unit
                       / (expected lines + extra lines)
  quantity accuracy    right quantity / expected lines (a missing line is wrong)
  unit accuracy        right unit / expected lines (a missing line is wrong)
  match precision      right part numbers / all part numbers proposed
  match recall         right part numbers / lines whose key has a part number
  review rate          lines sent to review / draft lines
  escaped              wrong part number proposed and NOT sent to review
A part number proposed where the key has none, or on an extra line, is wrong.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from rapidfuzz import fuzz

from ridgeline import config
from ridgeline.pipeline import review_needed
from ridgeline.report import relative, table
from ridgeline.schemas import DraftRfq

ANSWER_KEY_DIR = config.ROOT / "answer_key"
RESULTS_FILE = config.ROOT / "evaluation" / "results.json"
LABELLED = ("rfq_01_email", "rfq_02_clearwater", "rfq_03_tricounty")
THRESHOLDS = (0.70, 0.75, 0.80, 0.85, 0.90, 0.95)
MIN_SIMILARITY = 60      # below this, two lines are not the same request


def similarity(a, b):
    clean = lambda s: " ".join(re.findall(r"[a-z0-9/]+", s.lower()))
    return fuzz.token_set_ratio(clean(a), clean(b))


def align(expected, actual):
    """Pair lines in order by wording only, never by part number.

    Returns [(expected or None, actual or None)]; None marks extra and missing lines.
    """
    n, m = len(expected), len(actual)
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    score = [[similarity(e["as_written"], a["as_written"]) for a in actual] for e in expected]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            pair = score[i][j] + best[i + 1][j + 1] if score[i][j] >= MIN_SIMILARITY else -1
            best[i][j] = max(pair, best[i + 1][j], best[i][j + 1])
    pairs, i, j = [], 0, 0
    while i < n or j < m:
        if (i < n and j < m and score[i][j] >= MIN_SIMILARITY
                and best[i][j] == score[i][j] + best[i + 1][j + 1]):
            pairs.append((expected[i], actual[j]))
            i, j = i + 1, j + 1
        elif i < n and (j == m or best[i][j] == best[i + 1][j]):
            pairs.append((expected[i], None))
            i += 1
        else:
            pairs.append((None, actual[j]))
            j += 1
    return pairs


def ratio(part, whole):
    return round(part / whole, 6) if whole else 0.0


def is_wrong_match(expected, actual):
    proposed = actual and actual["ridgeline_part_number"]
    return bool(proposed) and (expected is None or proposed != expected["expected_part_number"])


def score(pairs, customers):
    """Metrics for aligned pairs. `customers` is [(expected id, actual id)]."""
    keys = [e for e, _ in pairs if e]
    drafts = [a for _, a in pairs if a]
    both = [(e, a) for e, a in pairs if e and a]
    quantity = sum(e["quantity"] == a["quantity"] for e, a in both)
    unit = sum(e["unit"] == a["unit"] for e, a in both)
    read = sum(e["quantity"] == a["quantity"] and e["unit"] == a["unit"] for e, a in both)
    missing, extra = len(keys) - len(both), len(drafts) - len(both)
    proposed = [a for a in drafts if a["ridgeline_part_number"]]
    correct = sum(bool(a["ridgeline_part_number"]) and a["ridgeline_part_number"] == e["expected_part_number"]
                  for e, a in both)
    matchable = sum(e["expected_part_number"] is not None for e in keys)
    precision, recall = ratio(correct, len(proposed)), ratio(correct, matchable)
    return {
        "extraction_accuracy": ratio(read, len(keys) + extra),
        "match_precision": precision,
        "match_recall": recall,
        "match_f1": round(2 * precision * recall / (precision + recall), 6) if precision + recall else 0.0,
        "quantity_accuracy": ratio(quantity, len(keys)),
        "unit_accuracy": ratio(unit, len(keys)),
        "customer_accuracy": ratio(sum(e == a for e, a in customers), len(customers)),
        "review_rate": ratio(sum(a["needs_review"] for a in drafts), len(drafts)),
        "incorrect_matches": sum(is_wrong_match(e, a) for e, a in pairs),
        "incorrect_matches_escaping_review": sum(is_wrong_match(e, a) and not a["needs_review"] for e, a in pairs),
        "missing_lines": missing, "extra_lines": extra,
        "expected_lines": len(keys), "matchable_lines": matchable,
        "proposed_matches": len(proposed), "correct_matches": correct,
        "correctly_unmatched": sum(e["expected_part_number"] is None and a["ridgeline_part_number"] is None
                                   for e, a in both),
    }


def at_threshold(pairs, threshold):
    """Which lines would skip review at this threshold, and are they right?"""
    drafts = [(e, a) for e, a in pairs if a]
    unflagged = [(e, a) for e, a in drafts
                 if not review_needed(a["ridgeline_part_number"], a["quantity"], a["confidence"], a["flags"], threshold)]
    wrong = sum(is_wrong_match(e, a) for e, a in unflagged)
    matchable = sum(1 for e, _ in pairs if e and e["expected_part_number"] is not None)
    return {
        "threshold": threshold,
        "unflagged_lines": len(unflagged),
        "unflagged_precision": ratio(len(unflagged) - wrong, len(unflagged)) if unflagged else None,
        "unflagged_recall": ratio(len(unflagged) - wrong, matchable),
        "review_lines": len(drafts) - len(unflagged),
        "review_rate": ratio(len(drafts) - len(unflagged), len(drafts)),
        "incorrect_matches_escaping_review": wrong,
    }


def load(path, label):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        sys.exit(f"ERROR: {label} not found: {relative(path)}")
    except ValueError as exc:
        sys.exit(f"ERROR: {relative(path)} is not valid JSON: {exc}")


def load_draft(rfq_id):
    path = config.OUTPUT_DIR / f"{rfq_id}.json"
    draft = load(path, "Draft (run main.py first)")
    DraftRfq.model_validate(draft)
    for x in draft["lines"]:
        if x["needs_review"] != review_needed(x["ridgeline_part_number"], x["quantity"], x["confidence"],
                                              x["flags"], config.REVIEW_THRESHOLD):
            sys.exit(f"ERROR: {relative(path)} was not written with the configured threshold "
                     f"{config.REVIEW_THRESHOLD}. Run main.py again.")
    return draft


def differences(rfq_id, pairs):
    rows = []
    for e, a in pairs:
        if e is None or a is None:
            rows.append([rfq_id, (e or a)["line"], "line", "-" if e is None else e["as_written"][:40],
                         "missing" if a is None else a["as_written"][:40], "-" if a is None else a["needs_review"]])
            continue
        for name, key, mine in (("quantity", "quantity", "quantity"), ("unit", "unit", "unit"),
                                ("part", "expected_part_number", "ridgeline_part_number")):
            if e[key] != a[mine]:
                rows.append([rfq_id, e["line"], name, e[key], a[mine], "yes" if a["needs_review"] else "NO"])
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=RESULTS_FILE)
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")

    per_rfq, everything, customers, different = [], [], [], []
    for rfq_id in LABELLED:
        key, draft = load(ANSWER_KEY_DIR / f"{rfq_id}.json", "Answer key"), load_draft(rfq_id)
        pairs, customer = align(key["lines"], draft["lines"]), (key["customer_id"], draft["customer_id"])
        per_rfq.append((rfq_id, score(pairs, [customer])))
        everything += pairs
        customers.append(customer)
        different += differences(rfq_id, pairs)
        if customer[0] != customer[1]:
            different.append([rfq_id, "-", "customer", *customer, "-"])

    total = score(everything, customers)
    sweep = [at_threshold(everything, t) for t in THRESHOLDS]
    percent = lambda v: "n/a" if v is None else f"{v:.1%}"

    print(f"\nEvaluation against {len(LABELLED)} labelled RFQs, {total['expected_lines']} lines "
          f"(review threshold {config.REVIEW_THRESHOLD:.2f})\n")
    columns = [s for _, s in per_rfq] + [total]
    percentages = [("Extraction accuracy", "extraction_accuracy"), ("Match precision", "match_precision"),
                   ("Match recall", "match_recall"), ("Match F1", "match_f1"),
                   ("Quantity accuracy", "quantity_accuracy"), ("Unit accuracy", "unit_accuracy"),
                   ("Customer accuracy", "customer_accuracy"), ("Human review rate", "review_rate")]
    numbers = [("Incorrect matches", "incorrect_matches"),
               ("Incorrect, escaping review", "incorrect_matches_escaping_review"),
               ("Missing lines", "missing_lines"), ("Extra lines", "extra_lines")]
    print(table(["Metric", "RFQ 01", "RFQ 02", "RFQ 03", "All"],
                [[label, *(percent(c[k]) for c in columns)] for label, k in percentages]
                + [[label, *(c[k] for c in columns)] for label, k in numbers]))

    print("\nConfidence threshold comparison\n")
    print(table(["Threshold", "Skip review", "Precision", "Recall", "To review", "Review rate", "Wrong, escaping"],
                [[f"{s['threshold']:.2f}" + (" *" if s["threshold"] == config.REVIEW_THRESHOLD else ""),
                  s["unflagged_lines"], percent(s["unflagged_precision"]), percent(s["unflagged_recall"]),
                  s["review_lines"], percent(s["review_rate"]), s["incorrect_matches_escaping_review"]] for s in sweep]))
    print("  * selected. Precision and recall count only lines that skip review.")

    if different:
        print("\nDifferences from the answer key\n")
        print(table(["RFQ", "Line", "Field", "Expected", "Draft", "In review"], different, left=6))
    else:
        print("\nNo differences from the answer key.")

    headline = ("extraction_accuracy", "match_precision", "match_recall")
    results = {"threshold": config.REVIEW_THRESHOLD, **{k: total[k] for k in headline},
               "additional_metrics": {**{k: v for k, v in total.items() if k not in headline},
                                      "threshold_comparison": sweep,
                                      "per_rfq": {n: {k: s[k] for k in headline} for n, s in per_rfq}}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"\nEvaluation results written to {relative(args.output)}")


if __name__ == "__main__":
    main()
