"""both_fix.py — the FIX phase: both eyes attempt patches on agree-bugs.

For each non-flagged bug from rival_referee results:
  1. both fixers (qwen3.5:4b, gemma2:2b) get the bug + grounding, output a diff
  2. extract + repair diff (solve_grader logic), apply to repo
  3. run the failing tests subset
  4. record: solved? / applied? / passed+failed counts
First green wins the bug; both-fail = harder flag (ledger).

Usage: python both_fix.py --referee ../results/rival_referee_40.json --limit 5
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from rival_referee import ollama_gen, PROMPT   # reuse eyes' plumbing

REPOS = "C:/bugdata/repos"
EXAM = HERE / ".." / "exams" / "exam_bugs_hard.jsonl"
FIXERS = ["qwen3.5:4b", "gemma2:2b"]


def extract_diff(text: str) -> str:
    m = re.search(r"```(?:diff)?\s*\n(.*?)```", text, re.S)
    body = m.group(1) if m else text
    lines = body.splitlines()
    start = next((i for i, ln in enumerate(lines)
                  if ln.startswith(("diff --git", "--- a/", "Index: "))), None)
    if start is None:
        return ""
    return "\n".join(lines[start:]) + "\n"


def repair_hunk_counts(diff: str) -> str:
    """Fix hunk headers whose counts don't match their bodies."""
    lines = diff.splitlines()
    out, i = [], 0
    while i < len(lines):
        ln = lines[i]
        h = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", ln)
        if h:
            j = i + 1
            body = []
            while j < len(lines) and not lines[j].startswith(("@@", "diff --git", "--- a/")):
                body.append(lines[j]); j += 1
            old = [b for b in body if b[:1] in "- "]
            new = [b for b in body if b[:1] in "+ "]
            ln = f"@@ -{h.group(1)},{len(old)} +{h.group(3)},{len(new)} @@"
            out.append(ln); out.extend(body); i = j
        else:
            out.append(ln); i += 1
    return "\n".join(out) + "\n"


def run(cmd, cwd, timeout=900):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           timeout=timeout, shell=True)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT"


def real_content_anchor(diff_text, repo):
    """Find the file a failing patch targets and read its REAL current content."""
    m = re.search(r"(?:--- a/|\+\+\+ b/)([^\s]+)", diff_text)
    if not m:
        return None
    path = m.group(1).replace("a/", "", 1).replace("b/", "", 1).replace("\\", "/")
    fp = os.path.join(repo, path)
    if not os.path.isfile(fp):
        base = path.split("/")[-1]
        for root, dirs, files in os.walk(repo):
            if base in files:
                fp = os.path.join(root, base)
                break
        else:
            return None
    try:
        src = open(fp, encoding="utf-8", errors="replace").read()
    except Exception:
        return None
    return path, src


