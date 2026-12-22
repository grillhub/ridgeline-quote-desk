import unittest
from datetime import date

from ridgeline.loaders import Catalog, find_customer, load_customers, parse_date
from ridgeline.matching import Matcher
from ridgeline.schemas import CrossReference, Product, RawLine
from tests.helpers import AS_OF, CATALOG, match


def one(text):
    return match(text)[0]


def small_catalog(products, xrefs=()):
    return Catalog(
        [Product(part_number=n, description=d, category="x", unit="EA", status=s, replaced_by=r)
         for n, d, s, r in products],
        [CrossReference(competitor="T", competitor_part_number=c, ridgeline_part_number=r, notes=note,
                        last_verified=AS_OF) for c, r, note in xrefs])


class CatalogueTests(unittest.TestCase):
    def test_every_active_product_matches_only_itself(self):
        matcher = Matcher(CATALOG)
        for product in CATALOG.products.values():
            if product.status == "active":
                line = RawLine(as_written=product.description, text=product.description, quantity=1, unit=product.unit)
                with self.subTest(product.part_number):
                    self.assertEqual(matcher.match_all([line], AS_OF)[0].part_number, product.part_number)

    def test_date_formats(self):
        for text in ("2025-01-22", "22-01-2025"):
            self.assertEqual(parse_date(text), date(2025, 1, 22))
        self.assertIsNone(parse_date(""))
        self.assertIsNone(parse_date("last spring"))

    def test_prices_are_not_loaded(self):
        self.assertFalse([f for f in Product.model_fields if "price" in f])


class DescriptionTests(unittest.TestCase):
    def test_near_identical_products_stay_apart(self):
        for text, expected in (("4 ea 6204-2RS bearings", "RL171482"), ("4 ea 6205-2RS bearings", "RL104165"),
                               ("4 ea 6204-ZZ bearings", "RL177397"),
                               ("1/2-13 x 2 grade 5 bolts, 1 box", "RL127869"),
                               ("1/2-13 x 2 grade 8 bolts, 1 box", "RL165435"),
                               ("1 1/2 stainless ball valve full port - qty 1", "RL157422")):
            with self.subTest(text):
                self.assertEqual(one(text)[1].part_number, expected)

    def test_conflicting_or_absent_products_are_not_matched(self):
        for text in ("5 ea 6304-2RS bearings", "viton o-rings 214 - qty 5", "2 in flange gasket 300# - qty 4",
                     "5 HP ODP motor 1800 rpm - qty 1", "BX55 v-belts - qty 2", "forklift tires 18x7-8 x4"):
            with self.subTest(text):
                self.assertIsNone(one(text)[1].part_number)

    def test_underspecified_requests_list_candidates(self):
        for text in ("10 ea 6204 bearings", "1/2 ball valves - qty 3", "2 boxes 1/2-13 x 2 hex bolts"):
            with self.subTest(text):
                result = one(text)[1]
                self.assertIsNone(result.part_number)
                self.assertIn("ambiguous_match", result.flags)
                self.assertIn("RL", result.notes[-1])

    def test_unverified_qualifier_goes_to_review(self):
        for text in ("1-1/4 carbon steel ball valve - qty 2", "6204-2RS C3 bearings - qty 4"):
            with self.subTest(text):
                self.assertIn("spec_unverified", one(text)[1].flags)
        self.assertIsNone(one("JIC -08 x 1/2 NPT 45 elbow - qty 2")[1].part_number)

    def test_unexplained_wording_goes_to_review(self):
        """Found while evaluating: words the parser did not know used to be ignored."""
        for text in ("3/8 lock washers, 2 boxes", "3/8 x 1 grade 5 carriage bolts, 2 boxes",
                     "3/8 copper tubing - 2 rolls", "#40-2 roller chain - 2 boxes", "motor starter 5 HP qty 1",
                     "5 HP TEFC motor 1800 rpm 3 phase 575V qty 1", "3/4 brass ball valve press ends FP qty 1"):
            with self.subTest(text):
                result = one(text)[1]
                self.assertTrue(result.part_number is None or "spec_unverified" in result.flags)

    def test_context_keeps_unexplained_wording(self):
        result = match("5 ea 1 in brass ball valve press ends FP", 'same as above but 3/4" - qty 2')[1][1]
        self.assertIn("spec_unverified", result.flags)

    def test_unstated_essential_specs_go_to_review(self):
        for text in ("o-ring 214 - 2 packs", "AW46 hydraulic oil qty 2", "JIC -12 straight qty 3"):
            with self.subTest(text):
                self.assertIn("essential_spec_unstated", one(text)[1].flags)

    def test_trade_names_and_grease_grade(self):
        self.assertEqual(one("4L44 v-belts - qty 3")[1].part_number, "RL112676")
        self.assertEqual(one("A-42 belts x 3")[1].part_number, "RL112676")
        self.assertIsNone(one("food grade grease NLGI 1 - 1 case")[1].part_number)

    def test_wording_only_match_stays_below_threshold(self):
        result = one("citrus degreaser 1 gallon - qty 2")[1]
        self.assertEqual(result.part_number, "RL174085")
        self.assertLess(result.confidence, 0.85)

    def test_two_items_on_one_line(self):
        for text in ("10 A42 and A48 belts", "cut resistant gloves A4 L and XL - 12 pr"):
            self.assertIn("multiple_items", one(text)[1].flags)


