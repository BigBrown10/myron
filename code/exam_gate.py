"""Free continuous learning loop - stage 2: the exam gate.

Runs every cycle BEFORE promoting a new adapter. The exam set (50 frozen
rows, written once by harvest_pairs.py, never trained on) is the pass/fail:
  new adapter exam score > old adapter exam score  -> promote
  else                                             -> revert, keep old

The gate is what makes the loop safe to run unattended: a bad retrain
(Myron's 12/110 disaster) cannot poison the model, it just gets thrown away.

Usage (local sanity): python exam_gate.py <candidate_exam_scores.json>
On Kaggle the same logic runs inside the QLoRA notebook.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
EXAM_PATH = HERE / "exam_set.json"


def load_exam():
    return json.loads(EXAM_PATH.read_text(encoding="utf-8"))


def gate(new_score, old_score, min_improvement=0.0):
    """Promote only on strict improvement (ties revert - cheap and safe)."""
    return new_score > old_score + min_improvement


if __name__ == "__main__":
    if len(sys.argv) < 2:
        exam = load_exam()
        print(f"exam set: {len(exam)} frozen rows")
        print("usage: exam_gate.py <candidate_scores.json>")
        sys.exit(0)
    cand = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    old = cand["baseline_accuracy"]
    new = cand["candidate_accuracy"]
    promote = gate(new, old)
    print(f"baseline {old:.3f}  candidate {new:.3f}  ->  "
          f"{'PROMOTE' if promote else 'REVERT (keep baseline)'}")
    sys.exit(0 if promote else 1)
