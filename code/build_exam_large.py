"""build_exam_large.py - bigger FrogNano-style exam from never-trained bugs.

Same recipe as build_hard_exam.py (identical caps + tiers + grounding via
extract_excerpts), but 150 bugs: 60 medium / 45 hard / 45 brutal.
Excludes BOTH exams (regular 40 + hard 40). Training ids were never in any
exam pool (size-capped exclusions by construction).
Output: exam_large.jsonl  (id/problem_statement/fail_tests/grounding/patch/tier)
"""
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(r"C:\Users\edogu\boostar")
sys.path.insert(0, str(HERE))
sys.path.insert(0, r"C:\bugdata\scripts")
from ground_pairs import extract_excerpts  # noqa: E402

POOL = Path(r"C:\bugdata\corpus_verified.jsonl")
OUT = HERE / "exam_large.jsonl"
MAX_PS, MAX_PATCH = 8000, 16000   # bigger bugs than anything trained (caps 3500/9000)

used = set()
for name in ("exam_bugs_context.jsonl", "exam_bugs_hard.jsonl"):
    for l in open(HERE / name, encoding="utf-8"):
        if l.strip():
            used.add(json.loads(l)["id"])
# exclude EVERY id seen in training (v1 + v2) - the large exam must be
# never-trained or the adapter arms are memorization, not skill.
n_train = 0
for name in (r"C:\bugdata\traj_sft.jsonl", r"C:\bugdata\traj_sft_v2.jsonl"):
    for l in open(name, encoding="utf-8"):
        if l.strip():
            try:
                used.add(json.loads(l)["id"])
                n_train += 1
            except json.JSONDecodeError:
                continue
print("excluded ids: exams + training rows:", len(used), f"({n_train} train rows)", flush=True)

t0 = time.perf_counter()
tiers = {"medium": [], "hard": [], "brutal": []}
n_seen = n_bad = n_lang = n_size = n_noground = n_exam = 0
with POOL.open(encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        n_seen += 1
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            n_bad += 1
            continue
        if r.get("id") in used:
            n_exam += 1
            continue
        if r.get("language") != "python":
            n_lang += 1
            continue
        ps, patch = r.get("problem_statement") or "", r.get("patch") or ""
        if not (200 < len(ps) < MAX_PS and 800 < len(patch) < MAX_PATCH):
            n_size += 1
            continue
        g = extract_excerpts(patch)
        if not g:
            n_noground += 1
            continue
        n_files = len(set(re.findall(r"(?:a|b)/([\w./\\-]+\.\w+)", patch)))
        rec = {
            "id": r["id"],
            "problem_statement": ps,
            "fail_tests": r.get("fail_tests") or [],
            "grounding": g,
            "patch": patch,
            "repo": r.get("repo"),
        }
        if 2 <= n_files <= 3 and len(patch) < 10000:
            tiers["medium"].append((-len(patch), rec))
        elif 4 <= n_files <= 5 and len(patch) < 16000:
            tiers["hard"].append((-len(patch), rec))
        elif n_files == 1 and 6000 < len(patch) < 16000:
            tiers["brutal"].append((-len(patch), rec))

print(f"scanned {n_seen} | bad {n_bad} | lang {n_lang} | size {n_size} | "
      f"no-ground {n_noground} | exam {n_exam} | "
      f"pools { {k: len(v) for k, v in tiers.items()} } "
      f"[{(time.perf_counter()-t0)/60:.1f} min]", flush=True)

picks = []
for name, want in (("medium", 60), ("hard", 45), ("brutal", 45)):
    tiers[name].sort(key=lambda t: t[0])   # hardest first
    picks.extend((name, rec) for _, rec in tiers[name][:want])
picks.sort(key=lambda t: t[1]["id"])
with OUT.open("w", encoding="utf-8") as out:
    for name, rec in picks:
        rec["tier"] = name
        out.write(json.dumps(rec, ensure_ascii=False) + "\n")
print("wrote", len(picks), "->", OUT)
