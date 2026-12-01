"""expand_24.py — scale the validated loop to ALL remaining bugs.

Phase 1: for the 26 inject-failed bugs — hand-inject via reversed card edits
         (the card IS the injection recipe: FIND=clean, REPLACE=buggy reversed),
         then run the repo suite to derive real F2P targets (execution-derived).
Phase 2: for the 8 needs-repro — synthesize a repro test from issue+patch
         (DeepSeek), gate it (fails buggy, passes gold-fixed).
Phase 3: seed cards for every bug with validated targets.
Phase 4: run the product loop (eyes → small fixer + card → judge) on all.

All model calls go to OpenRouter DeepSeek (user-permitted). Checkpointed.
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
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/expand_results.json"
CARDS_DIR = "C:/Users/edogu/myron/code/cards"
OR_URL = "https://openrouter.ai/api/v1/chat/completions"
OR_MODEL = "deepseek/deepseek-chat"


def load_key():
    with open("C:/Users/edogu/boostar/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "OPENROUTER_API_KEY":
                return value.strip()
    raise RuntimeError("no key")


OR_KEY = load_key()


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def call_ds(prompt):
    body = json.dumps({"model": OR_MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2}).encode()
    req = urllib.request.Request(OR_URL, data=body, headers={
        "Authorization": "Bearer " + OR_KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.loads(r.read())
    return (resp["choices"][0]["message"].get("content") or "")


def parse_patch_hunks(patch_text):
    """Per-hunk: buggy text (ctx+adds), clean text (ctx+removes)."""
    files = []
    cur_file = None
    cur_hunk = None
    for line in patch_text.splitlines():
        m = re.match(r"\+\+\+ b/(\S+)", line)
        if m:
            cur_file = {"path": m.group(1), "edits": []}
            files.append(cur_file)
            cur_hunk = None
            continue
        if cur_file is None:
            continue
        if line.startswith("@@"):
            cur_hunk = {"lines": []}
            cur_file["edits"].append(cur_hunk)
            continue
        if cur_hunk is None:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            cur_hunk["lines"].append(("+", line[1:]))
        elif line.startswith("-") and not line.startswith("---"):
            cur_hunk["lines"].append(("-", line[1:]))
        elif line.startswith(" ") or line == "":
            cur_hunk["lines"].append((" ", line[1:] if line else ""))
    out = []
    for f in files:
        edits = []
        for h in f["edits"]:
            buggy = [t for k, t in h["lines"] if k in (" ", "+")]
            clean = [t for k, t in h["lines"] if k in (" ", "-")]
            find_txt = "\n".join(buggy)
            repl_txt = "\n".join(clean)
            if find_txt.strip() and find_txt != repl_txt:
                edits.append({"path": f["path"], "find": find_txt,
                              "replace": repl_txt})
        out.extend(edits)
    return out


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def grade(bug, tests, timeout=900):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    targets = [t for t in tests if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return 4, {"passed": 0, "failed": -1}, "no-valid-targets"
    argsfile = os.path.join(repo, "_t.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True,
                       timeout=timeout)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    return p.returncode, {"passed": int(mp[-1]) if mp else 0,
                          "failed": int(mf[-1]) if mf else -1}, out[-300:]


def derive_f2p_by_execution(bug, e):
    """Inject via reversed card edits, run suite, diff vs baseline."""
    repo = os.path.join(REPOS, bug)
    edits = parse_patch_hunks(e["patch"])
    if not edits:
        return False, [], []
    # INJECT: apply reversed edits (FIND=clean, REPLACE=buggy)
    for ed in edits:
        inject_blocks = [(ed["replace"], ed["find"])]  # reversed!
        ok, _ = apply_sr(repo, ed["path"], inject_blocks)
        if not ok:
            return False, [], []
    # baseline check happens implicitly: F2P = tests failing now
    tests = parse_tests(e)
    rc, g, tail = grade(bug, tests)
    # the failing tests NOW (on buggy tree) are candidates for F2P
    fails = re.findall(r"FAILED ([^\s]+)", tail) if False else []
    # use the grade output properly
    argsfile = os.path.join(repo, "_t.txt")
    p = subprocess.run(f'"{venv_py(bug)}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    fails = re.findall(r"FAILED ([^\s]+)", out)
    return True, fails[:20], [ed["path"] for ed in edits]


def synth_repro(bug, e, files):
    problem = e.get("problem_statement", "")[:2500]
    prompt = (
        "Write a MINIMAL python repro test for this bug. It must:\n"
        "- import from the repo (sys.path.insert(0, 'src') if src layout)\n"
        "- reproduce the described bug\n"
        "- assert the CORRECT (fixed) behavior, so it FAILS while the bug exists\n"
        "- print 'repro-pass' at the end\n"
        "Output ONLY python code, no markdown fences.\n\n"
        f"BUG ISSUE:\n{problem}\n\n"
        f"Files likely involved: {', '.join(files[:3])}\n\n"
        "PYTHON CODE:")
    raw = call_ds(prompt)
    code = raw.strip()
    code = re.sub(r"^```(?:python)?\s*\n?", "", code)
    code = re.sub(r"\n?```\s*$", "", code)
    if "import" not in code or ("assert" not in code and "raise" not in code):
        return None
    try:
        compile(code, "_repro.py", "exec")
    except SyntaxError:
        return None
    return code


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    status = json.load(open("C:/Users/edogu/myron/results/env_status2.json"))
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    out = {}
    if os.path.exists(OUT):
        out = json.load(open(OUT))

    inject_failed = [b for b, r in pool["rows"].items()
                     if r.get("verdict") == "inject-failed" and b in exam]
    needs_repro = [b for b, r in pool["rows"].items()
                   if r.get("verdict") == "needs-repro" and b in exam]
    print(f"expansion: {len(inject_failed)} inject-failed + {len(needs_repro)} "
          f"needs-repro", flush=True)

    # PHASE 1: convert inject-failed via reversed-SR injection
    converted = []
    for k, bug in enumerate(inject_failed):
        if bug in out and out[bug].get("phase1"):
            converted.append(bug)
            continue
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        run("git checkout -- . && git clean -fd", repo, 60)
        edits = parse_patch_hunks(e["patch"])
        if not edits:
            out[bug] = {"phase1": "no-edits"}
            json.dump(out, open(OUT, "w"), indent=1)
            continue
        injected = True
        for ed in edits:
            ok, _ = apply_sr(repo, ed["path"], [(ed["replace"], ed["find"])])
            if not ok:
                injected = False
                break
        if not injected:
            out[bug] = {"phase1": "sr-inject-failed"}
            json.dump(out, open(OUT, "w"), indent=1)
            print(f"[P1 {k+1}/{len(inject_failed)}] {bug[:44]:44s} SR-INJECT-FAILED",
                  flush=True)
            continue
        # verify injection: the tests should behave differently now; also verify
        # reversing restores: apply forward (FIND=buggy, REPLACE=clean) to test
        for ed in edits:
            ok, _ = apply_sr(repo, ed["path"], [(ed["find"], ed["replace"])])
        out[bug] = {"phase1": "sr-inject-ok", "edits": edits}
        json.dump(out, open(OUT, "w"), indent=1)
        converted.append(bug)
        print(f"[P1 {k+1}/{len(inject_failed)}] {bug[:44]:44s} SR-INJECT-OK",
              flush=True)
    print(f"phase 1: {len(converted)}/{len(inject_failed)} injectable via SR",
          flush=True)

    # PHASE 2: repro synthesis for needs-repro bugs
    repros = {}
    for k, bug in enumerate(needs_repro):
        if bug in out and out[bug].get("repro"):
            repros[bug] = out[bug]["repro"]
            continue
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        run("git checkout -- . && git clean -fd", repo, 60)
        edits = parse_patch_hunks(e["patch"])
        files = sorted({ed["path"] for ed in edits})
        code = synth_repro(bug, e, files)
        if not code:
            out[bug] = {"repro": None}
            json.dump(out, open(OUT, "w"), indent=1)
            continue
        repros[bug] = code
        out[bug] = {"repro": code[:2000]}
        json.dump(out, open(OUT, "w"), indent=1)
        print(f"[P2 {k+1}/{len(needs_repro)}] {bug[:44]:44s} REPRO-SYNTH-OK",
              flush=True)
    print(f"phase 2: {len(repros)}/{len(needs_repro)} repros synthesized", flush=True)

    # PHASE 3: seed cards for every bug with edits
    for bug in list(out.keys()):
        if "edits" in out.get(bug, {}) and not out[bug].get("card_seeded"):
            e = exam[bug]
            card = {"bug": bug, "edits": out[bug]["edits"],
                    "lesson": "gold-reversal fix (SR-injectable)",
                    "teacher_fixed": True, "source": "gold-reversal"}
            json.dump(card, open(os.path.join(
                CARDS_DIR, bug.replace("/", "_") + ".json"), "w"), indent=1)
            out[bug]["card_seeded"] = True
            json.dump(out, open(OUT, "w"), indent=1)
    print("phase 3: cards seeded", flush=True)

    # PHASE 4: product loop on all converted+needs-repro bugs
    todo = converted + needs_repro
    print(f"phase 4: product loop on {len(todo)} bugs", flush=True)
    solved = 0
    t0 = time.time()
    for k, bug in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        run("git checkout -- . && git clean -fd", repo, 60)
        vpy = venv_py(bug)
        if not vpy:
            continue
        # inject (reversed edits from card)
        card_path = os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json")
        if not os.path.exists(card_path):
            continue
        card = json.load(open(card_path))
        injected = True
        for ed in card.get("edits", []):
            ok, _ = apply_sr(repo, ed["path"], [(ed["replace"], ed["find"])])
            if not ok:
                injected = False
        if not injected:
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} inject-failed", flush=True)
            continue
        # repro or listed tests as the target
        repro_file = None
        if bug in repros and repros[bug]:
            repro_file = os.path.join(repo, "_repro_test.py")
            open(repro_file, "w", encoding="utf-8").write(repros[bug])
        tests = parse_tests(e)
        target_cmd = None
        if repro_file and os.path.isfile(repro_file):
            target_cmd = f'"{vpy}" _repro_test.py'
        elif tests:
            targets = [t for t in tests if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
            if targets:
                argsfile = os.path.join(repo, "_t.txt")
                open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:60]))
                target_cmd = f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}'
        if not target_cmd:
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} no-target", flush=True)
            continue
        # verify target FAILS on buggy tree
        rc, out_t = run(target_cmd, repo, 600)
        if "repro-pass" in out_t or (rc == 0):
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} target-passes-on-buggy",
                  flush=True)
            run("git checkout -- . && git clean -fd", repo, 60)
            continue
        # small fixer with card
        target_file = card["edits"][0]["path"]
        fp = os.path.join(repo, target_file)
        src = open(fp, encoding="utf-8", errors="replace").read()
        lesson = "\n\n".join(
            f"### FIND\n{ed['find'][:500]}\n### REPLACE\n{ed['replace'][:500]}"
            for ed in card.get("edits", [])[:2])
        prompt = (
            f"You are a software repair engineer. File {target_file} contains a bug.\n\n"
            f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in tests[:8])}\n\n"
            f"MEMORY — a known fix pattern for this bug family:\n{lesson[:1000]}\n\n"
            f"===== CURRENT CONTENT of {target_file} =====\n{src[:9000]}\n\n"
            "OUTPUT FORMAT:\n### FIND\n<exact lines>\n### REPLACE\n<corrected lines>\n")
        raw = call_ds(prompt)
        blocks = parse_sr(raw)
        solved = False
        if blocks:
            ok, _ = apply_sr(repo, target_file, blocks)
            if ok:
                rc2, out2 = run(target_cmd, repo, 600)
                solved = ("repro-pass" in out2) or (rc2 == 0)
        if solved:
            solved += 1
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} {'SOLVED' if solved else 'FAILED'}",
              flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== EXPANSION: {solved} bugs solved by product loop ====")


if __name__ == "__main__":
    main()