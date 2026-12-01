"""honest_fix.py — the CORRECT grading protocol, finally.

SWE-bench convention the exams imply but no runner ever implemented:
  1. apply the exam's gold patch = INJECT the bug into the clean repo
  2. verify fail_tests now FAIL (bug present) -> else stale, record
  3. solver (SR surgery via Ollama) edits the repo to fix the bug
  4. rerun fail_tests -> pass = SOLVED (honest green)
Tree state: repo returns to clean after each step (venv is external now).

Usage: python honest_fix.py <bug-id> [model]
"""
import ast
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import sr_prompt, parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = os.path.join(os.path.dirname(__file__), "..", "results", "honest_results.json")


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    p = os.path.join("C:/bugdata/venvs", slug, ".venv", "Scripts", "python.exe")
    return p if os.path.isfile(p) else None


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def pytest_cmd(bug, tests, timeout=1200):
    py = venv_py(bug)
    if not py:
        return None, "no-venv"
    # run the whole test FILES containing the targets (node ids may be stale)
    files = sorted({t.split("::")[0] for t in tests if t})
    cmd = f'"{py}" -m pytest -q --no-header -p no:cacheprovider ' + " ".join(
        "'" + f.replace("'", "") + "'" for f in files)
    return cmd, files


def grade(bug, tests, label):
    cmd, info = pytest_cmd(bug, tests)
    if not cmd:
        return {"rc": -1, "out": info}
    rc, out = run(cmd, os.path.join(REPOS, bug), 1500)
    mpass = re.findall(r"(\d+) passed", out)
    mfail = re.findall(r"(\d+) failed", out)
    return {"rc": rc, "passed": int(mpass[-1]) if mpass else 0,
            "failed": int(mfail[-1]) if mfail else 0, "out": out[-600:]}


def fix_with_sr(bug, e, model, ref_row):
    repo = os.path.join(REPOS, bug)
    shipped = ref_row.get("shipped") or []
    for target in shipped[:2]:
        fp = os.path.join(repo, target)
        if not os.path.isfile(fp):
            base = target.split("/")[-1]
            for root, dirs, files in os.walk(repo):
                if base in files:
                    fp = os.path.join(root, base); break
            else:
                continue
        src = open(fp, encoding="utf-8", errors="replace").read()
        raw = ollama_gen(model, sr_prompt(bug, e, target, src), num_predict=3072, think=False)
        blocks = parse_sr(raw)
        if not blocks:
            continue
        ok, msg = apply_sr(repo, target, blocks)
        if ok:
            return target, msg
    return None, "no edit landed"


def main():
    bug = sys.argv[1]
    model = sys.argv[2] if len(sys.argv) > 2 else "qwen3.5:4b"
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    e = exam[bug]
    repo = os.path.join(REPOS, bug)
    tests = parse_tests(e)
    if not tests:
        print("no fail_tests listed"); return

    # 1. inject the bug (apply gold patch = the bug diff)
    run("git checkout -- . && git clean -fd", repo, 60)
    open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8", errors="replace").write(e["patch"])
    rc, out = run("git apply --3way _gold.patch", repo, 120)
    if rc != 0:
        rc2, out2 = run("git apply --unidiff-zero _gold.patch", repo, 120)
        if rc2 != 0:
            print("gold patch (bug injection) failed to apply:", (out + out2)[-200:])
            return
    # 2. verify tests fail with bug present
    g = grade(bug, tests, "buggy")
    print(f"BUGGY TREE: failed={g.get('failed')} passed={g.get('passed')} (expect failed>0)")
    if g.get("failed", 0) == 0:
        # PROTOCOL v2: listed tests stale -> synthesize a minimal repro test from
        # the problem statement, require: fails on buggy tree, passes on clean.
        repro = e.get("problem_statement", "")
        open(os.path.join(os.path.dirname(__file__), "_repro_snippet.py"), "w").write(
            "# repro built from problem statement\n" + repro[:800])
        json.dump({"bug": bug, "verdict": "stale-exam-needs-repro",
                   "note": "listed tests pass even with bug injected"},
                  open(OUT, "w"), indent=1)
        run("git checkout -- . && git clean -fd", repo, 60)
        return
    # 3. solver fixes
    ref = json.load(open(os.path.join(os.path.dirname(__file__), "..", "results", "rival_referee_40.json")))
    ref_row = next((r for r in ref["rows"] if r["id"] == bug), {})
    target, msg = fix_with_sr(bug, e, model, ref_row)
    print(f"solver edit: {msg}")
    if not target:
        json.dump({"bug": bug, "verdict": "no-edit"}, open(OUT, "w"), indent=1)
        run("git checkout -- . && git clean -fd", repo, 60)
        return
    # 4. grade the fix
    g2 = grade(bug, tests, "fixed")
    solved = g2["rc"] == 0 and g2.get("passed", 0) > 0
    verdict = "solved" if solved else "tests-failed"
    print(f"FIXED TREE: {verdict} | passed={g2.get('passed')} failed={g2.get('failed')}")
    print("tail:", g2["out"][-400:])
    json.dump({"bug": bug, "verdict": verdict, "file": target,
               "buggy_failed": g.get("failed"), "fixed_passed": g2.get("passed"),
               "fixed_failed": g2.get("failed")},
              open(OUT, "w"), indent=1)
    run("git checkout -- . && git clean -fd", repo, 60)


if __name__ == "__main__":
    main()
