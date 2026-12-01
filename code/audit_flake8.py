"""audit_flake8.py — full instrumented single-bug diagnostic.

Captures: injected file content, nemotron's raw response, extracted diff,
git apply error, and diffs the patch context against the real file.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import batch_v3
from batch_green import inject_bug
from both_fix import run, EXAM, REPOS

BUG = "PyCQA__flake8.cf1542ce.pr_1849"
repo = os.path.join(REPOS, BUG)

# 1. clean + inject
run("git checkout -- . && git clean -fd", repo, 60)
injected, files = inject_bug(BUG, batch_v3 and (lambda: None)() or "", ) if False else (None, None)
# use exam patch properly
exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e = exam[BUG]
from batch_green import inject_bug as _inj
injected, files = _inj(BUG, e.get("patch", ""))
print("injected:", injected, "| files:", files)

# 2. read real content of first file
target = files[0]
fp = os.path.join(repo, target)
src = open(fp, encoding="utf-8", errors="replace").read()
print(f"real content of {target}: {len(src)} chars")

# 3. nemotron with real content
prompt = (
    "You are a senior software repair engineer. Output a single unified diff "
    "(git format) that fixes the issue. ONLY the diff, no prose.\n"
    "CRITICAL: context lines must be copied EXACTLY from the CURRENT CONTENT "
    "below.\n\n"
    f"ISSUE:\n{e['problem_statement'][:3000]}\n\n"
    f"FAILING TESTS: {', '.join((e.get('fail_tests') or [])[:12])}\n\n"
    f"===== CURRENT CONTENT of {target} =====\n{src[:8000]}\n\n"
    "UNIFIED DIFF:")
raw = batch_v3.call_nemo(prompt)
print("raw response:", len(raw), "chars")
open(os.path.join(repo, "_nemo_raw.txt"), "w", encoding="utf-8").write(raw)

# 4. extract + try apply
diff = batch_v3.parse_diff(raw)
print("extracted diff:", len(diff), "chars")
open(os.path.join(repo, "_nemo.patch"), "w", encoding="utf-8", errors="replace").write(diff)
rc, out = run("git apply --3way _nemo.patch", repo, 120)
print("3way rc:", rc)
if rc != 0:
    rc2, out2 = run("git apply _nemo.patch", repo, 120)
    print("direct rc:", rc2)
    err = out2 or out
    print("apply error:", err[-400:])
    # 5. which file does the diff target?
    m = re.search(r"\+\+\+ b/(\S+)", diff)
    print("diff targets:", m.group(1) if m else "?")
    # show the diff's hunk header + first context lines
    hh = re.search(r"@@[^\n]+", diff)
    print("hunk header:", hh.group(0) if hh else "?")
    ctx = [l[1:].rstrip() for l in diff.splitlines() if l.startswith(" ")][:6]
    print("diff context lines:")
    for c in ctx:
        print("   ", repr(c[:70]))
    # 6. check if those context lines exist in the real file
    for c in ctx[:3]:
        print(f"   in real file: {c in src}")
