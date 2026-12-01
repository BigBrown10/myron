"""rule_test.py — can a 4B model fix a bug from an ABSTRACT RULE alone?

The "learn to read" test:
  - Give the model: a fix-pattern RULE + the buggy code + failing test errors
  - NOT the specific fix, NOT an example from another bug
  - If the model finds and fixes the bug from just the rule → the rule is
    a useful abstraction, not memorization

Tests on 3 bugs with validated F2P targets. Each bug gets the rule that
matches its failure type (from the pattern rule library).
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen
from pattern_extract import extract_changes, classify_change

OUT = "C:/Users/edogu/myron/results/rule_test_results.json"
FIXER = "qwen3.5:4b"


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


def get_bug_rule(bug, e):
    """Extract the dominant pattern type for this bug from its gold patch."""
    changes = extract_changes(e["patch"])
    all_kinds = set()
    for ch in changes:
        all_kinds.update(classify_change(ch["adds"], ch["removes"]))
    # pick the most relevant rule
    if "boolean-inversion" in all_kinds:
        return "boolean-inversion", all_kinds
    if "constant-change" in all_kinds:
        return "constant-change", all_kinds
    if "return-value-change" in all_kinds:
        return "return-value-change", all_kinds
    if "assignment-change" in all_kinds:
        return "assignment-change", all_kinds
    if all_kinds:
        return sorted(all_kinds)[0], all_kinds
    return "unknown", all_kinds


RULES = json.load(open("C:/Users/edogu/myron/results/pattern_rules.json"))


def run_test(bug, e, repo, vpy):
    rule_kind, all_kinds = get_bug_rule(bug, e)
    rule_text = RULES.get(rule_kind, {}).get("rule", f"Fix the {rule_kind} issue.")
    hints = RULES.get(rule_kind, {}).get("matching_hints", [])
    hints_str = ", ".join(hints[:4])

    # use execution-derived F2P from pool_validate (not stale exam metadata)
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    tests = pool["rows"].get(bug, {}).get("f2p", [])
    targets = [t for t in tests if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        print(f"  no valid test targets", flush=True)
        return {"verdict": "no-targets", "rule": rule_kind}

    # INJECT the bug first — without this, tests pass on clean tree!
    gold = os.path.join(repo, "_gold.patch")
    open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
    rc, _ = run(f'git apply "{gold}"', repo, 120)
    if rc != 0:
        print(f"  inject failed", flush=True)
        return {"verdict": "inject-failed", "rule": rule_kind}
    print(f"  bug injected (rc={rc})", flush=True)

    # capture failing test errors on the BUGGY tree
    argsfile = os.path.join(repo, "_t.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:60]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    err_lines = re.findall(r"(E   [^\n]+)", out)[:5]
    fail_names = re.findall(r"FAILED ([^\s]+)", out)[:5]
    print(f"  buggy: {len(fail_names)} failing, errors: {err_lines[:2]}", flush=True)

    # find the target file (the one the patch touched, py only)
    files = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
    py_files = [f for f in files if f.endswith(".py")]
    if not py_files:
        return {"verdict": "no-py-file"}
    target = py_files[0]
    fp = os.path.join(repo, target)
    src = open(fp, encoding="utf-8", errors="replace").read()

    # build the RULE-ONLY prompt (no specific fix, no example from another bug)
    prompt = (
        f"You are a software repair engineer. File {target} contains a bug.\n\n"
        f"THE BUG PATTERN: {rule_text}\n"
        f"WHAT TO LOOK FOR: {hints_str}\n\n"
        f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in fail_names[:5]) or tests[0].split('::')[-1] if tests else 'see issue'}\n"
        f"FAILING TEST ERRORS:\n" + "\n".join(err_lines) + "\n\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
        "Find the code that matches this bug pattern and fix it.\n"
        "OUTPUT FORMAT:\n### FIND\n<exact lines from CURRENT CONTENT>\n"
        "### REPLACE\n<corrected lines>\n")

    raw = ollama_gen(FIXER, prompt, num_predict=3000, think=False)
    blocks = parse_sr(raw)
    print(f"  fixer: {len(blocks)} blocks", flush=True)
    if not blocks:
        return {"verdict": "no-blocks", "rule": rule_kind}

    ok, msg = apply_sr(repo, target, blocks)
    if not ok:
        print(f"  apply failed: {msg[:80]}", flush=True)
        return {"verdict": "find-miss", "rule": rule_kind}

    # grade
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    solved = p.returncode == 0 and mp and int(mp[-1]) > 0
    print(f"  grade: passed={mp[-1] if mp else 0} failed={mf[-1] if mf else '?'}", flush=True)
    return {"verdict": "solved" if solved else "tests-failed", "rule": rule_kind,
            "passed": int(mp[-1]) if mp else 0}


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") == "validated" and r.get("f2p") and b in exam]
    # limit to 3 for the first test
    todo = todo[:3]
    print(f"rule test: {len(todo)} bugs, model={FIXER}", flush=True)
    print(f"RULE-ONLY prompt: no specific fix, no example from another bug", flush=True)

    results, greens = [], 0
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        run("git checkout -- . && git clean -fd", repo, 60)
        print(f"\n[{k+1}/{len(todo)}] {bug[:50]}", flush=True)
        r = run_test(bug, e, repo, venv_py(bug))
        results.append({"bug": bug, **r})
        if r["verdict"] == "solved":
            greens += 1
        json.dump({"rows": results, "greens": greens},
                  open(OUT, "w"), indent=1)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== RULE TEST: {greens}/{len(results)} SOLVED from abstract rule alone ====")
    print(f"(if greens > 0: the 4B model can follow abstract fix rules)")


if __name__ == "__main__":
    main()