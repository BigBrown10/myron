"""repro_refine.py — iterative repro synthesis with the F2P validation gate.

The Issue2Test/Otter pattern, applied to our pool:
  for each bug, up to 4 rounds:
    1. GENERATE: repro from issue + patch hunks + repo tree + PREVIOUS ERROR
    2. RUN on injected (buggy) tree → capture outcome
    3. GATE: repro must FAIL on buggy AND PASS on clean (git apply -R)
    4. If gate fails → feed the exact error back, regenerate
  Gated repros = validated targets. The pool becomes gradeable.

Models: DeepSeek (OpenRouter, permitted) with NVIDIA rotation on 429.
Checkpointed per bug.
"""
import ast
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/repro_refine_results.json"
OR_URL = "https://openrouter.ai/api/v1/chat/completions"
NV_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODELS = [("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
          ("nvidia", "moonshotai/kimi-k3.1-pro"),
          ("nvidia", "z-ai/glm-5.3-flash")]


def load_keys():
    keys = {}
    with open("C:/Users/edogu/rivalnet/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "NVIDIA_API_KEY":
                keys["nvidia"] = value.strip()
    with open("C:/Users/edogu/boostar/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "OPENROUTER_API_KEY":
                keys["openrouter"] = value.strip()
    return keys


KEYS = load_keys()


def call_model(prompt):
    """Try models in order; return text or raise-all-failed."""
    errors = []
    for provider, model in MODELS:
        url = OR_URL if provider == "openrouter" else NV_URL
        body = json.dumps({"model": model,
                           "messages": [{"role": "user", "content": prompt}],
                           "max_tokens": 8192, "temperature": 0.3}).encode()
        req = urllib.request.Request(url, data=body, headers={
            "Authorization": "Bearer " + KEYS[provider],
            "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                resp = json.loads(r.read())
            msg = resp["choices"][0]["message"]
            txt = (msg.get("content") or msg.get("reasoning_content") or "")
            if txt.strip():
                return txt.encode("ascii", "replace").decode()
            errors.append(f"{model}: empty")
        except Exception as exc:
            errors.append(f"{model}: {str(exc)[:80]}")
        time.sleep(5)
    return "__ALL_FAILED__ " + " | ".join(errors)


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def parse_patch_hunks(patch_text):
    files = []
    cur_file = None
    cur_hunk = None
    for line in patch_text.splitlines():
        m = re.match(r"\+\+\+ b/(\S+)", line)
        if m:
            cur_file = {"path": m.group(1), "hunks": []}
            files.append(cur_file)
            cur_hunk = None
            continue
        if cur_file is None:
            continue
        if line.startswith("@@"):
            cur_hunk = {"lines": []}
            cur_file["hunks"].append(cur_hunk)
            continue
        if cur_hunk is None:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            cur_hunk["lines"].append(("+", line[1:]))
        elif line.startswith("-") and not line.startswith("---"):
            cur_hunk["lines"].append(("-", line[1:]))
        elif line.startswith(" ") or line == "":
            cur_hunk["lines"].append((" ", line[1:] if line else ""))
    return files


def repo_tree(repo, max_entries=60):
    entries = []
    for root, dirs, fs in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in (".git", ".venv-rival", "__pycache__",
                                                "_venv", "node_modules")]
        rel = os.path.relpath(root, repo)
        for f in fs[:20]:
            entries.append(os.path.join(rel, f) if rel != "." else f)
        if len(entries) > max_entries:
            break
    return "\n".join(entries[:max_entries])


def gen_prompt(bug, e, hunk_files, tree, prev_error, round_n):
    patch_desc = []
    for f in hunk_files:
        for h in f["hunks"]:
            buggy, clean = [], []
            for k, t in h["lines"]:
                if k in (" ", "+"):
                    buggy.append(t)
                if k in (" ", "-"):
                    clean.append(t)
            if buggy or clean:
                patch_desc.append(
                    f"FILE {f['path']} — buggy lines:\n" + "\n".join(buggy[:12]) +
                    ("\n(correct/fixed version used:\n" + "\n".join(clean[:12]) + ")"
                     if clean else ""))
    prev = (f"\n\nPREVIOUS ATTEMPT ERROR (round {round_n-1}):\n{prev_error[:600]}\n"
            "Fix the repro so it actually runs and tests the bug.") if prev_error else ""
    return (
        "Write a MINIMAL python repro test that verifies this bug. Requirements:\n"
        "1. Run it with: python _repro_test.py (from the repo root)\n"
        "2. It must IMPORT successfully — use the repo's actual module layout "
        "(the tree below shows the real files; import paths must match)\n"
        "3. It must FAIL (crash or assertion error) while the bug exists\n"
        "4. After the bug is fixed it must print 'repro-pass'\n"
        "5. Simple python only — no walrus, no match. Wrap risky calls in try.\n"
        "6. If the bug needs a CLI run or subprocess, use sys.executable -m.\n"
        "Output ONLY python code, no fences.\n\n"
        f"BUG ISSUE:\n{e['problem_statement'][:2500]}\n\n"
        f"THE BUG (injection diff summary):\n" + "\n".join(patch_desc)[:4000] +
        f"\n\nREPO FILE TREE:\n{tree}\n"
        f"{prev}\n"
        "PYTHON CODE:")


def run_repro(bug, code):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    rp = os.path.join(repo, "_repro_test.py")
    open(rp, "w", encoding="utf-8", newline="\n").write(code)
    p = subprocess.run(f'"{vpy}" _repro_test.py', cwd=repo, capture_output=True,
                       text=True, shell=True, timeout=300)
    out = (p.stdout or "") + (p.stderr or "")
    passed = "repro-pass" in out
    # extract the meaningful error (last exception line)
    err = ""
    for line in reversed(out.splitlines()):
        if re.match(r"\w*Error\b", line) or line.startswith("E "):
            err = line[:200]
            break
    return passed, err or out.strip().splitlines()[-1][:200] if out.strip() else "empty"


def gate(bug, repro_code, e):
    """Full F2P gate: fails on injected, passes on clean (git apply -R)."""
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    gold = os.path.join(repo, "_gold.patch")
    open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
    # inject (git apply for needs-repro/validated; the SR-injected class uses it too —
    # if it fails, the SR injection is already in place from refinement)
    rc, _ = run(f'git apply "{gold}"', repo, 120)
    if rc != 0:
        # tree may already be buggy (SR-injected during refinement) — that's fine
        pass
    passes_buggy, err_buggy = run_repro(bug, repro_code)
    rc, _ = run(f'git apply -R "{gold}"', repo, 120)
    passes_clean, err_clean = run_repro(bug, repro_code)
    gated = (not passes_buggy) and passes_clean
    return gated, err_buggy, err_clean


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    status = json.load(open("C:/Users/edogu/myron/results/env_status2.json"))
    exp = json.load(open("C:/Users/edogu/myron/results/expand_results.json"))
    exam_ids = set(exam)
    todo = []
    for b, r in pool["rows"].items():
        if b in exam_ids and status.get(b, {}).get("ok"):
            if r.get("verdict") in ("needs-repro", "validated"):
                todo.append(b)
    # skip already-gated
    gated_path = "C:/Users/edogu/myron/results/gated_repros.json"
    already = set()
    if os.path.exists(gated_path):
        g = json.load(open(gated_path))
        already = set(g.get("gated", {}))
    todo = [b for b in todo if b not in already]
    print(f"repro refinement: {len(todo)} bugs, 4 rounds max each", flush=True)

    out = {"gated": {}, "failed": {}}
    gated_count = 0
    t0 = time.time()
    for k, bug in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        vpy = venv_py(bug)
        if not vpy:
            continue
        tests = parse_tests(e)
        hunk_files = parse_patch_hunks(e["patch"])
        tree = repo_tree(repo)
        prev_error = ""
        gated_repro = None
        rounds_log = []
        for rnd in range(1, 5):
            prompt = gen_prompt(bug, e, hunk_files, tree, prev_error, rnd)
            raw = call_model(prompt)
            if raw.startswith("__ALL_FAILED__"):
                rounds_log.append(f"r{rnd}: all models failed")
                break
            code = raw.strip()
            code = re.sub(r"^```(?:python)?\s*\n?", "", code)
            code = re.sub(r"\n?```\s*$", "", code)
            try:
                compile(code, "_repro_test.py", "exec")
            except SyntaxError as ex:
                prev_error = f"SyntaxError line {ex.lineno}: {ex.msg}"
                rounds_log.append(f"r{rnd}: syntax {prev_error[:60]}")
                continue
            # run on buggy tree — ensure the tree is in the buggy state
            run("git checkout -- . && git clean -fd", repo, 60)
            open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8",
                 newline="\n").write(e["patch"])
            rc, _ = run(f'git apply "_gold.patch"', repo, 120)
            passes_buggy, err_buggy = run_repro(bug, code)
            if passes_buggy:
                prev_error = "your test PASSES on the buggy code — it must FAIL. "
                prev_error += "Test the broken behavior described in the issue."
                rounds_log.append(f"r{rnd}: passes-on-buggy (dud)")
                continue
            # gate: reverse to clean, must pass
            rc, _ = run(f'git apply -R "_gold.patch"', repo, 120)
            passes_clean, err_clean = run_repro(bug, code)
            if passes_clean:
                gated_repro = code
                rounds_log.append(f"r{rnd}: GATED (fails buggy, passes clean)")
                break
            prev_error = (f"test failed on BOTH trees. Buggy-tree error: "
                          f"{err_buggy[:200]}. This means the test errors for a "
                          f"reason unrelated to the bug (imports? wrong API?).")
            rounds_log.append(f"r{rnd}: fails-both-trees")
        if gated_repro:
            gated_count += 1
            out.setdefault("gated", {})[bug] = {"repro": gated_repro,
                                                "rounds": len(rounds_log)}
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} GATED "
                  f"(round {len(rounds_log)})", flush=True)
        else:
            out.setdefault("failed", {})[bug] = {"rounds": rounds_log[-3:]}
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} NOT-GATED "
                  f"({'; '.join(rounds_log[-2:])[:80]})", flush=True)
        json.dump(out, open("C:/Users/edogu/myron/results/gated_repros.json", "w"),
                  indent=1)
    print(f"\n==== REPRO REFINEMENT: {gated_count}/{len(todo)} gated ====")


if __name__ == "__main__":
    main()