"""fair_ds_test.py — the FAIR test: full context + test evidence + feedback loop.

Per bug (validated pool):
  1. inject (git apply), capture failing test names + error output
  2. DeepSeek gets: FULL current file content + failing tests + errors
  3. SR edit (retry on mismatch with real region re-shown)
  4. grade F2P. If fail → round 2 with the new failure fed back. 2 rounds max.
"""
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/fair_ds_results.json"
URL = "https://api.tokenlab.amd.com/v1/chat/completions"
MODEL = "DeepSeek-V4.1-Flash"


def load_key():
    with open("C:/Users/edogu/rivalnet/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "AMD_API_KEY":
                return value.strip()
    raise RuntimeError("no key")


def call_ds(prompt):
    body = json.dumps({"model": MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Authorization": "Bearer " + load_key(),
        "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.loads(r.read())
    return (resp["choices"][0]["message"].get("content") or "")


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
    # extract failing test ids + short errors for feedback
    fails = re.findall(r"FAILED ([^\s]+)", out)
    errs = re.findall(r"(E   [^\n]+)", out)[:6]
    return {"rc": p.returncode, "passed": int(mp[-1]) if mp else 0,
            "failed": int(mf[-1]) if mf else -1,
            "fail_names": fails[:6], "err_lines": errs, "tail": out[-400:]}


import subprocess  # noqa: E402


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") == "validated" and r.get("f2p")]
    print(f"fair DeepSeek test: {len(todo)} validated bugs", flush=True)

    results, greens = [], 0
    if os.path.exists(OUT):
        prev = json.load(open(OUT))
        results = prev.get("rows", [])
        greens = prev.get("greens", 0)
        done = {r["bug"] for r in results}
        todo = [(b, r) for b, r in todo if b not in done]

    t0 = time.time()
    for k, (bug, info) in enumerate(todo):
        repo = os.path.join(REPOS, bug)
        e = exam[bug]
        f2p = info["f2p"]

        # 1. inject
        run("git checkout -- . && git clean -fd", repo, 60)
        gold = os.path.join(repo, "_gold.patch")
        open(gold, "w", encoding="utf-8", errors="replace").write(e["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0:
            results.append({"bug": bug, "verdict": "inject-failed"})
            json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
            continue

        # 2. capture failing evidence
        g0 = grade(bug, f2p)
        print(f"[{k+1}] {bug[:40]} buggy: {g0['failed']} failed", flush=True)

        # 3. rounds
        solved = False
        feedback = ""
        for rnd in range(1, 3):
            # pick the file: the one the F2P tests live in (first target)
            target = next((t for t in f2p if os.path.isfile(
                os.path.join(repo, t.split("::")[0]))), None)
            tfile = target.split("::")[0] if target else None
            if not tfile or not os.path.isfile(os.path.join(repo, tfile)):
                break
            src = open(os.path.join(repo, tfile), encoding="utf-8",
                       errors="replace").read()
            fail_evidence = (f"Failing tests: {', '.join(g0['fail_names'][:5])}\n"
                             f"Errors:\n" + "\n".join(g0["err_lines"]) +
                             (f"\nPrevious attempt failure:\n{feedback}" if feedback else ""))
            prompt = (
                f"You are a senior software repair engineer. File {tfile} in this "
                "repo contains a bug that makes the tests below fail.\n\n"
                f"{fail_evidence}\n\n"
                f"===== FULL CURRENT CONTENT of {tfile} ({len(src)} chars) =====\n"
                f"{src[:60000]}\n\n"
                "OUTPUT FORMAT — end your response with EXACTLY:\n"
                "### FIND\n<3-10 exact lines from CURRENT CONTENT containing the bug>\n"
                "### REPLACE\n<the corrected lines>\n\n"
                "Analyze first if needed, but the response MUST end with the blocks.")
            raw = call_ds(prompt)
            blocks = parse_sr(raw)
            print(f"  round {rnd}: {len(blocks)} blocks from {len(raw)} chars", flush=True)
            if not blocks:
                feedback = f"round {rnd}: no usable edit emitted"
                continue
            applied_any = False
            for f, rp in blocks:
                ok, msg = apply_sr(repo, tfile, [(f, rp)])
                if ok:
                    applied_any = True
                else:
                    # retry: re-show the actual region around the first FIND line
                    first_line = f.strip().splitlines()[0] if f.strip() else ""
                    i = src.find(first_line.strip())
                    if i >= 0:
                        region = src[max(0, i-200):i+600]
                        retry_prompt = (
                            f"Your FIND block did not match the file exactly. The actual "
                            f"region looks like:\n{region}\n\nRe-emit the edit:\n"
                            f"### FIND\n<exact lines from the region above>\n"
                            f"### REPLACE\n<corrected lines>")
                        raw2 = call_ds(retry_prompt)
                        blocks2 = parse_sr(raw2)
                        if blocks2:
                            ok2, _ = apply_sr(repo, tfile, blocks2[:1])
                            if ok2:
                                applied_any = True
            if not applied_any:
                feedback = f"round {rnd}: edits failed to apply"
                continue
            g = grade(bug, f2p)
            print(f"  round {rnd} grade: p={g['passed']} f={g['failed']}", flush=True)
            if g["rc"] == 0 and g["passed"] > 0:
                solved = True
                break
            feedback = f"round {rnd}: {g['failed']} tests still failing: " + \
                ", ".join(g["fail_names"][:3])

        results.append({"bug": bug, "verdict": "solved" if solved else "not-solved",
                        "rounds": rnd})
        if solved:
            greens += 1
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} "
              f"{'SOLVED' if solved else 'NOT-SOLVED'} "
              f"({(time.time()-t0)/60:.0f}m)", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== FAIR DS: {greens}/{len(results)} SOLVED ====")


if __name__ == "__main__":
    main()