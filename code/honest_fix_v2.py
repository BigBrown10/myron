"""honest_fix_v2.py — protocol v2 with repro-test synthesis for werkzeug.

Cycle:
 1. inject bug (gold patch, plain git apply)
 2. run repro test: setlist(b'abc') -> expect [b'abc'], buggy gives [97,98,99]
    -> must FAIL on buggy tree
 3. solver SR-edits structures.py
 4. repro must PASS on fixed tree = SOLVED
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import sr_prompt, parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = os.path.join(os.path.dirname(__file__), "..", "results", "honest_results.json")
BUG = "pallets__werkzeug-2995"
MODEL = "qwen3.5:4b"

REPRO = '''import sys
sys.path.insert(0, "src")
from werkzeug.datastructures import MultiDict
md = MultiDict()
md.setlist("x", b"abc")
got = md.getlist("x")
assert got == [b"abc"], f"bytes value mangled: {got!r}"
print("repro-pass")
'''

repo = os.path.join(REPOS, BUG)
vpy = os.path.join("C:/bugdata/venvs", "pallets__werkzeug-2995", ".venv", "Scripts", "python.exe")
assert os.path.isfile(vpy), "venv missing"

# 1. inject
run("git checkout -- . && git clean -fd", repo, 60)
exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8", errors="replace").write(exam[BUG]["patch"])
rc, out = run("git apply _gold.patch", repo, 120)
if rc != 0:
    print("inject failed:", out[-300:]); sys.exit(1)
print("1. BUG INJECTED")

# 2. repro on buggy tree must FAIL
open(os.path.join(repo, "_repro_test.py"), "w").write(REPRO)
rc, out = run(f'"{vpy}" _repro_test.py', repo, 120)
buggy_fails = rc != 0 or "repro-pass" not in out
print(f"2. BUGGY TREE: repro {'FAILS (good)' if buggy_fails else 'PASSES (bad)'} | {out.strip()[-120:]}")
if not buggy_fails:
    print("repro does not catch the bug -> abort"); sys.exit(1)

# 3. SR fix on the consensus file
ref = json.load(open(os.path.join(os.path.dirname(__file__), "..", "results", "rival_referee_40.json")))
ref_row = next(r for r in ref["rows"] if r["id"] == BUG)
shipped = ref_row.get("shipped") or []
target_file = None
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
    raw = ollama_gen(MODEL, sr_prompt(BUG, exam[BUG], target, src), num_predict=3072, think=False)
    blocks = parse_sr(raw)
    print(f"3. solver blocks for {target}: {len(blocks)}")
    if blocks:
        ok, msg = apply_sr(repo, target, blocks)
        print("   edit:", msg[:120])
        if ok:
            target_file = target
            break
if not target_file:
    json.dump({"bug": BUG, "verdict": "no-edit"}, open(OUT, "w"), indent=1)
    print("no edit landed"); sys.exit(1)

# 4. repro on fixed tree
rc, out = run(f'"{vpy}" _repro_test.py', repo, 120)
fixed_passes = rc == 0 and "repro-pass" in out
verdict = "solved" if fixed_passes else "tests-failed"
print(f"4. FIXED TREE: {verdict} | {out.strip()[-120:]}")
json.dump({"bug": BUG, "verdict": verdict, "file": target_file},
          open(OUT, "w"), indent=1)
run("git checkout -- . && git clean -fd", repo, 60)
print(f"\n==== {verdict.upper()} ====")
