"""sr_fix.py — SEARCH/REPLACE fixer (the Leaf lesson: models write edits, harness does surgery).

Instead of asking for unified diffs (which models corrupt ~100% of the time
tonight), the model outputs:

###FIND
<exact lines from the current file>
###REPLACE
<new lines>

The harness locates FIND text in the real file (exact match, then fuzzy
whitespace-normalized match), splices REPLACE in place, writes the file.
No diffs, no line numbers, no hunk math -> no corrupt patches, no drift.

Runs on the same 30-bug agree-set, same grader (apply->tests->green).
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

# self-contained constants (was: from both_fix import ... — legacy module)
REPOS = "C:/bugdata/repos"
EXAM = HERE / ".." / "exams" / "exam_bugs_hard.jsonl"


def run(cmd, cwd, timeout=900):
    """Shell helper: returns (returncode, combined output)."""
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           timeout=timeout, shell=True)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT"

OUT = HERE / ".." / "results" / "sr_fix_results.json"
FIXERS = ["qwen3.5:4b", "gemma2:2b"]


def parse_sr(text):
    """Parse ###FIND/###REPLACE blocks. Returns list of (find, replace)."""
    blocks = []
    parts = re.split(r"#{3,}\s*(FIND|REPLACE|SEARCH)\s*#{0,}", text)
    # simpler robust parse: find all FIND sections followed by REPLACE
    pattern = re.compile(
        r"(?:#{3,}|\`{3,})?\s*FIND\s*(?:#{3,}|\`{3,})?\s*\n(.*?)\n"
        r"(?:#{3,}|\`{3,})?\s*REPLACE\s*(?:#{3,}|\`{3,})?\s*\n(.*?)(?=\n(?:#{3,}|\`{3,})?\s*(?:FIND|REPLACE)|$)",
        re.S | re.I)
    def clean(s):
        # strip markdown fences AND trailing model chatter the model appends
        # inside FIND/REPLACE (e.g. "```\n\nWait no, that's wrong...")
        s = re.sub(r"^\s*```(?:\w+)?\s*\n?", "", s)
        # cut at first fence-closer followed by anything non-code
        m = re.search(r"\n?```\s*(\n|$)", s)
        if m and m.start() > 0:
            # keep content only if the fence-closer is at the very end
            if s[m.end():].strip():
                s = s[:m.start()]
            else:
                s = s[:m.start()]
        s = re.sub(r"\n?```\s*$", "", s)
        # drop trailing chatty sentences after the last code line (heuristic:
        # prose lines that end with period+space or start with "Wait"/"Hmm"/"Actually")
        lines = s.splitlines()
        while lines and (lines[-1].strip().startswith(("Wait", "Hmm", "Actually", "Let me", "I "))
                         or lines[-1].strip().endswith(("wrong", "sorry."))):
            lines.pop()
        return "\n".join(lines)
    for m in pattern.finditer(text):
        f, r = clean(m.group(1)), clean(m.group(2))
        if f.strip():
            blocks.append((f, r))
    return blocks


def apply_sr(repo, target_path, blocks):
    """Apply find/replace blocks to a file. Returns (ok, msg)."""
    fp = os.path.join(repo, target_path)
    if not os.path.isfile(fp):
        base = target_path.split("/")[-1]
        for root, dirs, files in os.walk(repo):
            if base in files:
                fp = os.path.join(root, base)
                break
        else:
            return False, f"file not found: {target_path}"
    src = open(fp, encoding="utf-8", errors="replace").read()
    orig = src
    for find, replace in blocks:
        if find.strip() == "":
            continue
        if find in src:
            src = src.replace(find, replace, 1)
        else:
            # fuzzy match ladder:
            #  1. whitespace-normalized equality per window
            #  2. model's FIND is a truncated PREFIX of a window (models often
            #     cut long type annotations) -> match by prefix, replace window
            norm = lambda s: re.sub(r"\s+", " ", s.strip())
            lines_src = src.splitlines(keepends=True)
            find_lines = find.splitlines()
            find_norm = norm(find)
            hit = False
            for i in range(len(lines_src) - len(find_lines) + 1):
                window = lines_src[i:i + len(find_lines)]
                if norm("".join(window)) == find_norm:
                    src = "".join(lines_src[:i]) + replace + "\n" + "".join(lines_src[i + len(find_lines):])
                    hit = True
                    break
            if not hit:
                # prefix match: every FIND line must match the START of the
                # corresponding window line (first-line anchor + count match)
                for i in range(len(lines_src) - len(find_lines) + 1):
                    window = lines_src[i:i + len(find_lines)]
                    ok = True
                    for fl, wl in zip(find_lines, window):
                        fln, wln = fl.strip(), wl.strip()
                        if fln and not wln.startswith(fln[:min(len(fln), 40)]):
                            ok = False
                            break
                    if ok and any(w.strip() for w in window):
                        src = "".join(lines_src[:i]) + replace + "\n" + "".join(lines_src[i + len(find_lines):])
                        hit = True
                        break
            if not hit:
                return False, f"FIND block not found in {target_path}: {find[:80]!r}"
    open(fp, "w", encoding="utf-8", errors="replace").write(src)
    return True, f"applied {len(blocks)} edit(s) to {target_path} ({len(orig)}->{len(src)} chars)"


