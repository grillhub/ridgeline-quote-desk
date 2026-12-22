"""Metric arithmetic on invented data. The real answer keys are not read here."""

import unittest

from evaluate import align, at_threshold, score


def key(line, text, part, quantity=1, unit="EA"):
    return {"line": line, "as_written": text, "quantity": quantity, "unit": unit, "expected_part_number": part}


def row(line, text, part, quantity=1, unit="EA", confidence=0.9, flags=()):
    return {"line": line, "as_written": text, "quantity": quantity, "unit": unit, "ridgeline_part_number": part,
            "confidence": confidence, "flags": list(flags), "needs_review": part is None or confidence < 0.85}


KEYS = [key(1, "alpha bearing", "A"), key(2, "bravo belt", "B"), key(3, "charlie valve", "C"),
        key(4, "delta kit", None)]


class MetricTests(unittest.TestCase):
    def test_alignment_with_missing_and_extra_lines(self):
        drafts = [row(1, "alpha bearing", "A"), row(2, "zulu unrelated", "Z"), row(3, "charlie valve", "C")]
        self.assertEqual([(e and e["line"], a and a["line"]) for e, a in align(KEYS, drafts)
                          if e and a], [(1, 1), (3, 3)])
        result = score(align(KEYS, drafts), [("C1", "C1")])
        self.assertEqual((result["missing_lines"], result["extra_lines"]), (2, 1))
        self.assertEqual(result["extraction_accuracy"], 0.4)              # 2 right / (4 expected + 1 extra)
        self.assertEqual(result["match_precision"], round(2 / 3, 6))      # the extra line's part is wrong
        self.assertEqual(result["match_recall"], round(2 / 3, 6))

    def test_part_proposed_where_none_exists_is_wrong(self):
        drafts = [row(1, "alpha bearing", "A"), row(2, "bravo belt", "X"), row(3, "charlie valve", None),
                  row(4, "delta kit", "D", confidence=0.5)]
        result = score(align(KEYS, drafts), [("C1", None)])
        self.assertEqual((result["incorrect_matches"], result["incorrect_matches_escaping_review"]), (2, 1))
        self.assertEqual((result["match_precision"], result["match_recall"]), (round(1 / 3, 6), round(1 / 3, 6)))
        self.assertEqual((result["customer_accuracy"], result["correctly_unmatched"]), (0.0, 0))

    def test_quantity_and_unit_are_scored_separately(self):
        drafts = [row(1, "alpha bearing", "A", quantity=2), row(2, "bravo belt", "B", unit="BX"),
                  row(3, "charlie valve", "C"), row(4, "delta kit", None)]
        result = score(align(KEYS, drafts), [("C1", "C1")])
        self.assertEqual((result["quantity_accuracy"], result["unit_accuracy"], result["extraction_accuracy"]),
                         (0.75, 0.75, 0.5))

    def test_threshold_sweep(self):
        drafts = [row(1, "alpha bearing", "A", confidence=0.95), row(2, "bravo belt", "X", confidence=0.82),
                  row(3, "charlie valve", "C", confidence=0.99, flags=["unit_mismatch"]), row(4, "delta kit", None)]
        low, high = (at_threshold(align(KEYS, drafts), t) for t in (0.80, 0.85))
        self.assertEqual((low["unflagged_precision"], low["incorrect_matches_escaping_review"]), (0.5, 1))
        self.assertEqual((high["unflagged_precision"], high["review_lines"]), (1.0, 3))
        self.assertIsNone(at_threshold(align(KEYS, drafts), 1.0)["unflagged_precision"])


if __name__ == "__main__":
    unittest.main()
