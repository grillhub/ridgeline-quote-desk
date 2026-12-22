"""Draft every RFQ in rfqs/ and write one JSON file each to outputs/.

    python main.py [--threshold 0.85] [--details] [--input DIR] [--output DIR]
"""

import argparse
import sys
from pathlib import Path

from ridgeline import config
from ridgeline.pipeline import Pipeline, write_draft
from ridgeline.report import relative, table


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--threshold", type=float, default=config.REVIEW_THRESHOLD)
    parser.add_argument("--details", action="store_true", help="also list every line")
    parser.add_argument("--input", type=Path, default=config.RFQ_DIR)
    parser.add_argument("--output", type=Path, default=config.OUTPUT_DIR)
    args = parser.parse_args()
    if not 0 <= args.threshold <= 1:
        parser.error("--threshold must be between 0 and 1")
    if not args.input.is_dir():
        parser.error(f"input folder not found: {relative(args.input)}")
    sys.stdout.reconfigure(errors="replace")   # consoles that cannot show a character

    pipeline = Pipeline(threshold=args.threshold)
    drafts = []
    for path in sorted(p for p in args.input.iterdir() if p.is_file() and not p.name.startswith(".")):
        draft = pipeline.process(path)
        write_draft(draft, args.output)
        drafts.append(draft)

    def counts(lines):
        return [len(lines), sum(x.ridgeline_part_number is not None for x in lines),
                sum(x.needs_review for x in lines)]

    rows = [[d.rfq_id, d.customer_id or "unresolved", *counts(d.lines)] for d in drafts]
    rows.append(["Total", "", *counts([x for d in drafts for x in d.lines])])
    print(f"\nRidgeline Quote Desk: draft results (review threshold {args.threshold:.2f})\n")
    print(table(["RFQ", "Customer ID", "Lines", "Matched", "Needs review"], rows, left=2))

    if args.details:
        for draft in drafts:
            print(f"\n{draft.rfq_id}")
            print(table(["#", "Status", "Part number", "Request", "Flags", "Qty", "Unit", "Conf."], [
                [x.line, "REVIEW" if x.needs_review else "ok", x.ridgeline_part_number or "-",
                 x.as_written if len(x.as_written) <= 48 else x.as_written[:45] + "...", ", ".join(x.flags) or "-",
                 "?" if x.quantity is None else x.quantity, x.unit or "?", f"{x.confidence:.2f}"]
                for x in draft.lines], left=5))

    failed = [(d.rfq_id, x.note) for d in drafts for x in d.lines if "extraction_failed" in x.flags]
    for rfq_id, note in failed:
        print(f"\nWARNING: {rfq_id} could not be read: {note}")
    print(f"\nDrafts written to {relative(args.output)}/")
    print("Every quote still needs a specialist's approval. Nothing was sent.")


if __name__ == "__main__":
    main()
