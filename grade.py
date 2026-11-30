"""Grade past stock calls and second opinions.

    python grade.py --prices hist1.json [...] --calls calls_docs.json --opinions opinions.json --out grades.json

calls_docs.json: list of `calls/<date>` documents. opinions.json: list of `opinions/<id>` documents with "_id".
Output: {"scoreboard": {...} for scoreboard/latest, "opinion_updates": [{"_id", "result", "rel_return_pct"}]}
"""
import argparse
import json
from pathlib import Path

from calls import load_prices
from stock_calls.scoreboard import grade, grade_opinions

ap = argparse.ArgumentParser()
ap.add_argument("--prices", nargs="+", required=True)
ap.add_argument("--calls", required=True)
ap.add_argument("--opinions", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()

px = load_prices(a.prices)
board = grade(json.loads(Path(a.calls).read_text()), px)
ops = grade_opinions(json.loads(Path(a.opinions).read_text()), px)
Path(a.out).write_text(json.dumps({"scoreboard": board, "opinion_updates": ops}, indent=1, default=float))
print(json.dumps(board), f"\n{len(ops)} opinions graded")
