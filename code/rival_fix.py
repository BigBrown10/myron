"""rival_fix.py — the 2-model rival fixer: both eyes attempt fixes, tests pick the winner.

This is the full Myron loop:
  1. Both eyes read the buggy code and produce SR fix attempts
  2. Each edit is applied and graded (F2P tests)
  3. Best passing edit wins (or neither → card/escalation)
  4. The winner's approach is saved as a memory card

The rivalry insight: two models with different training produce different
fixes. When they disagree, at least one is likely closer to correct.
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = "C:/Users/edogu/myron/results/rival_fix_results.json"
CARDS_DIR = "C:/Users/edogu/myron/code/cards"
EYES = ["qwen3.5:4b", "gemma2:2b"]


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


def grade_f2p(bug, f2p):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return False, {"note": "no-target-files"}
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    # also check regression suite
    td = "tests" if os.path.isdir(os.path.join(repo, "tests")) else (
        "test" if os.path.isdir(os.path.join(repo, "test")) else None)
    reg_failed = 0
    if td:
        rc2, reg = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider {td}',
                       repo, 1800)
        mf2 = re.findall(r"(\d+) failed", reg)
        reg_failed = int(mf2[-1]) if mf2 else 0
    solved = p.returncode == 0 and (int(mp[-1]) if mp else 0) > 0 and reg_failed == 0
    detail = {"rc": p.returncode, "passed": int(mp[-1]) if mp else 0,
              "failed": int(mf[-1]) if mf else -1, "reg_failed": reg_failed}
    return solved, detail


def eye_fix(eye, bug, e, repo, files, f2p, lesson_ctx=""):
    """One eye produces an SR fix attempt. Returns (blocks, target_file, raw)."""
    # pick the target file
    target = files[0]
    fp = os.path.join(repo, target)
    if not os.path.isfile(fp):
        return None, target, ""
    src = open(fp, encoding="utf-8", errors="replace").read()

    tests = parse_tests(e)
    test_info = ""
    if tests:
        test_info = f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in tests[:5])}\n"

    prompt = (
        f"You are a software repair engineer ({eye}). File {target} contains a bug.\n\n"
        "OUTPUT FORMAT — follow EXACTLY, end with the blocks:\n"
        "### FIND\n<3-10 exact lines from CURRENT CONTENT containing the bug>\n"
        "### REPLACE\n<the corrected lines>\n\n"
        "EXAMPLE of the format:\n"
        "### FIND\nif isinstance(value, cabc.Collection):\n    return list(value)\n"
        "### REPLACE\nif isinstance(value, (list, tuple, set)):\n    return list(value)\n\n"
        f"{test_info}"
        f"{lesson_ctx}\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
        "Find the bug and output the fix in the format above. NOTHING else.")

    raw = ollama_gen(eye, prompt, num_predict=3000, think=False)
    blocks = parse_sr(raw)
    return blocks, target, raw


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") == "validated" and r.get("f2p") and b in exam]
    print(f"rival fixer: {len(todo)} validated bugs", flush=True)

    results, greens = [], 0
    t0 = time.time()
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        f2p = info["f2p"]
        run("git checkout -- . && git clean -fd", repo, 60)

        # inject the bug
        gold = os.path.join(repo, "_gold.patch")
        open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0:
            results.append({"bug": bug, "verdict": "inject-failed"})
            continue

        # check if a memory card exists for this bug
        card_path = os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json")
        lesson_ctx = ""
        if os.path.exists(card_path):
            c = json.load(open(card_path))
            # v2 schema: pattern + conditional_lessons are the ADAPTER
            pattern = c.get("pattern", {})
            lessons = c.get("conditional_lessons", [])
            adapter = ""
            if pattern.get("trigger") and pattern.get("fix_pattern"):
                adapter = (
                    f"\nADAPTER — how to approach this type of bug:\n"
                    f"Trigger: {pattern['trigger'][:300]}\n"
                    f"Fix approach: {pattern['fix_pattern'][:300]}\n")
                if lessons:
                    adapter += "Lessons:\n" + "\n".join(f"  {l}" for l in lessons[:3]) + "\n"
            # also include the specific edit as reference
            if c.get("edits") and isinstance(c["edits"], list):
                for ed in c["edits"][:1]:
                    if ed.get("find") and ed.get("replace"):
                        adapter += (f"\nReference edit:\n### FIND\n{ed['find'][:400]}\n"
                                    f"### REPLACE\n{ed['replace'][:400]}\n")
            elif c.get("find") and c.get("replace"):
                adapter += (f"\nReference edit:\n### FIND\n{c['find'][:400]}\n"
                            f"### REPLACE\n{c['replace'][:400]}\n")
            lesson_ctx = adapter

        files = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
        files = [f for f in files if f.endswith(".py")] or files

        # BOTH eyes attempt fixes
        attempts = []
        solved_by = None
        for eye in EYES:
            blocks, target, raw = eye_fix(eye, bug, e, repo, files, f2p, lesson_ctx)
            if not blocks:
                attempts.append({"eye": eye, "status": "no-blocks"})
                continue
            ok, msg = apply_sr(repo, target, blocks)
            if not ok:
                attempts.append({"eye": eye, "status": f"find-miss: {msg[:50]}"})
                continue
            solved, detail = grade_f2p(bug, f2p)
            status = "solved" if solved else "tests-failed"
            attempts.append({"eye": eye, "status": status, "grade": detail,
                             "edit_size": len(json.dumps(blocks))})
            if solved:
                solved_by = eye
                greens += 1
                break  # first green wins
            else:
                # revert this eye's edit so the next eye starts fresh
                run("git checkout -- . && git clean -fd", repo, 60)
                # re-inject for next eye
                run(f'git apply "{gold}"', repo, 120)

        labels = ", ".join(f"{a['eye'].split(':')[0]}:{a['status'][:12]}" for a in attempts)
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} {labels:40s} "
              f"{'SOLVED by ' + str(solved_by) if solved_by else 'NOT-SOLVED'} "
              f"({(time.time()-t0)/60:.0f}m)", flush=True)

        results.append({"bug": bug, "solved_by": solved_by, "attempts": attempts,
                        "tier": e.get("tier")})
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== RIVAL FIXER: {greens}/{len(results)} SOLVED ====")


if __name__ == "__main__":
    main()