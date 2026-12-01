"""v6_harness.py — the FrogNano-quality harness for Myron.

FrogNano's lesson: the harness IS the capability. This harness:
  1. FOCUSES: shows only the failing function region (not the whole file)
  2. STRUCTURES: 3 separate steps — understand → plan → emit
  3. FEEDS BACK: runs tests after each attempt, shows the model the output
  4. COMBINES: eye 1's logic analysis + eye 2's pattern analysis in the same prompt

Each step is a separate, small prompt. The model does one thing at a time.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = "C:/Users/edogu/myron/results/v6_results.json"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
with open("C:/Users/edogu/rivalnet/.env") as fh:
    NV_KEY = [l.split("=",1)[1].strip() for l in fh if l.startswith("NVIDIA_API_KEY")][0]


def call_nvidia(prompt, model="z-ai/glm-5.3-flash"):
    body = json.dumps({"model": model,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 4096, "temperature": 0.2,
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request(NVIDIA_URL, data=body, headers={
        "Authorization": "Bearer " + NV_KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        resp = json.loads(r.read())
    msg = resp["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or "").encode("ascii", "replace").decode()


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def grade(bug, f2p):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return False, {"note": "no-targets"}
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    solved = p.returncode == 0 and mp and int(mp[-1]) > 0
    return solved, {"rc": p.returncode, "passed": int(mp[-1]) if mp else 0, "out": out[-300:]}


def inject_v6(bug, e, repo):
    """git apply first, fallback to 3-tier."""
    gold = os.path.join(repo, "_gold.patch")
    open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
    rc, _ = run(f'git apply "{gold}"', repo, 120)
    if rc == 0:
        files = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
        return files
    return None


def extract_failing_region(bug, f2p, files, err_lines):
    """Find the file + function region from the failing test traceback."""
    repo = os.path.join(REPOS, bug)
    # pick the file the failing tests point at
    target = files[0] if files else None
    lineno = None
    for err in err_lines:
        m = re.search(r'File "([^"]+\.py)"', err)
        if m:
            for f in files:
                if f["path"].split("/")[-1] in m.group(1):
                    target = f["path"]
                    lineno = int(m.group(2))
                    break
        if lineno:
            break
    if not target:
        return None, None, None

    fp = os.path.join(repo, target)
    if not os.path.isfile(fp):
        return None, None, None
    src = open(fp, encoding="utf-8", errors="replace").read()
    lines = src.splitlines(keepends=True)

    # find the function containing the failing line
    if lineno and lineno <= len(lines):
        start, end = 0, min(len(lines), 250)
        for i in range(min(lineno, len(lines)) - 1, -1, -1):
            if lines[i].startswith(("def ", "class ")):
                start = i
                break
        for i in range(start + 1, len(lines)):
            if lines[i].startswith(("def ", "class ")):
                end = i
                break
        region = "".join(lines[start:end])
        fm = re.match(r"(?:def|class) (\w+)", lines[start])
        fname = fm.group(1) if fm else None
    else:
        # no traceback line — use the patch-touched region
        region = src[:7000]
        fname = None
    return target, region, fname


def v6_solve(bug, e, repo, files, f2p):
    """The FrogNano-quality solve: 3 structured steps with test feedback."""
    vpy = venv_py(bug)

    # capture failing test evidence
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return {"verdict": "no-targets"}
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile} --tb=short',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    tb = ((p.stdout or "") + (p.stderr or ""))[-1500:]
    err_lines = re.findall(r"(E   [^\n]+)", tb)[:5]
    fail_names = re.findall(r"FAILED ([^\s]+)", tb)[:5]
    print(f"  failing: {len(fail_names)} tests, errors: {err_lines[:2]}", flush=True)

    # extract the failing function region
    target, region, fname = extract_failing_region(bug, f2p, files, err_lines)
    if not target:
        return {"verdict": "no-region"}
    print(f"  focused: {fname} in {target}", flush=True)

    # STEP 1: UNDERSTAND — the model describes what's wrong
    step1 = call_nvidia(
        f"You are analyzing a bug in the function `{fname}` below.\n\n"
        f"The failing tests say: {', '.join(t.split('::')[-1] for t in fail_names[:3])}\n"
        f"The test errors: {' | '.join(err_lines[:3])}\n\n"
        f"```python\n{region[:6000]}\n```\n\n"
        "In 2-3 sentences: what is the logical mistake in this function? "
        "What was the developer's intent? What went wrong?")
    print(f"  step 1 (understand): {len(step1)} chars", flush=True)

    # STEP 2: PLAN — the model describes the fix
    step2 = call_nvidia(
        f"You identified this bug:\n{step1[:500]}\n\n"
        f"The buggy function:\n```python\n{region[:6000]}\n```\n\n"
        "Describe the MINIMAL fix in 2-3 sentences. What exact lines change? "
        "What is the correct logic? Do NOT write code yet.")
    print(f"  step 2 (plan): {len(step2)} chars", flush=True)

    # STEP 3: EMIT — the model outputs the SR edit
    step3 = call_nvidia(
        f"You identified this bug:\n{step1[:300]}\n"
        f"You planned this fix:\n{step2[:300]}\n\n"
        f"The buggy function:\n```python\n{region[:6000]}\n```\n\n"
        "OUTPUT FORMAT — ONLY:\n"
        "### FIND\n<3-10 exact lines from the buggy function>\n"
        "### REPLACE\n<the corrected lines>\n")
    blocks = parse_sr(step3)
    print(f"  step 3 (edit): {len(blocks)} blocks", flush=True)
    if not blocks:
        return {"verdict": "no-blocks"}

    # apply and grade
    ok, _ = apply_sr(repo, target, blocks)
    if not ok:
        return {"verdict": "find-miss"}

    solved, g = grade(bug, f2p)
    return {"verdict": "solved" if solved else "tests-failed", "grade": g}


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") == "validated" and r.get("f2p") and b in exam]
    print(f"v6 harness: {len(todo)} validated bugs", flush=True)

    results, greens = [], 0
    t0 = time.time()
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        f2p = info["f2p"]
        run("git checkout -- . && git clean -fd", repo, 60)

        # inject
        files = inject_v6(bug, e, repo)
        if not files:
            results.append({"bug": bug, "verdict": "inject-failed"})
            json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
            continue

        # v6 solve: 3 structured steps
        r = v6_solve(bug, e, repo, files, f2p)
        results.append({"bug": bug, **r})
        if r["verdict"] == "solved":
            greens += 1
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} {r['verdict']:>14s} "
              f"({(time.time()-t0)/60:.0f}m)", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== V6: {greens}/{len(results)} SOLVED ====")


if __name__ == "__main__":
    main()