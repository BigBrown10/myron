"""gold_reverse2.py — definitive judge validation via git apply -R.

inject: git apply _gold.patch (tree = buggy)
fix:    git apply -R _gold.patch (tree = exactly clean — git does all matching)
grade:  F2P tests must pass.

No SR, no patch algebra, no hand lists. If F2P fails here, the judge/env is
broken for that bug — full stop.
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/gold_reverse2_results.json"


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    p = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
    return p if os.path.isfile(p) else None


def grade_f2p(bug, f2p):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    vpy = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
    if not os.path.isfile(vpy):
        return {"rc": -1, "note": "no-venv"}
    repo = os.path.join(REPOS, bug)
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return {"rc": -1, "note": "target-files-missing"}
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    return {"rc": p.returncode, "passed": int(mp[-1]) if mp else 0,
            "failed": int(mf[-1]) if mf else -1, "out": out[-300:]}


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") == "validated" and r.get("f2p")]
    print(f"gold-reverse v2 (git apply -R): {len(todo)} validated bugs", flush=True)

    results, greens = [], 0
    t0 = time.time()
    for k, (bug, info) in enumerate(todo):
        repo = os.path.join(REPOS, bug)
        vpy = venv_py(bug)
        e = exam[bug]
        f2p = info["f2p"]

        # 1. clean
        run("git checkout -- . && git clean -fd", repo, 60)
        # 2. inject
        gold = os.path.join(repo, "_gold.patch")
        open(gold, "w", encoding="utf-8", errors="replace").write(e["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0:
            results.append({"bug": bug, "verdict": "inject-failed"})
            json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} INJECT-FAILED", flush=True)
            continue
        # verify F2P fails on buggy
        g_buggy = grade_f2p(bug, f2p)
        # 3. fix = reverse-apply
        rc, out = run(f'git apply -R "{gold}"', repo, 120)
        if rc != 0:
            results.append({"bug": bug, "verdict": "reverse-failed", "err": out[-150:]})
            json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} REVERSE-FAILED", flush=True)
            continue
        # 4. grade on fixed (== clean) tree
        g = grade_f2p(bug, f2p)
        solved = g["rc"] == 0 and g.get("passed", 0) > 0
        if solved:
            greens += 1
        results.append({"bug": bug,
                        "verdict": "solved" if solved else "judge-fail",
                        "buggy_grade": g_buggy, "fixed_grade": g})
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} "
              f"{'SOLVED' if solved else 'JUDGE-FAIL'} "
              f"buggy(f={g_buggy.get('failed')}) fixed(p={g.get('passed')},f={g.get('failed')}) "
              f"({(time.time()-t0)/60:.0f}m)", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== GOLD-REVERSE V2: judge validated on {greens}/{len(results)} ====")


if __name__ == "__main__":
    main()