def attempt_fix(model, bug, e, repo):
    """One fixer's patch attempt. Returns dict with status."""
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        # stored as a stringified python list -> parse it safely
        try:
            ft = json.loads(ft)
        except Exception:
            ft = [t.strip() for t in ft.strip("[]").split(",") if t.strip()]
    ft_names = ", ".join(t.split("::")[-1] if "::" in t else t for t in ft[:8])
    prompt = (
        "You are a software repair engine. Output a single unified diff (git format) "
        "that fixes the issue. ONLY the diff, no explanation.\n"
        "STRICT FORMAT RULES: every hunk MUST contain at least one line starting "
        "with '-' or '+'. Minimal context (2-3 lines around changes).\n\n"
        f"ISSUE:\n{e['problem_statement'][:2500]}\n\n"
        f"FAILING TESTS (names): {ft_names}\n\n"
        "RELEVANT CODE (current source near the bug):\n"
        f"{(e['grounding'] or '')[:7000]}\n\n"
        "UNIFIED DIFF:")
    raw = ollama_gen(model, prompt, num_predict=6144, think=False)
    diff = extract_diff(raw)
    if not diff.strip():
        return {"model": model, "status": "no-diff"}
    if not any(l[:1] in "+-" for l in diff.splitlines() if not l.startswith(("+++", "---"))):
        return {"model": model, "status": "no-edit-hunks", "diff": diff[:300]}
    diff = repair_hunk_counts(diff)

    def try_apply(d):
        open(os.path.join(repo, "_fix.patch"), "w", encoding="utf-8", errors="replace").write(d)
        rc, out = run("git apply --3way _fix.patch", repo, 120)
        if rc != 0:
            rc2, out2 = run("git apply --unidiff-zero _fix.patch", repo, 120)
            if rc2 != 0:
                return None, (out + out2)[-250:]
        return True, ""

    applied, err = try_apply(diff)
    if not applied:
        # REPAIR ROUND: inject the REAL current file content, ask for a
        # corrected diff anchored to actual lines. One retry, then give up.
        anchor = real_content_anchor(diff, repo)
        if anchor:
            path, src = anchor
            fix_prompt = (
                "Your previous unified diff did not apply because the context "
                "lines did not match the file. Here is the CURRENT content of "
                f"{path}. Re-emit the corrected unified diff for the same fix, "
                "with context lines copied EXACTLY from this content.\n\n"
                f"CURRENT CONTENT of {path}:\n{src[:7000]}\n\n"
                f"ISSUE (for reference):\n{e['problem_statement'][:1500]}\n\n"
                "UNIFIED DIFF:")
            raw2 = ollama_gen(model, fix_prompt, num_predict=4096, think=False)
            diff2 = extract_diff(raw2)
            if diff2.strip() and any(l[:1] in "+-" for l in diff2.splitlines()
                                     if not l.startswith(("+++", "---"))):
                diff2 = repair_hunk_counts(diff2)
                applied, err = try_apply(diff2)
    if not applied:
        run("git checkout -- . && git clean -fd", repo, 60)
        return {"model": model, "status": "apply-failed", "err": err}
    tests = (e.get("fail_tests") or [])[:40]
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
    ap = argparse.ArgumentParser()
    ap.add_argument("--referee", default=str(HERE / ".." / "results" / "rival_referee_40.json"))
    ap.add_argument("--out", default=str(HERE / ".." / "results" / "both_fix_results.json"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only-tier", default="")
    args = ap.parse_args()

    ref = json.load(open(args.referee))
    exam = {json.loads(l)["id"]: json.loads(l)
            for l in open(EXAM, encoding="utf-8") if l.strip()}
    todo = [r for r in ref["rows"] if not r["flagged"]]
    if args.only_tier:
        todo = [r for r in todo if r.get("tier") == args.only_tier]
    if args.limit:
        todo = todo[:args.limit]
    print(f"fix phase: {len(todo)} agree-bugs, fixers={FIXERS}", flush=True)

    results, greens = [], 0
    t0 = time.time()
    for k, r in enumerate(todo):
        b = r["id"]
        e = exam.get(b)
        repo = os.path.join(REPOS, b)
        if e is None or not os.path.isdir(repo):
            print(f"[{k+1}] {b[:40]} MISSING exam/repo"); continue
        run("git checkout -- . && git clean -fd", repo, 60)
        per = []
        for model in FIXERS:
            res = attempt_fix(model, b, e, repo)
            per.append(res)
            if res["status"] == "solved":
                greens += 1
                break   # first green wins, skip second fixer
        statuses = [p["status"] for p in per]
        print(f"[{k+1}/{len(todo)}] {b[:44]:44s} {' | '.join(statuses):40s} "
              f"({(time.time()-t0)/60:.1f} min)", flush=True)
        results.append({"id": b, "tier": r.get("tier"), "attempts": per})
        json.dump({"rows": results, "greens": greens},
                  open(args.out, "w"), indent=1)
    print(f"\n==== FIX PHASE: {greens}/{len(results)} bugs SOLVED (green tests) ====")


if __name__ == "__main__":
    main()
