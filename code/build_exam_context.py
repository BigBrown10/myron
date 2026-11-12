"""build_exam_context.py - build the OPEN-BOOK version of the bug exam.

The curriculum is grounded (issue + failing tests + RELEVANT CODE excerpts
from the gold patch's pre-image), but the exam was closed-book: report only.
So the exam tests a different skill than what lessons teach - that's one
reason file_hit sat at 12-15%.

This rewrites the same 40 exam ids with the SAME RELEVANT CODE extraction
used for training (ground_pairs.py, byte-identical extractor). Zero
curriculum leak: excerpts come from each exam row's OWN gold patch pre-image;
the gold patch itself is never shown, only the buggy code it edits.

Output: exam_bugs_context.jsonl - same fields as exam_bugs.jsonl plus
"grounding" (the RELEVANT CODE block).
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, r"C:\bugdata\scripts")
from ground_pairs import extract_excerpts  # noqa: E402

EXAM = HERE / "exam_bugs.jsonl"
OUT = HERE / "exam_bugs_context.jsonl"


def main():
    rows = [json.loads(l) for l in
            EXAM.read_text(encoding="utf-8").splitlines() if l.strip()]
    out, dropped = [], 0
    for r in rows:
        g = extract_excerpts(r["patch"])
        if not g:
            dropped += 1
            continue
        r2 = dict(r)
        r2["grounding"] = g
        out.append(r2)
    with OUT.open("w", encoding="utf-8") as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"open-book exam: {len(out)} rows written "
          f"({dropped} dropped - no extractable pre-image)")


if __name__ == "__main__":
    main()
