"""build_traj_dataset.py - the evidence-backed dataset (post-research pivot).

Training data format: {"prompt": ..., "completion": ..., "id": ...}
  prompt     = the EXACT open-book exam template (issue + failing tests +
               RELEVANT CODE excerpts) - train/exam format match by design
  completion = the real gold patch (unified diff) that passed tests

Source: C:\\bugdata\\corpus_verified.jsonl (110,426 rows, all verified:
each row's patch passed the repo's fail-to-pass tests upstream).

Evidence this is the right format (researched 9 Nov, see NIGHT doc):
  - SWE-RL: issue + code context + gold patch (diff-similarity RL) -> 41% Verified
  - SWE-ZERO: Qwen3-1.7B-Base SFT on real trajectories: 10K=7% 100K=9% 1M=11%
  - Anthropic/Agentless: standard inference is OPEN-BOOK (code shown)
Prose lessons are NOT in this dataset - they move to context (harness).

Rules honored:
  - exam ids NEVER enter training (exam_bugs.jsonl excluded)
  - python only (myron's lane)
  - output APPEND-safe: writes a new file, mutates nothing

Usage: python build_traj_dataset.py [max_rows]
"""
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, r"C:\bugdata\scripts")
from ground_pairs import extract_excerpts  # noqa: E402

POOL = Path(r"C:\bugdata\corpus_verified.jsonl")
OUT = Path(r"C:\bugdata\traj_sft_v2.jsonl")   # v2: loosened caps + multi-file upweight
EXAM_IDS = HERE / "exam_bugs.jsonl"
CONTEXT_EXAM_IDS = HERE / "exam_bugs_context.jsonl"

MAX_PS = 3500        # v2: was 1500 - hard-exam showed the model under-names
MIN_PS = 100         # files; the 14k excluded rows ARE the multi-file lessons
MAX_PATCH = 9000     # v2: was 4000
MIN_PATCH = 100


def exam_ids():
    ids = set()
    for p in (EXAM_IDS, CONTEXT_EXAM_IDS):
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        ids.add(json.loads(line)["id"])
                    except (json.JSONDecodeError, KeyError):
                        pass
    return ids


def build_prompt(problem, fail_tests, grounding):
    # BYTE-IDENTICAL template to exam_context_runner.py so the exam and
    # the training distribution are the same task.
    return ("You are a software repair engine. Given the issue, the failing "
            "tests, and the relevant source code near the bug, output which "
            "file(s) to change and the code change.\n\n"
            f"ISSUE:\n{problem[:1200]}\n\n"
            f"FAILING TESTS: {', '.join((fail_tests or [])[:3])}\n\n"
            "RELEVANT CODE (current source near the bug):\n"
            f"{grounding}\n\n"
            "FIX (name the file(s) and the change):\n")


def main():
    max_rows = int(sys.argv[1]) if len(sys.argv) > 1 else 10**9
    exclude = exam_ids()
    print(f"excluded exam ids: {len(exclude)}", flush=True)

    n_seen = n_lang = n_size = n_noground = n_exam = n_written = 0
    t0 = time.perf_counter()
    with POOL.open(encoding="utf-8") as f, OUT.open("w", encoding="utf-8") as out:
        for line in f:
            if n_written >= max_rows:
                break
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
            ft = r.get("fail_tests") or []
            if not (MIN_PS < len(ps) < MAX_PS and MIN_PATCH < len(patch) < MAX_PATCH):
                n_size += 1
                continue
            g = extract_excerpts(patch)
            if not g:
                n_noground += 1
                continue
            n_files = len(set(re.findall(r"(?:a|b)/([\w./\\-]+\.\w+)", patch)))
            rec = {"id": r["id"],
                   "prompt": build_prompt(ps, ft, g),
                   "completion": patch}
            # v2 UPWEIGHT: multi-file fixes are the documented failure mode
            # (hard exam: both models under-name files; gold averages 2.4).
            # >=2 files -> written twice; >=4 files -> three times.
            reps = 3 if n_files >= 4 else (2 if n_files >= 2 else 1)
            for _ in range(reps):
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n_written += reps
            if n_written % 5000 == 0:
                el = time.perf_counter() - t0
                print(f"  {n_written} written ({n_seen} scanned) "
                      f"[{el/60:.1f} min]", flush=True)

    print(f"\n==== traj dataset ====")
    print(f"scanned {n_seen} | skipped: lang {n_lang}, size {n_size}, "
          f"no-grounding {n_noground}, exam {n_exam}")
    print(f"written: {n_written} -> {OUT}")
    print(f"total time {(time.perf_counter()-t0)/60:.1f} min", flush=True)


if __name__ == "__main__":
    main()
