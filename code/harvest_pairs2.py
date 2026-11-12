"""Anti-bias quorum harvest — a win only counts when independent drafts AGREE.

Bias problem (the user asked): the model grading its own work drifts
lenient — its own answer always "looks verified". Single-model judgement
must never be the only evidence in the ledger.

Rule (quorum-must-agree): a training pair is harvested ONLY when
  1. the final answers of >=2 independent drafts (different seeds/temps)
     are IDENTICAL after normalization, AND
  2. that shared answer matches the gold answer exactly.
Self-reported "verified" alone counts for nothing. If the drafts disagree,
the task is excluded (noisy — whatever route won it, it wasn't the model).

This also upgrades the NIGHTLY instruments: everything exam_nightly2 grades
already grades by gold-match, so the bias kit is: gold-only grading +
quorum-agreement harvesting + withheld redemption answers.

Usage:
  python harvest_pairs2.py            # rewrite training_pairs.jsonl with
                                      # the agreement rule applied
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT_PATH = HERE / "training_pairs.jsonl"
EXAM_PATH = HERE / "exam_set.json"
EXAM_N = 50


def normalize(s):
    s = str(s).strip().lower()
    s = re.sub(r"<answer>|</answer>|<ans>|</ans>", "", s)
    s = re.sub(r"\\+[$\s]", "", s)
    s = re.sub(r"\\left|\\right|\\!|\\,", "", s)
    s = re.sub(r"\\(dfrac|tfrac|frac)", "", s)
    s = re.sub(r"\$|\^|\{|\}|%|\\cdot|\\times|,", "", s)
    s = re.sub(r"\s+", "", s)
    return s


def draft_answers(results_row):
    """Final answers from each independent draft, if the results file
    recorded them. boostar result rows carry 'drafts' after the logging
    upgrade; older rows carry only the final answer."""
    if "drafts" in results_row:
        return [normalize(d) for d in results_row["drafts"] if d]
    fin = results_row.get("final_answer")
    return [normalize(fin)] if fin else []


def agreement_ok(row, gold):
    """Quorum-must-agree: >=2 identical normalized answers AND gold match."""
    ans = draft_answers(row)
    if len(ans) < 2:
        return False                      # no independent corroboration
    from collections import Counter
    top, n = Counter(ans).most_common(1)[0]
    return n >= 2 and top == normalize(gold)


def math_rows():
    out, dropped = [], 0
    for fn in ["results_v3_500.json", "results_adaptive_500.json"]:
        p = HERE / fn
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        for r in d.get("results", []):
            gold = r.get("gold") or r.get("answer")
            if r.get("correct") is not True:
                continue
            if agreement_ok(r, gold):
                out.append({"task": r["id"], "route": r.get("route", "?"),
                            "calls": r.get("calls", 0),
                            "evidence": "quorum-agree"})
            else:
                dropped += 1
    return out, dropped


def main():
    rows, dropped = math_rows()
    print(f"quorum-agree pairs: {len(rows)}   "
          f"dropped (no independent agreement): {dropped}")
    # keep gaia/swe rows that were already objective (pytest exit codes,
    # gold match) — those graders never involved the model
    old_pairs = []
    gp = HERE / "training_pairs.jsonl"
    if gp.exists():
        for line in open(gp, encoding="utf-8"):
            r = json.loads(line)
            if r.get("route") in ("gaia", "swe"):
                old_pairs.append(r)
    merged = rows + old_pairs
    random.seed(26)
    random.shuffle(merged)
    exam, train = merged[:EXAM_N], merged[EXAM_N:]
    EXAM_PATH.write_text(json.dumps(exam, indent=1), encoding="utf-8")
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for r in train:
            f.write(json.dumps(r) + "\n")
    print(f"rewritten: {len(train)} train pairs, {len(exam)} exam rows")
    print(f"NOTE: anchor exam rewritten — old anchor must be re-banked "
          f"baseline before the next candidate night")


if __name__ == "__main__":
    main()
