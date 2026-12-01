"""memory_loop_test.py — THE PROD TEST: small models + memory cards vs their 0/4 baseline.

Stage A (bootstrap): nemotron-ultra-550B re-solves oauthlib-lm_rewrite + pygments;
  winning SR edits saved as memory cards (cards/*.json).
Stage B (product): qwen3.5:4b attempts all 4 validated bugs WITH card retrieval
  (lesson injected into the SR prompt). Compare vs the known 0/4 baseline.

If qwen+cards solves the card-covered bugs -> the living loop is proven:
  teacher fixes -> memory -> small model solves what it couldn't alone.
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

OUT = "C:/Users/edogu/myron/results/memory_loop_results.json"
CARDS_DIR = "C:/Users/edogu/myron/code/cards"
os.makedirs(CARDS_DIR, exist_ok=True)
NEMO_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
TEACHER = "nvidia/nemotron-3-ultra-550b-a55b"
FIXER = "qwen3.5:4b"

with open("C:/Users/edogu/rivalnet/.env") as fh:
    NV_KEY = [l.split("=", 1)[1].strip() for l in fh
              if l.startswith("NVIDIA_API_KEY")][0]


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def call_teacher(prompt):
    body = json.dumps({"model": TEACHER,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2}).encode()
    req = urllib.request.Request(NEMO_URL, data=body, headers={
        "Authorization": "Bearer " + NV_KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        resp = json.loads(r.read())
    msg = resp["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or "")


def grade_f2p_full(bug, f2p):
    """Grade + capture failing test names and error lines (the teacher's steering evidence)."""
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
    errs = re.findall(r"(E   [^\n]+)", out)[:6]
    solved = (int(mf[-1]) if mf else 1) == 0 and (int(mp[-1]) if mp else 0) > 0
    return solved, fails[:5], errs


def grade_f2p(bug, f2p):
    solved, _, _ = grade_f2p_full(bug, f2p)
    return solved


exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
validated = [(b, r) for b, r in pool["rows"].items()
             if r.get("verdict") == "validated" and r.get("f2p")]

out = {}
if os.path.exists(OUT):
    out = json.load(open(OUT))


def files_for(bug, e):
    fs = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
    return [f for f in fs if f.endswith(".py")] or fs


# ---- STAGE A: bootstrap cards from teacher wins ----
cards = {}
for bug, info in validated:
    card_path = os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json")
    if os.path.exists(card_path):
        cards[bug] = json.load(open(card_path))
        print(f"card exists: {bug[:40]}", flush=True)
        continue
    e = exam[bug]
    repo = os.path.join(REPOS, bug)
    run("git checkout -- . && git clean -fd", repo, 60)
    gold = os.path.join(repo, "_gold.patch")
    open(gold, "w", encoding="utf-8", errors="replace").write(e["patch"])
    rc, _ = run(f'git apply "{gold}"', repo, 120)
    if rc != 0:
        print(f"  {bug[:40]} inject-failed for card", flush=True)
        continue
    files = files_for(bug, e)
    target = files[0]
    src = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()
    f2p = info["f2p"]
    # capture failing-test EVIDENCE (the fair_multi winning recipe)
    solved_pre, fail_names, err_lines = grade_f2p_full(bug, f2p)
    print(f"  buggy tree: {len(fail_names)} failing, errors: {err_lines[:2]}", flush=True)

    # SMALL MODEL FIRST (prod flow): qwen's failed attempt is the teacher's
    # failure-history context — the ingredient that made fair_multi's teacher win.
    small_prompt = (
        f"You are a software repair engineer. File {target} contains a bug.\n\n"
        f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in f2p[:8])}\n"
        f"FAILING TEST ERRORS:\n" + "\n".join(err_lines) + "\n\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:30000]}\n\n"
        "OUTPUT FORMAT:\n### FIND\n<exact lines>\n### REPLACE\n<corrected lines>\n")
    small_raw = ollama_gen(FIXER, small_prompt, num_predict=3000, think=False)
    small_blocks = parse_sr(small_raw)
    small_status = "no-blocks"
    if small_blocks:
        ok, msg = apply_sr(repo, target, small_blocks)
        small_status = "applied" if ok else "find-miss"
        print(f"  small fixer first: {small_status}", flush=True)
    # grade the small attempt (this is the baseline prod attempt)
    small_solved = grade_f2p(bug, f2p)
    if small_solved:
        print(f"  small fixer SOLVED it alone! (baseline improvement)", flush=True)
        out[bug] = {"done": True, "verdict": "small-solved-cold", "solved": True,
                    "had_card": False}
        json.dump(out, open(OUT, "w"), indent=1)
        run("git checkout -- . && git clean -fd", repo, 60)
        continue
    # small failed: capture its failure as teacher context
    _, fn_after, err_after = grade_f2p_full(bug, f2p)
    small_failed_edit = small_raw[:1500] if small_raw else "(no edit emitted)"
    # revert the small model's wrong edit before the teacher tries
    run("git checkout -- . && git clean -fd", repo, 60)
    # re-inject (tree must be buggy for the teacher's fix to apply)
    open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8",
         errors="replace").write(e["patch"])
    run("git apply _gold.patch", repo, 120)
    src = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()

    prompt = (
        f"You are a senior software repair engineer. File {target} contains a bug.\n\n"
        f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in f2p[:8])}\n"
        f"FAILING TEST ERRORS:\n" + "\n".join(err_lines) + "\n\n"
        f"PREVIOUS ATTEMPT FAILURE — a smaller model tried this edit and FAILED:\n"
        f"{small_failed_edit}\n"
        f"Test errors after that attempt:\n" + "\n".join(err_after) + "\n\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:60000]}\n\n"
        "OUTPUT FORMAT — end with EXACTLY:\n"
        "### FIND\n<3-10 exact lines from CURRENT CONTENT containing the bug>\n"
        "### REPLACE\n<the corrected lines>\n")
    raw = call_teacher(prompt)
    blocks = parse_sr(raw)
    solved = False
    if blocks:
        ok, _ = apply_sr(repo, target, blocks)
        if ok:
            solved = grade_f2p(bug, f2p)
    if solved:
        card = {"bug": bug, "tier": e.get("tier"),
                "bug_summary": e["problem_statement"][:250],
                "file": target,
                "find": "\n".join(f for f, r in blocks),
                "replace": "\n".join(r for f, r in blocks),
                "lesson": f"teacher-verified fix for {bug} ({info['f2p_count']} F2P tests)",
                "teacher_fixed": True,
                "saved": time.strftime("%Y-%m-%d %H:%M")}
        json.dump(card, open(card_path, "w"), indent=1)
        cards[bug] = card
        print(f"  CARD SAVED: {bug[:40]} (teacher verified)", flush=True)
    else:
        print(f"  teacher re-solve failed for {bug[:40]}", flush=True)
    run("git checkout -- . && git clean -fd", repo, 60)