class ContextTests(unittest.TestCase):
    def test_same_as_above(self):
        results = match("5 ea 1 in brass ball valve FP", 'same as above but 3/4" - qty 2')
        self.assertEqual(results[1][1].part_number, "RL134741")
        self.assertIn("resolved_from_context", results[1][1].flags)

    def test_unusable_references(self):
        self.assertIn("context_unresolved", one("same as above - qty 2")[1].flags)
        history = one("same grease as last order, 2 cases")[1]
        self.assertIsNone(history.part_number)
        self.assertIn("needs_order_history", history.flags)


class PartNumberTests(unittest.TestCase):
    def test_exact_number_comes_first(self):
        line, result, unit = one("RL159429 x 3")
        self.assertEqual((result.part_number, result.method, unit), ("RL159429", "ridgeline_part_number", "BX"))
        self.assertIn("part_number_not_found", one("RL999999 x 3")[1].flags)

    def test_part_number_contradicting_description(self):
        result = one("APX-VB-B55 v-belt B60 - qty 2")[1]
        self.assertIsNone(result.part_number)
        self.assertIn("spec_conflict", result.flags)

    def test_duplicate_mapping(self):
        bare = one("NF-610338 x 5")[1]
        self.assertIsNone(bare.part_number)
        self.assertIn("ambiguous_cross_reference", bare.flags)
        described = one("NF-610338 3/8 push-in elbow - qty 5")[1]
        self.assertEqual(described.part_number, "RL177128")
        self.assertIn("ambiguous_cross_reference", described.flags)

    def test_cross_reference_notes(self):
        self.assertIn("close_substitute", one("NF-320392 x 2")[1].flags)
        self.assertIn("cross_reference_note", one("NF-118204 x 2")[1].flags)
        confirmed = one('NF-118204 3" flange gasket 1/16 thk - qty 2')[1]
        self.assertNotIn("cross_reference_note", confirmed.flags)

    def test_unknown_competitor_number(self):
        result = one("NF-000001 x 4")[1]
        self.assertIsNone(result.part_number)
        self.assertIn("cross_reference_missing", result.flags)

    def test_discontinued_products(self):
        gone = "discontinued"
        belts = small_catalog(
            [("RL000001", "V-belt A42", gone, "RL000002"), ("RL000002", "V-belt A42 Gen 2", "active", None),
             ("RL000003", "V-belt A48", gone, None),
             ("RL000004", "V-belt A51", gone, "RL000005"), ("RL000005", "V-belt A54", "active", None),
             ("RL000006", "V-belt A60", gone, "RL000007"), ("RL000007", "V-belt A60", gone, "RL000006")],
            [("T-1", "RL000001", "")])
        run = lambda part: Matcher(belts).match_all([RawLine(as_written=part, part_number=part, quantity=1)], AS_OF)[0]
        for part in ("RL000001", "T-1"):
            self.assertEqual(run(part).part_number, "RL000002")
            self.assertIn("discontinued_replaced", run(part).flags)
        self.assertIn("discontinued", run("RL000003").flags)      # no replacement
        self.assertIn("spec_conflict", run("RL000004").flags)     # replacement is a different size
        self.assertIsNone(run("RL000006").part_number)            # circular


class UnitTests(unittest.TestCase):
    def test_units(self):
        self.assertEqual(one("6204-2RS bearings - qty 4")[2], "EA")
        self.assertIn("quantity_fractional", one("1.5 cases lithium grease")[1].flags)
        self.assertIn("unit_mismatch", one("4 cases 6204-2RS bearings")[1].flags)
        _, oil, unit = one("6 pails AW46 hyd oil 5 gal")     # one pail is one EA in the catalogue
        self.assertEqual((unit, oil.part_number), ("EA", "RL107944"))
        self.assertIn("unit_normalized", oil.flags)
        _, result, unit = one("3/8 x 1 1/2 gr5 bolts - 250")
        self.assertIsNone(unit)
        self.assertIn("pack_quantity_ambiguous", result.flags)


class CustomerTests(unittest.TestCase):
    def test_lookup(self):
        customers = load_customers()
        self.assertEqual(find_customer(customers, "Bayou Marine Services PO").customer_id, "C1005")
        self.assertEqual(find_customer(customers, "", "pinecrestlumber.example").customer_id, "C1006")
        self.assertIsNone(find_customer(customers, "Unknown Co", "gmail.com"))
        self.assertIsNone(find_customer(customers, "Mesa Fabrication", "pinecrestlumber.example"))


if __name__ == "__main__":
    unittest.main()
