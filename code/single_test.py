"""single_test.py — one bug, one strong fixer, SR format, real content, real judge.

The decisive 5-minute test: can nemotron-30B produce an SR edit that flips
oauthlib's 109 F2P tests? Uses the format-fixed prompt (few-shot example)
+ real injected file content + F2P grading.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run
from memory_cards import nemo_fix

BUG = "oauthlib__oauthlib.1fd52536.combine_module__03hv882r"
repo = "C:/bugdata/repos/" + BUG
slug = re.sub(r"[^A-Za-z0-9_.-]", "_", BUG)[:80]
vpy = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"

exam = {}
for l in open("C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl", encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e = exam[BUG]
pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
f2p = pool["rows"][BUG]["f2p"]

# 1. clean + inject (git apply — validated path)
run("git checkout -- . && git clean -fd", repo, 60)
open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8",
     errors="replace").write(e["patch"])
rc, _ = run("git apply _gold.patch", repo, 120)
print("inject rc:", rc)
files = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
target = files[0]
src = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()

# 2. verify F2P fails on buggy tree
argsfile = os.path.join(repo, "_f2p.txt")
open(argsfile, "w", encoding="utf-8").write("\n".join(f2p[:60]))
rc, out = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}', repo, 600)
print(f"buggy tree: rc={rc} | {out.strip().splitlines()[-1][:100] if out.strip() else ''}")

# 3. nemotron SR edit (format-fixed prompt with example)
prompt = (
    f"You are a senior software repair engineer. File {target} contains a bug "
    "(described below). Make the minimal edit that fixes it.\n\n"
    "OUTPUT FORMAT — follow EXACTLY, nothing else:\n"
    "### FIND\n<copy 3-10 exact lines from CURRENT CONTENT that contain the bug>\n"
    "### REPLACE\n<the corrected version of those lines>\n\n"
    "EXAMPLE of the format (different file):\n"
    "### FIND\nif isinstance(value, cabc.Collection):\n    return list(value)\n"
    "### REPLACE\nif isinstance(value, (list, tuple, set)):\n    return list(value)\n\n"
    f"ISSUE:\n{e['problem_statement'][:2000]}\n\n"
    f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in f2p[:8])}\n\n"
    f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
    "OUTPUT:")
raw = nemo_fix.__globals__ and None or None  # nemo_fix needs repo/target args
# call the teacher directly with our prompt
import memory_cards
import urllib.request

body = json.dumps({"model": "z-ai/glm-5.3-flash",
                   "messages": [{"role": "user", "content": prompt}],
                   "max_tokens": 8192, "temperature": 0.2}).encode()
req = urllib.request.Request(memory_cards.NEMO_URL, data=body, headers={
    "Authorization": "Bearer " + memory_cards._key(),
    "Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=300) as r:
    resp = json.loads(r.read())
msg = resp["choices"][0]["message"]
raw = (msg.get("content") or msg.get("reasoning_content") or "")
raw = raw.encode("ascii", "replace").decode()
print("nemotron raw:", len(raw), "chars")

blocks = parse_sr(raw)
print("blocks:", len(blocks))
if not blocks:
    print(repr(raw[:400]))
    sys.exit(1)

# 4. apply
ok, msg2 = apply_sr(repo, target, blocks)
print("apply:", ok, msg2[:100])
if not ok:
    sys.exit(1)

# 5. grade
rc, out = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}', repo, 900)
mp = re.findall(r"(\d+) passed", out)
mf = re.findall(r"(\d+) failed", out)
print(f"FIXED TREE: rc={rc} passed={mp[-1] if mp else 0} failed={mf[-1] if mf else '?'}")
print(out.strip().splitlines()[-1][:120] if out.strip() else "")
verdict = "SOLVED" if (rc == 0 and mp and int(mp[-1]) > 0) else "NOT-SOLVED"
print(f"\n==== {verdict} ====")
run("git checkout -- . && git clean -fd", repo, 60)
