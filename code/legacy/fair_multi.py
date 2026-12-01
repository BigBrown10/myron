"""fair_multi.py — best-of-N across 4 strong free models on the VALIDATED pool.

For each validated bug (real F2P targets):
  for each fixer in [kimi-k3.1-pro, glm-5.3-flash, nemotron-3-ultra-550b, mistral-1T]:
    - inject bug (git apply — validated path)
    - fixer sees: FULL current file content + failing test names + errors
    - SR edit with retry-on-mismatch (real region re-shown)
    - grade with real F2P tests; round 2 feeds failures back
  oracle = any fixer solved it

The swarm question, answered with the strongest free arms.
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

OUT = "C:/Users/edogu/myron/results/fair_multi_results.json"
URL = "https://integrate.api.nvidia.com/v1/chat/completions"
FIXERS = ["z-ai/glm-5.3-flash",
          "minimaxai/minimax-m3.1-flash",
          "mistralai/mistral-large-4-1t-a52b",
          "nvidia/nemotron-3-ultra-550b-a55b"]


def load_key():
    with open("C:/Users/edogu/rivalnet/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "NVIDIA_API_KEY":
                return value.strip()
    raise RuntimeError("no key")


KEY = load_key()


def call(model, prompt, timeout=900):
    body = json.dumps({"model": model,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        resp = json.loads(r.read())
    msg = resp["choices"][0]["message"]
    raw = (msg.get("content") or msg.get("reasoning_content") or "")
    dt = time.time() - t0
    return raw.encode("ascii", "replace").decode(), dt


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def grade(bug, f2p):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    fails = re.findall(r"FAILED ([^\s]+)", out)
    errs = re.findall(r"(E   [^\n]+)", out)[:5]
    return {"rc": p.returncode, "passed": int(mp[-1]) if mp else 0,
            "failed": int(mf[-1]) if mf else -1,
            "fail_names": fails[:5], "err_lines": errs, "tail": out[-300:]}


def build_prompt(bug, e, target, src, f2p, feedback=""):
    fb = f"\n\nPREVIOUS ATTEMPT FAILURE:\n{feedback}" if feedback else ""
    return (
        f"You are a senior software repair engineer. File {target} contains a bug.\n\n"
        f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in f2p[:8])}\n"
        f"{('Failing test errors: ' + ' | '.join(e.get('err_lines', [])[:3])) if isinstance(e, dict) and e.get('err_lines') else ''}"
        f"{fb}\n\n"
        f"ISSUE:\n{e['problem_statement'][:2500]}\n\n"
        f"===== FULL CURRENT CONTENT of {target} =====\n{src[:60000]}\n\n"
        "OUTPUT FORMAT — end your response with EXACTLY:\n"
        "### FIND\n<3-10 exact lines from CURRENT CONTENT containing the bug>\n"
        "### REPLACE\n<the corrected lines>\n\n"
        "Analyze briefly, then END with the blocks.")


def try_fixer(model, bug, e, repo, files, f2p, g_prev):
    """One fixer's attempt(s). Returns dict."""
    target = next((t for t in f2p if os.path.isfile(
        os.path.join(repo, t.split("::")[0]))), None)
    tfile = target.split("::")[0] if target else files[0]
    if not os.path.isfile(os.path.join(repo, tfile)):
        tfile = next((f for f in files if f.endswith(".py") and
                      os.path.isfile(os.path.join(repo, f))), files[0])
    fp = os.path.join(repo, tfile)
    if not os.path.isfile(fp):
        return {"model": model, "status": "no-target"}
    src = open(fp, encoding="utf-8", errors="replace").read()
    prompt = build_prompt(bug, e, tfile, src, f2p,
                          feedback="; ".join(g_prev.get("fail_names", [])[:3]) if g_prev else "")
    try:
        raw, dt = call(model, prompt)
    except Exception as exc:
        return {"model": model, "status": f"call-failed: {str(exc)[:80]}"}
    print(f"    {model.split('/')[-1]}: {len(raw)} chars in {dt:.0f}s", flush=True)
    blocks = parse_sr(raw)
    if not blocks:
        return {"model": model, "status": "no-blocks", "raw_len": len(raw)}
    # apply with one retry per block on mismatch
    applied = 0
    for f, rp in blocks:
        ok, _ = apply_sr(repo, tfile, [(f, rp)])
        if not ok and f.strip():
            first = f.strip().splitlines()[0].strip()[:60]
            i = src.find(first)
            if i >= 0:
                region = src[max(0, i-150):i+500]
                retry_prompt = (f"Your FIND did not match exactly. Actual region:\n{region}\n\n"
                                f"Re-emit:\n### FIND\n<exact lines>\n### REPLACE\n<corrected>")
                try:
                    raw2, _ = call(model, retry_prompt)
                    b2 = parse_sr(raw2)
                    if b2:
                        ok, _ = apply_sr(repo, tfile, b2[:1])
                except Exception:
                    pass
            if ok:
                applied += 1
        else:
            applied += 1
    if applied == 0:
        return {"model": model, "status": "apply-failed"}
    g = grade(bug, f2p)
    solved = g["rc"] == 0 and g["passed"] > 0
    return {"model": model, "status": "solved" if solved else "tests-failed",
            "grade": g, "applied": applied}


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") == "validated" and r.get("f2p")]
    results, solved_count = [], 0
    if os.path.exists(OUT):
        prev = json.load(open(OUT))
        results = prev.get("rows", [])
        solved_count = prev.get("solved_bugs", 0)
        done = {r["bug"] for r in results}
        todo = [(b, r) for b, r in todo if b not in done]

    t0 = time.time()
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        f2p = info["f2p"]
        run("git checkout -- . && git clean -fd", repo, 60)
        # inject via git apply (validated path)
        gold = os.path.join(repo, "_gold.patch")
        open(gold, "w", encoding="utf-8", errors="replace").write(e["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0:
            results.append({"bug": bug, "verdict": "inject-failed"})
            json.dump({"rows": results, "solved_bugs": solved_count},
                      open(OUT, "w"), indent=1)
            continue
        g0 = grade(bug, f2p)
        print(f"[{k+1}/{len(todo)}] {bug[:44]} buggy: {g0['failed']} failed", flush=True)

        files = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
        files = [f for f in files if f.endswith(".py")] or files
        bug_solved = False
        attempts = []
        g_prev = g0
        for model in FIXERS:
            if bug_solved:
                break
            res = try_fixer(model, bug, e, repo, files, f2p, g_prev)
            attempts.append(res)
            print(f"    -> {res['status']}", flush=True)
            if res["status"] == "solved":
                bug_solved = True
                solved_count += 1
            elif res.get("grade"):
                g_prev = res["grade"]
            # reset to buggy state between fixers
            run("git checkout -- . && git clean -fd", repo, 60)
            run(f'git apply "{gold}"', repo, 120)
        results.append({"bug": bug, "solved": bug_solved, "attempts": attempts,
                        "f2p_count": info["f2p_count"]})
        if bug_solved:
            pass
        json.dump({"rows": results, "solved_bugs": solved_count},
                  open(OUT, "w"), indent=1)
        print(f"  => bug {'SOLVED' if bug_solved else 'UNSOLVED'} by swarm "
              f"({(time.time()-t0)/60:.0f}m)", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== FAIR MULTI: swarm solved {solved_count}/{len(results)} validated bugs ====")


if __name__ == "__main__":
    main()