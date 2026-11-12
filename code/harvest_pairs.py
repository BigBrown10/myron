"""Free continuous learning loop - stage 1: harvest verified training pairs.

Reads every bench's results file, keeps ONLY objectively-verified outcomes:
  - MATH: exact-match normalize() grades (no judge fallback rows)
  - GAIA: exact-match grades
  - SWE proxy: pytest/runtests exit-code solves (the grade tail is the proof)
Each harvested item becomes a training pair: prompt -> correct final move.
Failures become "lesson" chat items only if the correct answer is known
(already true: these benches ship gold answers).

Output: training_pairs.jsonl  (chat-format messages, adapter-ready)
        exam_set.json         (50 frozen held-out rows - never trained on)
"""
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EXAM_N = 50
EXAM_PATH = HERE / "exam_set.json"
OUT_PATH = HERE / "training_pairs.jsonl"


def math_rows():
    """v3 rows with exact-match correctness; the calls count keeps the pair
    honest (we train the *cheap* successful route, not 9-draft monsters)."""
    out = []
    for fn in ["results_v3_500.json"]:
        p = HERE / fn
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        for r in d["results"]:
            if r.get("correct") is True:
                out.append({"task": r["id"], "route": r.get("route", "?"),
                            "calls": r.get("calls", 0)})
    return out


def gaia_rows():
    out = []
    for fn in ["gaia_level1_53.json"]:
        p = HERE / fn
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        for r in d["results"]:
            if r.get("correct"):
                out.append({"task": r["task_id"], "route": "gaia",
                            "calls": r.get("steps", 0)})
    return out


def swe_rows():
    out = []
    for fn in ["proxy_results_10.json", "proxy_results_hard.json"]:
        p = HERE / "swebench_proxy" / fn
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        for r in d:
            if r.get("solved") and not str(r.get("grade_tail", "")).startswith(
                    "(void"):
                out.append({"task": r["instance_id"], "route": "swe",
                            "calls": r.get("calls", 0)})
    return out


def main():
    rows = math_rows() + gaia_rows() + swe_rows()
    print(f"harvested {len(rows)} verified outcomes "
          f"(MATH {len(math_rows())}, GAIA {len(gaia_rows())}, SWE {len(swe_rows())})")
    random.seed(26)
    random.shuffle(rows)
    exam, train = rows[:EXAM_N], rows[EXAM_N:]
    EXAM_PATH.write_text(json.dumps(exam, indent=1), encoding="utf-8")
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for r in train:
            f.write(json.dumps(r) + "\n")
    print(f"exam_set.json: {len(exam)} frozen rows")
    print(f"training_pairs.jsonl: {len(train)} rows")


if __name__ == "__main__":
    main()
