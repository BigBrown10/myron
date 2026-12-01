"""repair_pass.py — post-run pass: retry apply-failed bugs with REAL file content.

The first fix run's dominant failure was apply-failed (hunk context drift).
This pass takes each bug where BOTH fixers failed to apply, and retries with
the current file content inlined, forcing the model to anchor hunks to real
lines. Reads both_fix_results.json, writes repair_results.json.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from rival_referee import ollama_gen
from both_fix import extract_diff, repair_hunk_counts, run, real_content_anchor, EXAM, REPOS

RES_IN = HERE / ".." / "results" / "both_fix_results.json"
OUT = HERE / ".." / "results" / "repair_results.json"


def attempt_with_content(model, bug, e, repo, target_path, src):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = json.loads(ft)
        except Exception:
            ft = []
    ft_names = ", ".join(t.split("::")[-1] if "::" in t else t for t in ft[:8])
    prompt = (
        "You are a software repair engine. Below is the CURRENT content of the "
        "file that needs fixing. Output a single unified diff (git format) that "
        "fixes the issue. ONLY the diff.\n"
        "CRITICAL: context lines in hunks MUST be copied EXACTLY from the "
        "current content below (same whitespace). Line numbers must reference "
        "this actual content. Every hunk needs at least one - or + line.\n\n"
        f"ISSUE:\n{e['problem_statement'][:2000]}\n\n"
        f"FAILING TESTS (names): {ft_names}\n\n"
        f"CURRENT CONTENT of {target_path}:\n{src[:8000]}\n\n"
        "UNIFIED DIFF:")
    raw = ollama_gen(model, prompt, num_predict=4096, think=False)
    diff = extract_diff(raw)
    dbg = {"model": model, "diff_sample": diff[:400]}
    if not diff.strip() or not any(l[:1] in "+-" for l in diff.splitlines()
                                   if not l.startswith(("+++", "---"))):
        return {"model": model, "status": "no-diff"}
    diff = repair_hunk_counts(diff)
    dbg["repaired_sample"] = diff[:400]
    open(os.path.join(repo, "_fix.patch"), "w", encoding="utf-8", errors="replace").write(diff)
    rc, out = run("git apply --3way _fix.patch", repo, 120)
    if rc != 0:
        rc2, out2 = run("git apply --unidiff-zero _fix.patch", repo, 120)
        if rc2 != 0:
            run("git checkout -- . && git clean -fd", repo, 60)
            return {"model": model, "status": "apply-failed",
                    "err": (out + out2)[-250:], **dbg}
    tests = (ft if isinstance(ft, list) else [])[:40]
    if not tests:
        return {"model": model, "status": "applied-no-tests"}
    tcmd = "python -m pytest -x -q " + " ".join("'" + t.replace("'", "") + "'" for t in tests) \
           + " --no-header -p no:cacheprovider"
    rc, out = run(tcmd, repo, 1200)
    mp, mf = re.findall(r"(\d+) passed", out), re.findall(r"(\d+) failed", out)
    passed = int(mp[-1]) if mp else 0
    failed = int(mf[-1]) if mf else -1
    status = "solved" if (failed == 0 and passed > 0) else "tests-failed"
    run("git checkout -- . && git clean -fd", repo, 60)
    return {"model": model, "status": status, "passed": passed, "failed": failed}


def main():
    ref = json.load(open(RES_IN))
    exam = {json.loads(l)["id"]: json.loads(l)
            for l in open(EXAM, encoding="utf-8") if l.strip()}
    todo = []
    for r in ref["rows"]:
        if any(a["status"] == "solved" for a in r["attempts"]):
            continue
        todo.append(r["id"])
    print(f"repair pass: {len(todo)} unsolved bugs", flush=True)

    results, greens = {}, 0
    for k, b in enumerate(todo):
        e = exam.get(b)
        repo = os.path.join(REPOS, b)
        if e is None or not os.path.isdir(repo):
            print(f"[{k+1}] {b[:40]} MISSING"); continue
        run("git checkout -- . && git clean -fd", repo, 60)
        # target the file(s) the referee's consensus shipped (most likely correct)
        ref_row = next((x for x in ref["rows"] if x["id"] == b), None)
        shipped = (ref_row or {}).get("shipped") or []
        per = []
        for model in ["qwen3.5:4b", "gemma2:2b"]:
            done = False
            for target in (shipped[:2] or [None]):
                # read real content of the target file
                src = None
                if target:
                    fp = os.path.join(repo, target)
                    if not os.path.isfile(fp):
                        base = target.split("/")[-1]
                        for root, dirs, files in os.walk(repo):
                            if base in files:
                                fp = os.path.join(root, base); break
                    try:
                        src = open(fp, encoding="utf-8", errors="replace").read()
                    except Exception:
                        src = None
                if src:
                    res = attempt_with_content(model, b, e, repo, target, src)
                else:
                    # no shipped file readable -> plain retry
                    from both_fix import attempt_fix
                    res = attempt_fix(model, b, e, repo)
                per.append(res)
                if res["status"] == "solved":
                    greens += 1
                    done = True
                    break
            if done:
                break
        statuses = [p["status"] for p in per]
        print(f"[{k+1}/{len(todo)}] {b[:44]:44s} {' | '.join(statuses):36s}", flush=True)
        results[b] = {"tier": (ref_row or {}).get("tier"), "attempts": per}
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
    print(f"\n==== REPAIR PASS: {greens}/{len(results)} SOLVED ====")


if __name__ == "__main__":
    main()
