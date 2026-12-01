"""nemo_fix.py — nemotron-30B as FIXER on a diagnostic batch of 5 bugs.

Purpose: isolate whether 0/55 greens is a capability wall (small fixers) or a
structural one (repo/test setup). If the 30B teacher can't green one, the
pipeline's grading path is suspect. If it CAN, small models are the wall and
the harvest loop is justified.
Batch: 1 tests-failed (closest), 3 apply-failed, 1 no-diff.
The NVIDIA key is read from .env at runtime (never stored in this file).
"""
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
from both_fix import extract_diff, repair_hunk_counts, run, EXAM, REPOS

RES = "C:/Users/edogu/myron/results/"
URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
OUT = HERE / ".." / "results" / "nemo_fix_results.json"


def load_key():
    # read key from the .env file in the rivalnet project dir
    env_path = Path("C:/Users/edogu/rivalnet/.env")
    if not env_path.exists():
        env_path = HERE / ".env"
    with open(env_path) as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "NVIDIA_API_KEY":
                return value.strip()
    raise RuntimeError("NVIDIA_API_KEY missing from .env")


BATCH = [
    "agronholm__exceptiongroup.0b4f4937.combine_module__lvq30r88",  # tests-failed x2
    "pandas-dev__pandas-49212",        # apply-failed x4
    "qiskit__qiskit-11432",            # apply-failed x3
    "pallets__werkzeug-2995",          # apply-failed
    "Project-MONAI__MONAI.a09c1f08.lm_rewrite__sul251l3",  # tests-failed
]


def call_nemo(prompt, key):
    body = json.dumps({"model": MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2,
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                out = json.loads(r.read())
            msg = out["choices"][0]["message"]
            c = msg.get("content") or ""
            if not c.strip():
                c = msg.get("reasoning_content") or ""
            return c.encode("ascii", "replace").decode()
        except Exception as exc:
            if attempt == 2:
                return "__ERROR__ " + str(exc)
            time.sleep(8)
    return "__ERROR__"


def build_prompt(bug, e, repo):
    ref = json.load(open(RES + "rival_referee_40.json"))
    shipped = next((r.get("shipped") for r in ref["rows"] if r["id"] == bug), [])
    anchor_text = ""
    for target in shipped[:2]:
        fp = os.path.join(repo, target)
        if not os.path.isfile(fp):
            base = target.split("/")[-1]
            for root, dirs, files in os.walk(repo):
                if base in files:
                    fp = os.path.join(root, base)
                    break
        try:
            src = open(fp, encoding="utf-8", errors="replace").read()
            anchor_text += "\n\n===== CURRENT CONTENT of %s =====\n%s" % (target, src[:6000])
        except Exception:
            pass
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = json.loads(ft)
        except Exception:
            ft = []
    ft_names = ", ".join(t.split("::")[-1] if "::" in t else t for t in ft[:10])
    prompt = (
        "You are an expert software repair engine. Produce a unified diff "
        "(git format) fixing the issue. ONLY the diff, no prose.\n"
        "Rules: hunks' context lines must be copied EXACTLY from the current "
        "file content shown below; correct line numbers; every hunk has at "
        "least one - or + line.\n\n"
        "ISSUE:\n" + e["problem_statement"][:3000] + "\n\n"
        "FAILING TESTS: " + ft_names + "\n"
        + anchor_text[:12000] + "\n\n"
        "UNIFIED DIFF:")
    return prompt, ft


def attempt(bug, e, repo, key):
    prompt, ft = build_prompt(bug, e, repo)
    raw = call_nemo(prompt, key)
    diff = extract_diff(raw)
    dbg = {"sample": diff[:400]}
    if not diff.strip() or not any(l[:1] in "+-" for l in diff.splitlines()
                                   if not l.startswith(("+++", "---"))):
        return {"status": "no-diff", **dbg}
    diff = repair_hunk_counts(diff)
    open(os.path.join(repo, "_fix.patch"), "w", encoding="utf-8", errors="replace").write(diff)
    rc, out = run("git apply --3way _fix.patch", repo, 120)
    if rc != 0:
        rc2, out2 = run("git apply --unidiff-zero _fix.patch", repo, 120)
        if rc2 != 0:
            run("git checkout -- . && git clean -fd", repo, 60)
            return {"status": "apply-failed", "err": (out + out2)[-250:], **dbg}
    tests = (ft if isinstance(ft, list) else [])[:40]
    if not tests:
        return {"status": "applied-no-tests", **dbg}
    tcmd = "python -m pytest -x -q " + " ".join("'" + t.replace("'", "") + "'" for t in tests) \
           + " --no-header -p no:cacheprovider"
    rc, out = run(tcmd, repo, 1200)
    mp, mf = re.findall(r"(\d+) passed", out), re.findall(r"(\d+) failed", out)
    passed, failed = (int(mp[-1]) if mp else 0), (int(mf[-1]) if mf else -1)
    status = "solved" if (failed == 0 and passed > 0) else "tests-failed"
    run("git checkout -- . && git clean -fd", repo, 60)
    return {"status": status, "passed": passed, "failed": failed, **dbg}


def main():
    key = load_key()
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    results, greens = {}, 0
    for k, b in enumerate(BATCH):
        e, repo = exam[b], os.path.join(REPOS, b)
        run("git checkout -- . && git clean -fd", repo, 60)
        t0 = time.time()
        r = attempt(b, e, repo, key)
        if r["status"] == "solved":
            greens += 1
        results[b] = r
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
        print("[%d/5] %-44s %14s p=%s f=%s (%.0fs)" % (
            k + 1, b[:44], r["status"], r.get("passed", "-"),
            r.get("failed", "-"), time.time() - t0), flush=True)
    print("\n==== NEMOTRON FIX: %d/5 ====" % greens)


if __name__ == "__main__":
    main()