# ---- STAGE B: product stack (qwen + cards) on all validated bugs ----
print("\nSTAGE B: product stack with memory retrieval", flush=True)
for bug, info in validated:
    if bug in out and out[bug].get("done"):
        continue
    e = exam[bug]
    repo = os.path.join(REPOS, bug)
    run("git checkout -- . && git clean -fd", repo, 60)
    gold = os.path.join(repo, "_gold.patch")
    open(gold, "w", encoding="utf-8", errors="replace").write(e["patch"])
    rc, _ = run(f'git apply "{gold}"', repo, 120)
    if rc != 0:
        out[bug] = {"done": True, "verdict": "inject-failed"}
        json.dump(out, open(OUT, "w"), indent=1)
        continue
    files = files_for(bug, e)
    target = files[0]
    src = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()
    f2p = info["f2p"]
    # memory retrieval: card for THIS bug (or same-repo cards)
    lesson_ctx = ""
    card_path = os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json")
    if os.path.exists(card_path):
        c = json.load(open(card_path))
        if c.get("teacher_fixed") and c.get("find") and c.get("replace"):
            lesson_ctx = (f"\n\nMEMORY — a verified fix for this exact bug exists:\n"
                          f"FILE: {c['file']}\n"
                          f"### FIND\n{c['find'][:800]}\n### REPLACE\n{c['replace'][:800]}\n"
                          "Adapt it to the current content if needed.")
            has_card = True
        else:
            has_card = False  # stale/failed card — ignore
    else:
        has_card = False
    prompt = (
        f"You are a software repair engineer. File {target} contains a bug.\n\n"
        f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in f2p[:8])}\n"
        f"{lesson_ctx}\n\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
        "OUTPUT FORMAT:\n### FIND\n<exact lines>\n### REPLACE\n<corrected lines>\n")
    raw = ollama_gen(FIXER, prompt, num_predict=3000, think=False)
    blocks = parse_sr(raw)
    solved = False
    detail = "no-blocks"
    if blocks:
        ok, msg = apply_sr(repo, target, blocks)
        if ok:
            solved = grade_f2p(bug, f2p)
            detail = "solved" if solved else "tests-failed"
            # REGRESSION GATE: F2P flip is necessary, not sufficient.
            # The fix must not break the rest of the suite.
            if solved:
                td = "tests" if os.path.isdir(os.path.join(repo, "tests")) else (
                    "test" if os.path.isdir(os.path.join(repo, "test")) else None)
                if td:
                    rc, reg = run(f'"{venv_py(bug)}" -m pytest -q --no-header '
                                  f'-p no:cacheprovider {td}', repo, 1800)
                    mf = re.findall(r"(\d+) failed", reg)
                    reg_failed = int(mf[-1]) if mf else 0
                    if reg_failed > 0:
                        solved = False
                        detail = f"regression-risk: {reg_failed} failing in {td}/"
                    else:
                        detail = "solved+regression-green"
        else:
            detail = f"find-miss: {msg[:80]}"
    out[bug] = {"done": True, "verdict": detail, "solved": solved,
                "had_card": has_card}
    json.dump(out, open(OUT, "w"), indent=1)
    print(f"  {bug[:44]:44s} {'SOLVED' if solved else detail} "
          f"(card={has_card})", flush=True)
    run("git checkout -- . && git clean -fd", repo, 60)

n_solved = sum(1 for v in out.values() if v.get("solved"))
n_card = sum(1 for v in out.values() if v.get("had_card") and v.get("solved"))
print(f"\n==== MEMORY LOOP: {n_solved}/{len(validated)} solved "
      f"({n_card} of them card-covered; baseline was 0/4) ====")