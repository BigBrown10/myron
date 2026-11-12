"""rescore_lenient.py - same lenient file_hit grader for every arm.

Lenient rule: a row hits if any gold patch file's basename stem (lowercase,
extension stripped) appears as a substring of the answer text. This forgives
"quantumcircuit" for qiskit/circuit/quantumcircuit.py and "dsessions.py" for
"dsession.py". Applied identically to closed-book AND agentic arms.
"""
import json
import re
import sys
from pathlib import Path


def gold_files(patch):
    return sorted(set(re.findall(r"(?:a|b)/([\w./\\-]+\.\w+)", patch)))


def lenient_hit(raw, gfiles):
    t = raw.lower()
    for g in gfiles:
        stem = Path(g.replace("\\", "/")).stem.lower()
        if len(stem) >= 4 and stem in t:
            return True
    return False


def rescore(path, out):
    d = json.load(open(path, encoding="utf-8"))
    rows = d["rows"] if isinstance(d, dict) else d
    n_strict = n_len = 0
    for r in rows:
        gf = r.get("gold_files") or gold_files(r.get("patch", ""))
        raw = r.get("raw", "")
        strict = bool(r.get("file_hit"))
        len_ = lenient_hit(raw, gf)
        n_strict += strict
        n_len += len_
        r["lenient_hit"] = len_
    print(f"{path}: strict {n_strict}/{len(rows)}  lenient {n_len}/{len(rows)}")
    json.dump(rows, open(out, "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    pairs = [
        ("exam_context_results_base_hard.json", "rescore_base_closedbook.json"),
        ("exam_context_results_adapter_hard.json", "rescore_v1_closedbook.json"),
        ("exam_context_results_adapter_hard_v2.json", "rescore_v2_closedbook.json"),
        ("hard_results_smoke5_v4.json", "rescore_agentic_smoke5.json"),
    ]
    for src, dst in pairs:
        if Path(src).exists():
            rescore(src, dst)
        else:
            print("missing:", src)