def sr_prompt(bug, e, target_path, src):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            import ast as _ast
            ft = _ast.literal_eval(ft)
        except Exception:
            ft = []
    ft_names = ", ".join(t.split("::")[-1] if "::" in t else t for t in (ft if isinstance(ft, list) else [])[:8])
    return (
        "You are a software repair engine. Below is the CURRENT content of the file "
        f"to fix ({target_path}). Make the minimal edit(s) that fix the issue.\n\n"
        "OUTPUT FORMAT (mandatory):\n"
        "### FIND\n<exact lines copied from the current content>\n"
        "### REPLACE\n<new lines>\n"
        "Repeat the block for each edit. FIND text must be copied EXACTLY "
        "(whitespace included) from the current content. Keep edits minimal.\n\n"
        f"ISSUE:\n{e['problem_statement'][:2000]}\n\n"
        f"FAILING TESTS: {ft_names}\n\n"
        f"CURRENT CONTENT of {target_path}:\n{src[:8000]}\n\n"
        "OUTPUT:")


def attempt(model, bug, e, repo, ref_row):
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
        try:
            src = open(fp, encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        raw = ollama_gen(model, sr_prompt(bug, e, target, src), num_predict=3072, think=False)
        blocks = parse_sr(raw)
        if not blocks:
            return {"model": model, "status": "no-blocks", "sample": raw[:300]}
        ok, msg = apply_sr(repo, target, blocks)
        if not ok:
            return {"model": model, "status": "find-miss", "msg": msg[:200]}
        # run the failing tests
        ft = e.get("fail_tests") or []
        if isinstance(ft, str):
            try:
                import ast as _ast
                ft = _ast.literal_eval(ft)
            except Exception:
                ft = []
        tests = (ft if isinstance(ft, list) else [])[:40]
        if not tests:
            return {"model": model, "status": "applied-no-tests"}
        # use the repo's own venv python if present (env_setup product)
        vpy = os.path.join(repo, ".venv-rival", "Scripts", "python.exe")
        py_cmd = f'"{vpy}"' if os.path.isfile(vpy) else "python"
        tcmd = py_cmd + " -m pytest -x -q " + " ".join("'" + t.replace("'", "") + "'" for t in tests) \
               + " --no-header -p no:cacheprovider"
        rc, out = run(tcmd, repo, 1200)
        mp, mf = re.findall(r"(\d+) passed", out), re.findall(r"(\d+) failed", out)
        passed, failed = (int(mp[-1]) if mp else 0), (int(mf[-1]) if mf else -1)
        status = "solved" if (failed == 0 and passed > 0) else "tests-failed"
        run("git checkout -- . && git clean -fd", repo, 60)
        return {"model": model, "status": status, "passed": passed, "failed": failed, "file": target}
    return {"model": model, "status": "no-target"}


def main():
    ref = json.load(open(HERE / ".." / "results" / "rival_referee_40.json"))
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    ref_by_id = {r["id"]: r for r in ref["rows"]}
    # all 30 agree-bugs (skip 10 flagged ones which have no consensus files)
    todo = [r for r in ref["rows"] if not r["flagged"]]
    print(f"SR fix phase: {len(todo)} agree-bugs, fixers={FIXERS}", flush=True)
    results, greens = [], 0
    t0 = time.time()
    for k, r in enumerate(todo):
        b = r["id"]
        e, repo = exam.get(b), os.path.join(REPOS, b)
        if e is None or not os.path.isdir(repo):
            print(f"[{k+1}] {b[:40]} MISSING"); continue
        run("git checkout -- . && git clean -fd", repo, 60)
        per = []
        for model in FIXERS:
            res = attempt(model, b, e, repo, ref_by_id.get(b, {}))
            per.append(res)
            if res["status"] == "solved":
                greens += 1
                break
        statuses = [p["status"] for p in per]
        print(f"[{k+1}/{len(todo)}] {b[:44]:44s} {' | '.join(statuses):34s} "
              f"({(time.time()-t0)/60:.1f}m)", flush=True)
        results.append({"id": b, "tier": r.get("tier"), "attempts": per})
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
    print(f"\n==== SR FIX: {greens}/{len(results)} SOLVED ====")


if __name__ == "__main__":
    main()
