"""build_hard_exam.py - HARD-40 exam from bugs the adapter never trained on.

Pool: python rows EXCLUDED from traj_sft by the size caps (bigger issues,
bigger patches = harder fixes), minus every known exam id. Difficulty tiers:
prefer multi-file patches, then largest patches. Prompt template is the SAME
open-book template (grounding re-extracted; long prompts truncate at exam
time exactly like the regular exam).

Output: C:\\Users\\edogu\\boostar\\exam_bugs_hard.jsonl
Rows: {"id", "problem_statement", "fail_tests", "grounding", "patch"}
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, r"C:\bugdata\scripts")
from ground_pairs import extract_excerpts  # noqa: E402

POOL = Path(r"C:\bugdata\corpus_verified.jsonl")
OUT = HERE / "exam_bugs_hard.jsonl"
EXAM_IDS = [HERE / "exam_bugs.jsonl", HERE / "exam_bugs_context.jsonl"]

N_WANT = 40
MAX_PS = 8000        # allow big issues (exam truncates to 1200 chars anyway)
MAX_PATCH = 20000    # big patches = hard fixes


def exam_ids():
    ids = set()
    for p in EXAM_IDS:
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        ids.add(json.loads(line)["id"])
                    except (json.JSONDecodeError, KeyError):
                        pass
    return ids


def main():
    exclude = exam_ids()
    print(f"excluded ids: {len(exclude)}", flush=True)

    t0 = time.perf_counter()
    tiers = {"medium": [], "hard": [], "brutal": []}   # 2-3 files / 4-5 / 1-but-huge
    n_seen = n_lang = n_size = n_noground = n_exam = 0
    with POOL.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            n_seen += 1
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("id") in exclude:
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
            import re
            n_files = len(set(re.findall(r"(?:a|b)/([\w./\\-]+\.\w+)", patch)))
            rec = {
                "id": r["id"],
                "problem_statement": ps,
                "fail_tests": r.get("fail_tests") or [],
                "grounding": g,
                "patch": patch,
            }
            if 2 <= n_files <= 3 and len(patch) < 8000:
                tiers["medium"].append((-len(patch), rec))
            elif 4 <= n_files <= 5 and len(patch) < 12000:
                tiers["hard"].append((-len(patch), rec))
            elif n_files == 1 and 4000 < len(patch) < 9000:
                tiers["brutal"].append((-len(patch), rec))
            if n_seen % 20000 == 0:
                print(f"  scanned {n_seen}, pools "
                      f"{ {k: len(v) for k, v in tiers.items()} } "
                      f"[{(time.perf_counter()-t0)/60:.1f} min]", flush=True)

    picks = []
    for name, want in (("medium", 15), ("hard", 10), ("brutal", 15)):
        tiers[name].sort(key=lambda t: t[0])
        picks.extend((name, rec) for _, rec in tiers[name][:want])
    with OUT.open("w", encoding="utf-8") as out:
        for name, rec in picks:
            rec["tier"] = name
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"\n==== hard exam ====")
    print(f"scanned {n_seen} | skipped: lang {n_lang}, size {n_size}, "
          f"no-ground {n_noground}, exam {n_exam}")
    print(f"tier pool sizes: { {k: len(v) for k, v in tiers.items()} }")
    print(f"wrote {len(picks)} -> {OUT}")
    for name in ("medium", "hard", "brutal"):
        ps = [len(r["patch"]) for t, r in picks if t == name]
        if ps:
            print(f"  {name}: n={len(ps)} median_patch={sorted(ps)[len(ps)//2]}")
    print(f"time {(time.perf_counter()-t0)/60:.1f} min", flush=True)


if __name__ == "__main__":
    main()
