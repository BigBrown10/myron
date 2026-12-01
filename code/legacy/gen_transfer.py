"""gen_transfer.py — does a card from bug A help fix bug B (same scope, same repo)?

The generalization test: oauthlib has TWO bugs in the same file family.
  - combine_module (card exists, scope=auth, cause=wrong-logic)
  - lm_rewrite     (different bug, no cross-bug card tested)

If the combine_module card's PATTERN (find inverted conditions in auth
validation) helps qwen fix lm_rewrite → the memory transfers across bugs.
If it only works when the card was made for that exact bug → it's memorization.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = "C:/Users/edogu/myron/results/gen_transfer_results.json"
CARDS_DIR = "C:/Users/edogu/myron/code/cards"
FIXER = "qwen3.5:4b"

SOURCE_BUG = "oauthlib__oauthlib.1fd52536.combine_module__03hv882r"
TARGET_BUG = "oauthlib__oauthlib.1fd52536.lm_rewrite__90y8ho2d"

exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e_src = exam[SOURCE_BUG]
e_tgt = exam[TARGET_BUG]

repo = os.path.join(REPOS, TARGET_BUG)
vpy = "C:/bugdata/venvs/oauthlib__oauthlib.1fd52536.combine_module__03hv/.venv/Scripts/python.exe"

# read the source card
card_path = os.path.join(CARDS_DIR, SOURCE_BUG.replace("/", "_") + ".json")
card = json.load(open(card_path, encoding="utf-8"))
pattern = card.get("pattern", {})
lessons = card.get("conditional_lessons", [])

# inject the target bug
run("git checkout -- . && git clean -fd", repo, 60)
gold = os.path.join(repo, "_gold.patch")
open(gold, "w", encoding="utf-8", newline="\n").write(e_tgt["patch"])
rc, _ = run(f'git apply "{gold}"', repo, 120)
print(f"inject rc: {rc}", flush=True)

# find the target file from the patch
target_files = re.findall(r"\+\+\+ b/(\S+)", e_tgt["patch"])
target_file = next((f for f in target_files if f.endswith(".py")), target_files[0])
fp = os.path.join(repo, target_file)
src = open(fp, encoding="utf-8", errors="replace").read()
print(f"target file: {target_file} ({len(src)} chars)", flush=True)

# build the prompt: pattern + lessons + current code
pattern_text = (
    f"Trigger: {pattern.get('trigger', '')}\n"
    f"Scope: {pattern.get('scope', '')}\n"
    f"Fix approach: {pattern.get('fix_pattern', '')}")
lessons_text = "\n".join(f"- {l}" for l in lessons[:3])
card_edits_text = "\n\n".join(
    f"### FIND\n{ed['find'][:300]}\n### REPLACE\n{ed['replace'][:300]}"
    for ed in card.get("edits", [])[:2])

prompt = (
    f"You are a software repair engineer. File {target_file} in the oauthlib "
    "repo contains a bug.\n\n"
    f"===== PATTERN FROM A PREVIOUS FIX in the same codebase =====\n"
    f"{pattern_text}\n\n"
    f"===== LESSONS LEARNED =====\n{lessons_text}\n\n"
    f"===== EXAMPLE EDIT from that fix =====\n{card_edits_text}\n\n"
    "The bug in the current file is DIFFERENT but in the SAME codebase and "
    "likely follows a similar pattern (inverted condition, wrong error type, "
    "missing validation). Apply the same thinking to find and fix it.\n\n"
    f"===== CURRENT CONTENT of {target_file} =====\n{src[:9000]}\n\n"
    f"ISSUE:\n{e_tgt['problem_statement'][:2000]}\n\n"
    "OUTPUT FORMAT:\n### FIND\n<exact lines from CURRENT CONTENT>\n"
    "### REPLACE\n<corrected lines>\n")

raw = ollama_gen(FIXER, prompt, num_predict=3000, think=False)
blocks = parse_sr(raw)
print(f"blocks: {len(blocks)}", flush=True)

if not blocks:
    print("NO BLOCKS — model couldn't produce an edit")
    sys.exit(1)

# apply + grade
ok, msg = apply_sr(repo, target_file, blocks)
print(f"apply: {ok} {msg[:80]}", flush=True)
if not ok:
    sys.exit(1)

# grade: the lm_rewrite bug's F2P test
ft = e_tgt.get("fail_tests") or []
if isinstance(ft, str):
    import ast as _ast
    try:
        ft = _ast.literal_eval(ft)
    except Exception:
        ft = []
    ft = ft if isinstance(ft, list) else []
if ft:
    argsfile = os.path.join(repo, "_t.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(ft[:60]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    solved = p.returncode == 0 and mp and int(mp[-1]) > 0
    print(f"GRADE: passed={mp[-1] if mp else 0} failed={mf[-1] if mf else '?'} "
          f"rc={p.returncode}")
    print(f"\n==== GENERALIZATION: {'SOLVED — pattern transferred!' if solved else 'NOT-SOLVED'} ====")
else:
    print("no F2P tests to grade with")
run("git checkout -- . && git clean -fd", repo, 60)