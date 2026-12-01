"""sr_smoke2.py — honest verdict on ONE bug with correct test targeting.

Steps:
 1. read the exam's full fail_tests list (ast-parsed)
 2. run each on the CLEAN tree with the repo venv -> keep only tests that
    actually FAIL on clean tree (the real targets)
 3. if none fail on clean tree -> this bug's exam targets are stale, record
    and move on
 4. SR fixer (qwen3.5:4b) edits the consensus file(s)
 5. rerun the true failing tests -> solved / tests-failed with real output
"""
import ast
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import sr_prompt, parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

BUG = sys.argv[1] if len(sys.argv) > 1 else "pallets__werkzeug-2995"
MODEL = sys.argv[2] if len(sys.argv) > 2 else "qwen3.5:4b"

repo = os.path.join(REPOS, BUG)
import re as _re
_slug = _re.sub(r"[^A-Za-z0-9_.-]", "_", BUG)[:80]
vpy = os.path.join("C:/bugdata/venvs", _slug, ".venv", "Scripts", "python.exe")
if not os.path.isfile(vpy):
    vpy = os.path.join(repo, ".venv-rival", "Scripts", "python.exe")
assert os.path.isfile(vpy), "venv missing for " + BUG

exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e = exam[BUG]

ft = e.get("fail_tests") or []
if isinstance(ft, str):
    try:
        ft = ast.literal_eval(ft)
    except Exception:
        ft = []
tests = ft if isinstance(ft, list) else []
print(f"bug: {BUG} | listed fail_tests: {len(tests)}")


def run_tests(tests, timeout=900):
    if not tests:
        return 0, "no-tests"
    cmd = f'"{vpy}" -m pytest -x -q ' + " ".join(
        "'" + t.replace("'", "") + "'" for t in tests[:40]) + " --no-header -p no:cacheprovider"
    rc, out = run(cmd, repo, timeout)
    return rc, out


# 1. clean-tree baseline
run("git checkout -- . && git clean -fd", repo, 60)
rc, out = run_tests(tests, 1800)
if "passed" not in out or rc == 0:
    # tests pass on clean tree -> stale targets
    mpass = re.findall(r"(\d+) passed", out)
    print(f"CLEAN TREE: rc={rc} passed={mpass[-1] if mpass else '?'} -> targets stale, recording")
    json.dump({"bug": BUG, "verdict": "stale-targets", "clean_out": out[-500:]},
              open(os.path.join(os.path.dirname(__file__), "..", "results", "sr_smoke2.json"), "w"), indent=1)
    sys.exit(0)

# find which tests actually fail (pytest -x stops at first failure; note it)
mfail = re.findall(r"FAILED ([^\s]+)", out)
print(f"CLEAN TREE: {len(mfail)} true failing tests, e.g. {mfail[:2]}")

# 2. SR edit via consensus files
ref = json.load(open(os.path.join(os.path.dirname(__file__), "..", "results", "rival_referee_40.json")))
ref_row = next(r for r in ref["rows"] if r["id"] == BUG)
shipped = ref_row.get("shipped") or []
for target in shipped[:2]:
    fp = os.path.join(repo, target)
    if not os.path.isfile(fp):
        base = target.split("/")[-1]
        for root, dirs, files in os.walk(repo):
            if base in files:
                fp = os.path.join(root, base); break
        else:
            continue
    src = open(fp, encoding="utf-8", errors="replace").read()
    raw = ollama_gen(MODEL, sr_prompt(BUG, e, target, src), num_predict=3072, think=False)
    blocks = parse_sr(raw)
    if not blocks:
        print(f"no-blocks from {MODEL} for {target}")
        continue
    ok, msg = apply_sr(repo, target, blocks)
    print(f"edit {target}: {msg}")
    if ok:
        # 3. grade against true failing tests
        rc, out = run_tests(mfail or tests, 1800)
        mp = re.findall(r"(\d+) passed", out)
        mf = re.findall(r"(\d+) failed", out)
        verdict = "solved" if (rc == 0 and mp) else "tests-failed"
        print(f"VERDICT: {verdict} | passed={mp[-1] if mp else 0} failed={mf[-1] if mf else '?'}")
        print("tail:", out[-400:])
        json.dump({"bug": BUG, "verdict": verdict, "file": target,
                   "clean_fail_count": len(mfail), "out": out[-800:]},
                  open(os.path.join(os.path.dirname(__file__), "..", "results", "sr_smoke2.json"), "w"), indent=1)
        sys.exit(0)
# no edit landed
json.dump({"bug": BUG, "verdict": "no-edit-landed"},
          open(os.path.join(os.path.dirname(__file__), "..", "results", "sr_smoke2.json"), "w"), indent=1)
print("no edit landed on any target")
