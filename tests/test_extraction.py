import tempfile
import unittest
from pathlib import Path

import openpyxl

from ridgeline import config
from ridgeline.extract.documents import extract_excel, extract_pdf, read_table
from ridgeline.extract.quantity import parse_quantity
from ridgeline.pipeline import Pipeline
from tests.helpers import CATALOG, draft, email

HEAD = "From: Ann <ann@bayoumarineservices.example>\nDate: Thu, 1 Oct 2026 08:00:00 -0500\nSubject: x\n\n"


class QuantityTests(unittest.TestCase):
    def test_formats(self):
        cases = {
            "20 ea widgets": (20, "EA"), "10 A42 v-belts": (10, None), "widget x 3": (3, None),
            "forklift tires 18x7-8 x4": (4, None), "bolts, 2 boxes": (2, "BX"), "widgets - 1,200": (1200, None),
            "3 HP motor - qty 2": (2, None), "3 x widgets": (3, None), "widgets qty: 5 cs": (5, "CS"),
        }
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(parse_quantity(text)[:2], expected)

    def test_sizes_are_not_quantities(self):
        for text in ("bolts 3/8 x 2", "hex bolts 1/2-13 x 3", "3 HP motor", "6205 bearings sealed",
                     "2 in gasket", "o-rings 214 buna", 'bolts 1/2-13 x 2"'):
            with self.subTest(text):
                quantity, _, _, flags = parse_quantity(text)
                self.assertIsNone(quantity)
                self.assertEqual(flags, ["quantity_missing"])

    def test_uncertain_quantities_are_null(self):
        self.assertEqual(parse_quantity("gloves - a few boxes")[::3], (None, ["quantity_vague"]))
        self.assertEqual(parse_quantity("5 ea widgets qty 6")[::3], (None, ["quantity_ambiguous"]))
        self.assertEqual(parse_quantity("widgets qty 0")[::3], (None, ["quantity_invalid"]))


