"""transfer_test.py — ONE new-bug-same-family test, full researched pipeline.

Subject: seperman__deepdiff (boolean-inversion family, per pattern_rules.json)
— a bug whose OWN memory card does not exist. Any green = cross-bug transfer.

Pipeline exercised (in order):
  INJECT (gold outside repo) -> VERIFY-BROKEN (proof of brokenness) ->
  TIER 0c PATTERN-REPLAY with drift guards:
    - family rule (k=1, disease-gated) from OTHER bugs' solves
    - one worked example from a DIFFERENT bug
    - own card excluded by construction
    - "Reply in English" + CJK tripwire (R1 research)
    - SR strict-match + aider verify-reflect retry (R1/R4 research)
  GRADE: F2P tests only.
No teacher. No same-bug memory. If this goes green, the learning claim has
its first live proof; if red, the notes show exactly which link failed.
"""
import json
import os
import re
import sys

sys.path.insert(0, "C:/Users/edogu/myron/code")
import leaf_harness as L
import prod_loop as P
from sr_fix import run, EXAM, REPOS

EXECUTOR = sys.argv[1] if len(sys.argv) > 1 else "gemma2:2b"
EXECUTOR = sys.argv[1] if len(sys.argv) > 1 else "gemma2:2b"
BUG = sys.argv[2] if len(sys.argv) > 2 else \
    "seperman__deepdiff.ed252022.lm_rewrite__t8ij5nxa"

exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row

e = exam.get(BUG)
if not e:
    cands = [b for b in exam if "deepdiff" in b]
    print("deepdiff not found; candidates:", cands)
    BUG = cands[0]
    e = exam[BUG]
print(f"TRANSFER TEST: {BUG}")
print(f"  family: boolean-inversion | own card: "
      f"{os.path.exists('C:/Users/edogu/myron/code/cards/' + re.sub(r'[^A-Za-z0-9_.-]', '_', BUG) + '.json')}")

repo = os.path.join(REPOS, BUG)
f2p = e["fail_tests"]
if isinstance(f2p, str):
    import ast as _a
    try:
        f2p = _a.literal_eval(f2p)
    except Exception:
        f2p = []
run("git checkout -- . && git clean -fd", repo, 60)
os.makedirs(P.GOLD_DIR, exist_ok=True)
gold = os.path.join(P.GOLD_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", BUG)[:100] + ".patch")
open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
rc, _ = run(f'git apply "{gold}"', repo, 120)
n_fail = P.f2p_failure_count(BUG, f2p)
print(f"  inject rc={rc}, proof-of-brokenness: {n_fail} tests fail")
if rc != 0 or n_fail <= 0:
    print("  -> inject/brokenness FAILED; transfer test not runnable")
    sys.exit(2)

pfiles = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
pfiles = [f for f in pfiles if f.endswith(".py")] or pfiles
print(f"  patch files: {pfiles[:3]}")

solved, note, blocks = P.rule_guided_eye(e, repo, pfiles, f2p, gold)
print(f"  tier 0c: {note}")
if solved:
    print("\n==== TRANSFER GREEN: new bug solved by FAMILY knowledge alone ====")
else:
    print("\n==== TRANSFER RED — see notes above; no teacher was called ====")
run("git checkout -- . && git clean -fd", repo, 60)
