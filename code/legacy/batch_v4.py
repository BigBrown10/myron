"""batch_v4.py — nemotron + SR surgery (the werkzeug-winning mechanism).

No unified diffs anywhere. Cycle per bug:
  1. inject bug (reverse guards)
  2. read REAL current content of target files
  3. nemotron emits ###FIND/###REPLACE blocks (harness splices = no context
     sequence matching, no hunk math, no corrupt patches)
  4. grade: repro-style check via listed tests on the fixed tree
"""
import ast
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from batch_green import inject_bug
import batch_v3

OUT_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", "results", "batch_v4_results.json")
MODEL = batch_v3.MODEL


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def attempt(bug, e, repo):
    injected, files = inject_bug(bug, e.get("patch", ""))
    if not injected:
        return {"status": "inject-failed"}
    # CODE FILES ONLY: changelogs/docs carry fix-notes, not the bug
    files = [f for f in files if f.endswith(".py")]
    if not files:
        run("git checkout -- . && git clean -fd", repo, 60)
        return {"status": "no-code-files"}
    tests = parse_tests(e)
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    vpy = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
    if not os.path.isfile(vpy):
        run("git checkout -- . && git clean -fd", repo, 60)
        return {"status": "no-venv"}

    results_try = []
    for target in files[:2]:
        fp = os.path.join(repo, target)
        if not os.path.isfile(fp):
            continue
        src = open(fp, encoding="utf-8", errors="replace").read()
        prompt = (
            f"You are a senior software repair engineer. The file {target} "
            "contains a bug (described below). Make the minimal edit(s) that "
            "fix it.\n"
            "OUTPUT FORMAT (mandatory):\n"
            "### FIND\n<exact lines copied from the current content>\n"
            "### REPLACE\n<corrected lines>\n"
            "FIND must copy the file content EXACTLY (whitespace included). "
            "Multiple blocks allowed. No other text.\n\n"
            f"ISSUE:\n{e['problem_statement'][:2500]}\n\n"
            f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in tests[:10])}\n\n"
            f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
            "OUTPUT:")
        raw = batch_v3.call_nemo(prompt)
        blocks = parse_sr(raw)
        if not blocks:
            results_try.append({"target": target, "status": "no-blocks"})
            continue
        ok, msg = apply_sr(repo, target, blocks)
        if not ok:
            results_try.append({"target": target, "status": "find-miss",
                                "msg": msg[:150]})
            continue
        # grade: run the listed tests on the fixed tree
        if not tests:
            results_try.append({"target": target, "status": "applied-no-tests"})
            break
        tcmd = f'"{vpy}" -m pytest -x -q ' + " ".join(
            "'" + t.replace("'", "") + "'" for t in tests[:40]) + \
            " --no-header -p no:cacheprovider"
        rc, out = run(tcmd, repo, 1500)
        # judge sanity: rc=4 or no counts = collection error (env broken),
        # NOT a fix failure
        mp = re.findall(r"(\d+) passed", out)
        mf = re.findall(r"(\d+) failed", out)
        if rc == 4 or (not mp and not mf) or "collected" in out and "error" in out.lower() and not mp:
            results_try.append({"target": target, "status": "env-broken",
                                "out": out[-200:]})
            continue
        passed = int(mp[-1]) if mp else 0
        failed = int(mf[-1]) if mf else -1
        status = "solved" if (failed == 0 and passed > 0) else "tests-failed"
        results_try.append({"target": target, "status": status,
                            "passed": passed, "failed": failed})
        run("git checkout -- . && git clean -fd", repo, 60)
        return {"status": status, "attempts": results_try,
                "passed": passed, "failed": failed}
    run("git checkout -- . && git clean -fd", repo, 60)
    return {"status": "all-targets-failed", "attempts": results_try}


def main():
    v2 = json.load(open("C:/Users/edogu/myron/results/batch_v2_results.json"))
    todo = [r for r in v2["rows"] if r["verdict"] == "tests-failed"]
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    results, greens = [], 0
    if os.path.exists(OUT_JSON):
        prev = json.load(open(OUT_JSON))
        results = prev.get("rows", [])
        greens = prev.get("greens", 0)
        done = {r["bug"] for r in results}
        todo = [r for r in todo if r["bug"] not in done]
    print(f"batch_v4 (nemotron+SR): {len(todo)} bugs", flush=True)
    t0 = time.time()
    for k, r in enumerate(todo):
        b = r["bug"]
        repo = os.path.join(REPOS, b)
        run("git checkout -- . && git clean -fd", repo, 60)
        res = attempt(b, exam[b], repo)
        results.append({"bug": b, "tier": exam[b].get("tier"), **res})
        if res["status"] == "solved":
            greens += 1
        json.dump({"rows": results, "greens": greens}, open(OUT_JSON, "w"),
                  indent=1)
        print(f"[{k+1}/{len(todo)}] {b[:44]:44s} {res['status']:>18s} "
              f"p={res.get('passed','-')} f={res.get('failed','-')}"
              f" ({(time.time()-t0)/60:.0f}m)", flush=True)
    print(f"\n==== BATCH_V4: {greens}/{len(results)} SOLVED ====")


if __name__ == "__main__":
    main()
