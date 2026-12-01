"""coverage_probe.py — the decisive experiment: oracle pass@N on VALIDATED bugs.

For each validated bug (real F2P targets from pool_validate):
  1. inject the bug (gold patch applies — validated!)
  2. sample N patches: {qwen3.5:4b, gemma2:2b} × {temp 0.2, 0.8} × {2 prompt
     variants} = 8 samples/bug (nemotron optional as 9th)
  3. apply each sample (SR), run the F2P tests
  4. record per-sample pass/fail → oracle pass@N per bug

Output: coverage_results.json — the number that decides the swarm question.
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = "C:/Users/edogu/myron/results/coverage_results.json"
N_SAMPLES = 8
ARMS = [("qwen3.5:4b", 0.2), ("qwen3.5:4b", 0.8),
        ("gemma2:2b", 0.2), ("gemma2:2b", 0.8)] * 2  # ×2 = 2 prompt variants


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    p = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
    return p if os.path.isfile(p) else None


def run_f2p(bug, f2p):
    """Run the F2P tests; return (all_pass, out_tail)."""
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    if not vpy:
        return False, "no-venv"
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return False, "no-target-files"
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:60]))
    cmd = f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}'
    rc, out = run(cmd, repo, 900)
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    all_pass = rc == 0 and int(mp[-1]) > 0 if mp else False
    return all_pass, out.strip().splitlines()[-1][:120] if out.strip() else "no-output"


def sample_patch(bug, e, model, temp, variant, files):
    repo = os.path.join(REPOS, bug)
    target = files[0]
    fp = os.path.join(repo, target)
    if not os.path.isfile(fp):
        return None
    src = open(fp, encoding="utf-8", errors="replace").read()
    if variant == 0:
        style = ("Output format:\n### FIND\n<exact lines from the file>\n"
                 "### REPLACE\n<corrected lines>\nMultiple blocks allowed.")
    else:
        style = ("Think step by step about what the bug is, then output:\n"
                 "### FIND\n<exact lines from the file>\n### REPLACE\n<corrected lines>\n"
                 "Keep edits minimal.")
    prompt = (
        f"You are a software repair engineer. File {target} contains a bug.\n\n"
        f"ISSUE:\n{e['problem_statement'][:2500]}\n\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
        f"{style}\nNo other text.")
    raw = ollama_gen(model, prompt, num_predict=2500, think=False, temp=temp)
    return (target, parse_sr(raw)) if raw and "```" not in raw[:5] or True else None


def main():
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    validated = [(b, r) for b, r in pool["rows"].items()
                 if r.get("verdict") == "validated" and r.get("f2p")]
    print(f"coverage probe: {len(validated)} validated bugs × {N_SAMPLES} samples",
          flush=True)

    out = {"bugs": {}}
    if os.path.exists(OUT):
        out = json.load(open(OUT))
    for k, (bug, info) in enumerate(validated):
        if bug in out["bugs"] and out["bugs"][bug].get("done"):
            continue
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        # inject — validated repos: gold patch applies cleanly, use git apply
        run("git checkout -- . && git clean -fd", repo, 60)
        open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8",
             errors="replace").write(e.get("patch", ""))
        rc, _ = run("git apply _gold.patch", repo, 120)
        if rc != 0:
            from batch_green import inject_bug
            injected, files = inject_bug(bug, e.get("patch", ""))
            if not injected:
                print(f"[{k+1}] {bug[:44]} inject-failed (was validated?!)")
                continue
        else:
            # files from the patch's +++ b/ lines
            files = re.findall(r"\+\+\+ b/(\S+)", e.get("patch", ""))
        files = [f for f in files if f.endswith(".py")] or files
        f2p = info["f2p"]
        # verify F2P actually fails on injected tree
        all_pass, tail = run_f2p(bug, f2p)
        if all_pass:
            print(f"[{k+1}] {bug[:44]} F2P PASSES on buggy tree?! skipping")
            continue
        # sample N patches
        samples = []
        oracle_hit = False
        for si, (model, temp) in enumerate(ARMS[:N_SAMPLES]):
            variant = si // len(ARMS)
            got = sample_patch(bug, e, model, temp, variant, files)
            if not got:
                samples.append({"model": model, "temp": temp, "status": "no-blocks"})
                continue
            target, blocks = got
            if not blocks:
                samples.append({"model": model, "temp": temp, "status": "no-blocks"})
                continue
            ok, msg = apply_sr(repo, target, blocks)
            if not ok:
                samples.append({"model": model, "temp": temp, "status": "find-miss"})
                continue
            all_pass, tail = run_f2p(bug, f2p)
            solved = all_pass
            samples.append({"model": model, "temp": temp, "status": "solved" if solved
                            else "tests-failed", "tail": tail})
            if solved:
                oracle_hit = True
            run("git checkout -- . && git clean -fd", repo, 60)
            # re-inject for next sample
            inject_bug(bug, e.get("patch", ""))
        out["bugs"][bug] = {"done": True, "f2p_count": info["f2p_count"],
                            "oracle_hit": oracle_hit, "samples": samples}
        json.dump(out, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(validated)}] {bug[:44]:44s} oracle_pass@N={oracle_hit} "
              f"solved={sum(1 for s in samples if s.get('status')=='solved')}/{len(samples)}",
              flush=True)
    total_oracle = sum(1 for b in out["bugs"].values() if b.get("oracle_hit"))
    print(f"\n==== COVERAGE: oracle pass@N on {total_oracle}/{len(validated)} validated bugs ====")


if __name__ == "__main__":
    main()
