import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

import check_submission
from ridgeline import config
from ridgeline.pipeline import Pipeline
from ridgeline.report import relative
from ridgeline.schemas import DraftLine
from tests.helpers import CATALOG

# Runs the real command and fails if anything opens the answer key.
GUARDED_RUN = """
import runpy, sys
def guard(event, args):
    if event in ("open", "os.listdir", "os.scandir") and "answer_key" in str(args[0]):
        raise RuntimeError("the pipeline must never read the answer key")
sys.addaudithook(guard)
sys.argv = ["main.py", "--output", sys.argv[1]]
runpy.run_path("main.py", run_name="__main__")
"""


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            cls.result = subprocess.run([sys.executable, "-c", GUARDED_RUN, folder], cwd=config.ROOT,
                                     capture_output=True, text=True, timeout=60)
            cls.outputs = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in Path(folder).iterdir()}

    def test_one_valid_file_per_rfq(self):
        self.assertEqual(self.result.returncode, 0, self.result.stderr)
        self.assertEqual({f"{n}.json" for n in self.outputs}, set(check_submission.OUTPUT_FILES))
        for name, data in self.outputs.items():
            with self.subTest(name):
                self.assertEqual(check_submission._validate_output(data, name), ([], []))

    def test_review_rules_hold_on_every_line(self):
        for name, data in self.outputs.items():
            for line in data["lines"]:
                with self.subTest(f"{name} line {line['line']}"):
                    must = (line["ridgeline_part_number"] is None or line["quantity"] is None
                            or line["confidence"] < config.REVIEW_THRESHOLD
                            or bool(config.REVIEW_FLAGS & set(line["flags"])))
                    self.assertEqual(line["needs_review"], must)

    def test_only_evaluate_mentions_the_answer_key(self):
        sources = [config.ROOT / "main.py", *(config.ROOT / "ridgeline").rglob("*.py")]
        self.assertEqual([p.name for p in sources if "answer_key" in p.read_text(encoding="utf-8")], [])

    def test_terminal_output_uses_relative_paths(self):
        self.assertEqual(relative(config.OUTPUT_DIR), "outputs")
        result = subprocess.run([sys.executable, "main.py"], cwd=config.ROOT, capture_output=True, text=True, timeout=60)
        self.assertIn("Drafts written to outputs/", result.stdout)
        self.assertNotIn(str(config.ROOT), result.stdout)

    def test_no_prices_in_output(self):
        text = json.dumps(self.outputs).lower()
        self.assertNotIn("price", text)
        self.assertNotIn("$", text)

    def test_photo_is_an_explained_stub(self):
        line, = self.outputs["rfq_04_handwritten"]["lines"]
        self.assertEqual((line["flags"], line["needs_review"]), (["stub"], True))
        self.assertIn("OCR", line["note"])

    def test_threshold_is_configurable(self):
        path = config.RFQ_DIR / "rfq_01_email.txt"
        self.assertTrue(all(x.needs_review for x in Pipeline(threshold=1.0, catalog=CATALOG).process(path).lines))
        with self.assertRaises(ValueError):
            Pipeline(threshold=1.5, catalog=CATALOG)

    def test_schema_rejects_unmatched_line_without_review(self):
        with self.assertRaises(ValidationError):
            DraftLine(line=1, as_written="x", confidence=0.9, needs_review=False)


if __name__ == "__main__":
    unittest.main()