class EmailTests(unittest.TestCase):
    def test_greeting_and_signature_are_not_items(self):
        raw = email(HEAD + "Hi team,\n\nPlease quote:\n- 5 ea 6203-ZZ bearings\n\nThanks,\nAnn\n(480) 555-0100\n")
        self.assertEqual([x.as_written for x in raw.lines], ["5 ea 6203-ZZ bearings"])

    def test_unreadable_bullet_is_flagged_not_dropped(self):
        line = draft(email(HEAD + "- 5 ea 6203-ZZ bearings\n- the blue thing\n")).lines[1]
        self.assertIn("unparsed_line", line.flags)
        self.assertTrue(line.needs_review)
        self.assertIsNone(line.ridgeline_part_number)

    def test_items_outside_the_list_are_kept(self):
        lines = draft(email(HEAD + "Need these:\n- 5 ea 6203-ZZ bearings\nAlso 4 A48 v-belts please\n\n"
                            "Thanks,\nAnn\nAcme Bearings, 12 Main St\n\nPS also need 2 B55 v-belts\n")).lines
        self.assertEqual([x.as_written for x in lines],
                         ["5 ea 6203-ZZ bearings", "Also 4 A48 v-belts please", "PS also need 2 B55 v-belts"])
        self.assertEqual([x.needs_review for x in lines], [False, True, True])

    def test_wrapped_bullet_is_one_item(self):
        line, = draft(email(HEAD + "- 5 ea 6203-2RS bearings\n  stainless\n")).lines
        self.assertEqual(line.as_written, "5 ea 6203-2RS bearings stainless")
        self.assertIn("spec_unverified", line.flags)

    def test_customer_remarks_are_read_by_a_person(self):
        line, = draft(email(HEAD + "- 4 A48 v-belts (cancel this one)\n")).lines
        self.assertIn("customer_note", line.flags)
        self.assertTrue(line.needs_review)

    def thread(self, reply):
        return email(HEAD + "Please quote per below.\n\n---------- Forwarded message ----------\n"
                     "From: Bob <bob@x.example>\n\n" + reply + "\n\n---------- Original message ----------\n"
                     "From: Ann <ann@x.example>\n\n- 2 HP TEFC motor, 1800 rpm, 3 phase - qty 1\n"
                     '- 3" flange gaskets 150# - qty 10\n- A48 v-belts - qty 6\n')

    def test_revisions_apply_to_the_right_lines(self):
        motor, gasket, belt = draft(self.thread(
            "Make the motor 10HP not 2. Bump the gaskets to 25, we need spares.\nBelts are fine.")).lines
        self.assertEqual((motor.ridgeline_part_number, motor.quantity), ("RL109071", 1))
        self.assertEqual((gasket.ridgeline_part_number, gasket.quantity), ("RL124050", 25))
        self.assertTrue(motor.needs_review and gasket.needs_review)
        self.assertEqual((belt.quantity, belt.needs_review), (6, False))

    def test_unclear_revision_is_flagged_not_applied(self):
        motor, gasket, belt = draft(self.thread("Swap the motor for a bigger one.")).lines
        self.assertEqual(motor.ridgeline_part_number, "RL131385")
        self.assertIn("revision_unclear", motor.flags)
        self.assertTrue(motor.needs_review)
        self.assertFalse(belt.needs_review)

    def test_two_changes_in_one_sentence(self):
        motor, gasket, _ = draft(self.thread("Make the motor 10HP not 2 and bump the gaskets to 25.")).lines
        self.assertEqual((motor.ridgeline_part_number, gasket.quantity), ("RL109071", 25))

    def test_new_item_in_reply_is_kept(self):
        lines = draft(self.thread("We also need 5 ea 6203-ZZ bearings.")).lines
        self.assertEqual(len(lines), 4)
        self.assertIn("added_in_thread", lines[3].flags)
        self.assertTrue(lines[3].needs_review)

    def test_shorter_resent_list_warns_about_missing_items(self):
        lines = draft(self.thread("- A48 v-belts - qty 9")).lines
        self.assertEqual([x.quantity for x in lines], [9])
        self.assertIn("revision_unclear", lines[0].flags)

    def test_wrong_old_value_is_not_applied(self):
        motor = draft(self.thread("Make the motor 10HP not 3.")).lines[0]
        self.assertEqual(motor.ridgeline_part_number, "RL131385")
        self.assertIn("revision_unclear", motor.flags)

    def test_removal_stays_visible(self):
        belt = draft(self.thread("Remove the belts.")).lines[2]
        self.assertIn("removal_requested", belt.flags)
        self.assertTrue(belt.needs_review)


class DocumentTests(unittest.TestCase):
    def test_reordered_and_renamed_columns(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "new_layout.xlsx"
            book = openpyxl.Workbook()
            for row in (["Kowalski Machine Works"], [], ["Quantity", "Unit", "Comments", "Description", "Part Number"],
                        [7, "each", None, "V-belt A48", "APX-VB-A48"], ["TBD", "EA", None, "V-belt A51", None],
                        [None, None, None, "Ship to dock 4", None]):
                book.active.append(row)
            book.save(path)
            raw = extract_excel(path, CATALOG)
        self.assertEqual((raw.lines[0].part_number, raw.lines[0].quantity, raw.lines[0].unit), ("APX-VB-A48", 7, "EA"))
        self.assertIsNone(raw.lines[1].quantity)
        self.assertIn("quantity_invalid", raw.lines[1].flags)
        self.assertEqual(raw.non_item_rows, ["Ship to dock 4"])
        self.assertEqual(draft(raw).customer_id, "C1004")

    def test_table_without_known_header(self):
        self.assertIsNone(read_table([["a", "b"], ["1", "2"]]))

    def test_supplied_pdf_reads_every_row(self):
        raw = extract_pdf(config.RFQ_DIR / "rfq_02_clearwater.pdf", CATALOG)
        self.assertEqual(len(raw.lines), 6)
        self.assertTrue(all(x.part_number and x.quantity and x.unit for x in raw.lines))

    def test_bad_files_become_one_flagged_line(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, body in (("broken.pdf", b"not a pdf"), ("odd.docx", b"x"), ("empty.txt", b"")):
                with self.subTest(name):
                    path = Path(folder) / name
                    path.write_bytes(body)
                    line, = Pipeline(catalog=CATALOG).process(path).lines
                    self.assertIn("extraction_failed", line.flags)
                    self.assertTrue(line.needs_review)


if __name__ == "__main__":
    unittest.main()
