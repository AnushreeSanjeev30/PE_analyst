"""Run a folder of documents through the product and score it against an answer key.

    python scripts/evaluate_data_room.py data/test_pack data/test_pack/answer_key.json
    python scripts/evaluate_data_room.py <folder> <key.json> --json report.json --md report.md

Runs on a private in-memory database; nothing is written to the configured database or
storage. Exit code 1 if any score is below ``--min-recall`` (default: report only).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pe_analyst.evaluation.data_room import AnswerKey, run  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("key", type=Path)
    parser.add_argument("--json", type=Path, help="write the full report as JSON")
    parser.add_argument("--md", type=Path, help="write the report as Markdown")
    parser.add_argument("--min-recall", type=float, default=None)
    args = parser.parse_args()

    report = run(args.folder, AnswerKey.load(args.key))
    text = report.markdown()
    print(text)
    if args.json:
        args.json.write_text(json.dumps(report.as_dict(), indent=2), encoding="utf-8")
    if args.md:
        args.md.write_text(text, encoding="utf-8")
    if args.min_recall is not None:
        low = [
            name for name, score in report.scores.items()
            if score.recall is not None and score.recall < args.min_recall
        ]
        if low:
            print(f"Below {args.min_recall:.0%} recall: {', '.join(low)}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
