"""gate_repros.py — validate the 8 synthesized repros through the F2P gate.

For each needs-repro bug with a synthesized repro:
  1. inject (git apply — needs-repro bugs have working gold patches)
  2. run the repro → must FAIL (bug present)
  3. git apply -R (restore clean) → run again → must PASS
  4. both → the repro is a VALIDATED target; the bug joins the gradeable pool
Output: gated_repros.json
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/gated_repros.json"


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def run_repro(bug, repro_code):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    rp = os.path.join(repo, "_repro_test.py")
    open(rp, "w", encoding="utf-8", newline="\n").write(repro_code)
    p = subprocess.run(f'"{vpy}" _repro_test.py', cwd=repo, capture_output=True,
                       text=True, shell=True, timeout=300)
    out = (p.stdout or "") + (p.stderr or "")
    return ("repro-pass" in out), out.strip().splitlines()[-1][:120] if out.strip() else ""


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    exp = json.load(open("C:/Users/edogu/myron/results/expand_results.json"))

    todo = []
    for bug, r in pool["rows"].items():
        if r.get("verdict") != "needs-repro":
            continue
        repro = exp.get(bug, {}).get("repro")
        if repro:
            todo.append((bug, repro))
    print(f"gating: {len(todo)} synthesized repros", flush=True)

    out = {"gated": {}, "failed": {}}
    if os.path.exists(OUT):
        out = json.load(open(OUT))
    t0 = time.time()
    for k, (bug, repro) in enumerate(todo):
        repo = os.path.join(REPOS, bug)
        vpy = venv_py(bug)
        if not os.path.isfile(vpy):
            out["failed"][bug] = "no-venv"
            continue
        # 1. inject
        run("git checkout -- . && git clean -fd", repo, 60)
        gold = os.path.join(repo, "_gold.patch")
        open(gold, "w", encoding="utf-8", newline="").write(exam[bug]["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0:
            out["failed"][bug] = "inject-failed"
            json.dump(out, open(OUT, "w"), indent=1)
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} INJECT-FAILED", flush=True)
            continue
        # 2. repro must FAIL on buggy
        passes_buggy, tail = run_repro(bug, repro)
        # 3. reverse to clean, repro must PASS
        rc, _ = run(f'git apply -R "{gold}"', repo, 120)
        passes_clean, tail2 = run_repro(bug, repro)
        gated = (not passes_buggy) and passes_clean
        if gated:
            out["gated"][bug] = {"repro": repro, "buggy_fail_tail": tail,
                                 "verified": True}
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} GATED ✓ "
                  f"(buggy fails / clean passes)", flush=True)
        else:
            out["failed"][bug] = {"buggy_passes": passes_buggy,
                                  "clean_fails": not passes_clean,
                                  "tail": tail}
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} "
                  f"NOT-GATED (buggy={passes_buggy}, clean={passes_clean})",
                  flush=True)
        json.dump(out, open(OUT, "w"), indent=1)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== GATED: {len(out['gated'])}/{len(todo)} repros validated ====")


if __name__ == "__main__":
    
    main()