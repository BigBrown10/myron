"""synthetic_variant.py — the guaranteed-true same-sickness-new-toy test.

Method (MuBench mutation discipline, R6 register):
  1. CLEAN soupsieve tree (no original injection).
  2. Apply ONE controlled boolean-inversion mutation in css_parser.py
     (flip a real condition) — the injected disease, label guaranteed true.
  3. Run the test suite: find which tests break (proof of brokenness,
     discovered by EXECUTION not assumption).
  4. Run tier 0c with the family rule only (no card exists for this bug —
     any green is cross-bug transfer).
  5. Grade against the discovered failing tests.
Gold fix = the un-mutation (known in advance).
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, "C:/Users/edogu/myron/code")
import leaf_harness as L
import prod_loop as P
from sr_fix import run, REPOS

BUG = "facelessuser__soupsieve.a8080d97.lm_rewrite__6l7btd8y"
repo = os.path.join(REPOS, BUG)
vpy = L.venv_py(BUG)

run("git checkout -- . && git clean -fd", repo, 60)

# ---- 1. pick the mutation site from the CLEAN tree: a condition line that
# is in the pseudo-class parsing region (same function family as the cards)
target_file = "soupsieve/css_parser.py"
fp = os.path.join(repo, target_file)
src = open(fp, encoding="utf-8").read()

# candidate: RUNTIME-scope mutation (SCOPE BOUNDARY, measured: flag flips
# in the import-time path kill ALL test collection — zero coverage is
# possible, teacher-tier territory). This site breaks pseudo-class
# handling at runtime only: imports survive, tests fail with assertions,
# SBFL can localize.
mutations = [
    ("elif not complex_pseudo and pseudo in PSEUDO_SIMPLE:",
     "elif not complex_pseudo and pseudo not in PSEUDO_SIMPLE:"),
]
applied = None
for old, new in mutations:
    if old in src:
        src2 = src.replace(old, new, 1)
        applied = (old, new)
        break
if not applied:
    print("no mutation site found in clean tree — audit again")
    sys.exit(2)

# ---- 3. discover failing tests by execution (brokenness proof).
# BROKENNESS = the suite's outcome changed vs the clean baseline:
# fewer passes, OR errors, OR failures — NOT just FAILED lines
# (measured: flag-flips surface as SelectorSyntaxError collection
# ERRORS, 82 of them, not FAILED lines).
def suite_outcome(extra=""):
    p = subprocess.run(
        f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider tests '
        f'--tb=no --continue-on-collection-errors {extra} 2>&1',
        cwd=repo, capture_output=True, text=True, shell=True, timeout=900,
        encoding="utf-8", errors="replace")
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    me = re.findall(r"(\d+) error", out)
    return (p.returncode, int(mp[-1]) if mp else 0,
            int(me[-1]) if me else 0), out

# clean baseline (tree is clean at this point — nothing written yet)
(base_rc, base_pass, base_err), _ = suite_outcome()
print(f"CLEAN BASELINE: rc={base_rc} passed={base_pass} errors={base_err}")

# ---- 2. write the mutated tree
with open(fp, "w", encoding="utf-8", newline="") as fh:
    fh.write(src2)
print(f"MUTATION APPLIED: {applied[0][:60]} -> {applied[1][:60]}")

p_mut = subprocess.run(
    f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider tests '
    f'--tb=no --continue-on-collection-errors',
    cwd=repo, capture_output=True, text=True, shell=True, timeout=900,
    encoding="utf-8", errors="replace")
mut_out = (p_mut.stdout or "") + (p_mut.stderr or "")
mp = re.findall(r"(\d+) passed", mut_out)
me = re.findall(r"(\d+) error", mut_out)
mut_pass = int(mp[-1]) if mp else 0
mut_err = int(me[-1]) if me else 0
print(f"MUTATED: rc={p_mut.returncode} passed={mut_pass} errors={mut_err}")
broken = (mut_pass < base_pass) or (mut_err > base_err)
if not broken:
    print("mutation did not break any test — pick a different site")
    run("git checkout -- .", repo, 60)
    sys.exit(2)
print(f"BROKENNESS PROVEN: {base_pass - mut_pass} tests lost, "
      f"{mut_err - base_err} errors gained")
# anchor targets: the ERRORING test files (traceback reaches the raise
# site) PLUS passing test files — error-class bugs can't produce coverage
# from failing tests (import dies), but PASSING tests on the mutated tree
# still EXECUTE the sick function (measured: 4 passed on the mutated tree)
err_files = re.findall(r"ERROR (tests/\S+?\.py)", mut_out)
all_tests = []
for root_, _, files_ in os.walk(os.path.join(repo, "tests")):
    for f_ in files_:
        if f_.endswith(".py") and f_.startswith("test_"):
            rel = os.path.relpath(os.path.join(root_, f_), repo).replace("\\", "/")
            all_tests.append(rel)
passing_files = [t for t in all_tests if t not in set(err_files)][:3]
f2p = list(dict.fromkeys(err_files))[:4] + passing_files
print(f"  anchor targets: {f2p[:4]} + {passing_files[:2]}")

# ---- 4. run tier 0c with the family rule. Keep the REAL bug id — tier 0c
# derives the venv path from it (measured: synthetic id -> missing venv ->
# 'The system cannot find the path specified'). No own-card exists for the
# synthetic case, so exclusion is intact and any green is transfer.
e2 = {"id": BUG,
      "problem_statement":
          "Selector pseudo-class handling is inverted: conditions match the "
          "wrong branch set, so first-child selectors return no matches."}
rev = f"--- a/{target_file}\n+++ b/{target_file}\n" \
      f"@@\n-{applied[1]}\n+{applied[0]}\n"
revp = os.path.join(repo, "_rev.patch")
open(revp, "w", encoding="utf-8", newline="\n").write(rev)
solved, note, blocks = P.rule_guided_eye(
    e2, repo, [target_file], f2p, revp)
print(f"TIER 0c: {note}")
if solved:
    print("\n==== SYNTHETIC VARIANT GREEN: same sickness, new toy, "
          "solved by family rule ====")
else:
    print("\n==== SYNTHETIC VARIANT RED — notes above name the link ====")
run("git checkout -- . && git clean -fd", repo, 60)
