"""batch_v3.py — rerun the 31 tests-failed bugs from batch_v2 with nemotron-3.5-super-vl-120b as fixer.
Same pipeline (inject → repro → fix → grade), checker: the strong model.
Checkpointed: skips bugs already in results."""
import ast
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rival_referee import ollama_gen
from both_fix import run, EXAM, REPOS, repair_hunk_counts

OUT_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", "results", "batch_v3_results_v2.json")
MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
URL = "https://integrate.api.nvidia.com/v1/chat/completions"


def load_key():
    with open("C:/Users/edogu/rivalnet/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "NVIDIA_API_KEY":
                return value.strip()
    raise RuntimeError("key missing")


KEY = load_key()


def call_nemo(prompt):
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 8192,
        "temperature": 0.2,
        "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request(URL, data=body,
                                 headers={"Authorization": "Bearer " + KEY,
                                          "Content-Type": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                d = json.loads(r.read())
            msg = d["choices"][0]["message"]
            c = msg.get("content") or ""
            if not c:
                c = msg.get("reasoning_content") or ""
            return c[:4000]
        except Exception as exc:
            if attempt == 2:
                return "__ERROR__ " + str(exc)
            time.sleep(8)
    return "__ERROR__"


def parse_diff(text):
    import re
    m = re.search(r"```(?:diff)?\s*\n(.*?)```", text, re.S)
    body = m.group(1) if m else text
    lines = body.splitlines()
    start = next((i for i, ln in enumerate(lines)
                  if ln.startswith(("diff --git", "--- a/", "Index: "))), None)
    if start is None:
        return ""
    return "\n".join(lines[start:])


def attempt(bug, e, repo):
    # INJECT the bug first: loosen the strict guards back to the buggy state
    # (repos are post-fix checkouts; without injection, fix-diffs can't apply)
    from batch_green import inject_bug
    injected, files = inject_bug(bug, e.get("patch", ""))
    if not injected:
        return {"status": "inject-failed"}
    # REAL FILE CONTENT: read the post-injection state of the target files.
    # The exam grounding is stale (built at exam time); diffs against it
    # never apply. The model must see the code as it exists NOW.
    real = ""
    for path in files[:2]:
        fp = os.path.join(repo, path)
        if os.path.isfile(fp):
            src = open(fp, encoding="utf-8", errors="replace").read()
            real += f"\n\n===== CURRENT CONTENT of {path} =====\n{src[:7000]}"
    prompt = (
        "You are a senior software repair engineer. Output a single unified diff "
        "(git format) that fixes the issue. ONLY the diff, no prose.\n"
        "CRITICAL: context lines must be copied EXACTLY from the CURRENT CONTENT "
        "below (the code as it exists right now, including its bug).\n\n"
        f"ISSUE:\n{e['problem_statement'][:3000]}\n\n"
        f"FAILING TESTS: {', '.join((e.get('fail_tests') or [])[:12])}\n"
        f"{real[:14000]}\n\n"
        "UNIFIED DIFF:")
    raw = call_nemo(prompt)
    diff = parse_diff(raw)
    if not diff.strip():
        return {"status": "no-diff", "sample": diff[:400]}
    diff = repair_hunk_counts(diff)
    open(os.path.join(repo, "_fix.patch"), "w",
         encoding="utf-8", errors="replace").write(diff)
    rc, out = run("git apply --3way _fix.patch", repo, 120)
    if rc != 0:
        return {"status": "apply-failed", "err": out[-250:]}
    tests = (e.get("fail_tests") or [])[:40]
    if not tests:
        run("git checkout -- . && git clean -fd", repo, 60)
        return {"status": "applied-no-tests"}
    tcmd = "python -m pytest -x -q " + " ".join(
        "'" + t.replace("'", "") + "'" for t in tests) + " --no-header -p no:cacheprovider"
    rc2, out2 = run(tcmd, repo, 1200)
    mp = re.findall(r"(\d+) passed", out2)
    mf = re.findall(r"(\d+) failed", out2)
    status = "solved" if (int(mf[-1]) == 0 and int(mp[-1]) > 0) else "tests-failed"
    run("git checkout -- . && git clean -fd", repo, 60)
    return {"status": status, "passed": int(mp[-1]) if mp else 0,
            "failed": int(mf[-1]) if mf else -1}


def main():
    v2 = json.load(open("C:/Users/edogu/myron/results/batch_v2_results.json"))
    todo = [r for r in v2["rows"] if r["verdict"] == "tests-failed"]
    print(f"batch_v3: {len(todo)} tests-failed bugs from v2, model={MODEL}",
          flush=True)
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
    t0 = time.time()
    for k, r in enumerate(todo):
        b = r["bug"]
        e = exam[b]
        repo = os.path.join(REPOS, b)
        run("git checkout -- . && git clean -fd", repo, 60)
        res = attempt(b, e, repo)
        results.append({"bug": b, "tier": e.get("tier"), **res})
        if res["status"] == "solved":
            greens += 1
        json.dump({"rows": results, "greens": greens}, open(OUT_JSON, "w"),
                  indent=1)
        print(f"[{k+1}/{len(todo)}] {b[:44]:44s} {res['status']:>14s} "
              f"p={res.get('passed','-')} f={res.get('failed','-')}"
              f" ({(time.time()-t0)/60:.0f}m)", flush=True)
    print(f"\n==== BATCH_V3: {greens}/{len(results)} SOLVED ====")


if __name__ == "__main__":
    main()