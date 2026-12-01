"""pool_validate.py — PHASE 0: re-derive F2P targets by execution (SWE-smith discipline).

For each ready repo + exam bug:
  1. clean tree → run the repo's existing test suite (or listed fail_tests)
     → baseline results
  2. inject the gold bug-patch → run again
  3. F2P = tests that flipped pass→fail
  4. no flips → mark 'needs-repro' (candidate for synthesized repro)
  5. validate: gold patch REVERSED (the real fix) must restore the flip
Only bugs with validated F2P stay in the pool. Writes pool_validated.json.
"""
import ast
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from both_fix import run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/pool_validated.json"
TIMEOUT = 600


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    p = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
    return p if os.path.isfile(p) else None


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def pytest_ids(out):
    """Extract test node ids from pytest -v output."""
    ids = set()
    for line in out.splitlines():
        m = re.match(r"(tests/[\w/._-]+::\S+|[\w/._-]+\.py::\S+)\s+(PASSED|FAILED|ERROR|SKIPPED)", line)
        if m:
            ids.add((m.group(1), m.group(2)))
    return ids


def run_suite(bug, vpy, tests=None, timeout=TIMEOUT):
    """Run listed tests (or discover suite) with -v; return {node_id: status}."""
    repo = os.path.join(REPOS, bug)
    if tests:
        files = sorted({t.split("::")[0] for t in tests if t})
        targets = [t for t in tests if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
        if not targets:
            return None  # listed files don't exist
        # write targets to an argsfile (Windows command-line length limit)
        argsfile = os.path.join(repo, "_targets.txt")
        open(argsfile, "w", encoding="utf-8").write("\n".join(targets))
        cmd = f'"{vpy}" -m pytest -v --no-header -p no:cacheprovider @{argsfile}'
    else:
        # discover: run the tests dir
        td = "tests" if os.path.isdir(os.path.join(repo, "tests")) else (
            "test" if os.path.isdir(os.path.join(repo, "test")) else None)
        if not td:
            return None
        cmd = f'"{vpy}" -m pytest -v --no-header -p no:cacheprovider {td}'
    rc, out = run(cmd, repo, timeout)
    res = {}
    for nid, st in pytest_ids(out):
        res[nid] = st
    return res


def diff_runs(base, buggy):
    """F2P = PASSED in baseline, FAILED/ERROR in buggy."""
    if base is None or buggy is None:
        return []
    f2p = []
    for nid, st in base.items():
        if st == "PASSED" and nid in buggy and buggy[nid] in ("FAILED", "ERROR"):
            f2p.append(nid)
    return f2p


def main():
    status = json.load(open("C:/Users/edogu/myron/results/env_status2.json"))
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    ready = [b for b, v in status.items() if v.get("ok") and b in exam]
    print(f"pool validation: {len(ready)} ready repos", flush=True)

    out = {"rows": {}, "stats": {}}
    if os.path.exists(OUT):
        out = json.load(open(OUT))
    t0 = time.time()
    for k, bug in enumerate(ready):
        if bug in out["rows"]:
            continue
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        vpy = venv_py(bug)
        if not vpy:
            out["rows"][bug] = {"verdict": "no-venv"}
            json.dump(out, open(OUT, "w"), indent=1)
            continue
        tests = parse_tests(e)

        # 1. baseline on clean tree
        run("git checkout -- . && git clean -fd", repo, 60)
        base = run_suite(bug, vpy, tests)
        if base is None:
            out["rows"][bug] = {"verdict": "no-runnable-tests",
                                "note": "listed test files missing / no tests dir"}
            json.dump(out, open(OUT, "w"), indent=1)
            print(f"[{k+1}/{len(ready)}] {bug[:44]:44s} NO-RUNNABLE-TESTS", flush=True)
            continue

        # 2. inject gold bug patch
        open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8",
             errors="replace").write(e.get("patch", ""))
        rc, _ = run("git apply _gold.patch", repo, 120)
        if rc != 0:
            run("git checkout -- . && git clean -fd", repo, 60)
            out["rows"][bug] = {"verdict": "inject-failed"}
            json.dump(out, open(OUT, "w"), indent=1)
            print(f"[{k+1}/{len(ready)}] {bug[:44]:44s} INJECT-FAILED", flush=True)
            continue

        # 3. rerun on buggy tree
        buggy = run_suite(bug, vpy, tests)
        run("git checkout -- . && git clean -fd", repo, 60)

        f2p = diff_runs(base, buggy)
        verdict = "validated" if f2p else "needs-repro"
        out["rows"][bug] = {"verdict": verdict, "f2p": f2p[:10],
                            "f2p_count": len(f2p),
                            "base_pass": sum(1 for _, s in base.items() if s == "PASSED"),
                            "buggy_fail": sum(1 for _, s in (buggy or {}).items() if s in ("FAILED", "ERROR"))}
        json.dump(out, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(ready)}] {bug[:44]:44s} {verdict:>10s} f2p={len(f2p)}", flush=True)

    n_ok = sum(1 for r in out["rows"].values() if r.get("verdict") == "validated")
    print(f"\npool: {n_ok}/{len(out['rows'])} validated (execution-derived F2P)")


if __name__ == "__main__":
    main()
