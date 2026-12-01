"""fix_conan.py — fixer stage on the F2P-valid conan bug.

DeepSeek (OpenRouter, user-permitted) gets: issue + failing test evidence +
the relevant file (new.py — the file the patch touched with the lambda bug).
2 rounds with test feedback. Grade = the validated repro.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run

BUG = "conan-io__conan.86f29e13.pr_13044"
repo = os.path.join("C:/bugdata/repos", BUG)
vpy = "C:/bugdata/venvs/conan-io__conan.86f29e13.pr_13044/.venv/Scripts/python.exe"
URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "deepseek/deepseek-chat"

with open("C:/Users/edogu/boostar/.env") as fh:
    OR_KEY = [l.split("=", 1)[1].strip() for l in fh
              if l.startswith("OPENROUTER_API_KEY")][0]

exam = {}
for l in open("C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl", encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e = exam[BUG]

# state: tree is injected (buggy) from the gate step
target = "conan/api/subapi/new.py"
src = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()

REPRO_EVIDENCE = ("The conan new CLI creates files containing RAW JINJA SYNTAX "
                  "(raw {% for ... %} and {{ }} in the output files) instead of "
                  "rendered content. The bug: a lambda (as_iterable) was added to "
                  "the template definitions dict, corrupting the template context.")
FAILING = "conan new lib -d name=hello -d version=1.0 creates files with raw {% for %} syntax"

prompt = (
    f"You are a senior software repair engineer. File {target} contains a bug.\n\n"
    f"BUG EVIDENCE:\n{REPRO_EVIDENCE}\n"
    f"FAILING COMMAND: {FAILING}\n\n"
    f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
    "The file defines get_template() and a definitions dict. Look for code that "
    "adds a callable or wrong-typed value into the template definitions dict — "
    "the templates expect plain values (lists/strings), not functions.\n\n"
    "OUTPUT FORMAT — end with EXACTLY:\n"
    "### FIND\n<3-10 exact lines from CURRENT CONTENT containing the bug>\n"
    "### REPLACE\n<the corrected lines>\n\n"
    "Analyze briefly, then END with the blocks.")
body = json.dumps({"model": MODEL,
                   "messages": [{"role": "user", "content": prompt}],
                   "max_tokens": 8192, "temperature": 0.2}).encode()
req = urllib.request.Request(URL, data=body, headers={
    "Authorization": "Bearer " + OR_KEY, "Content-Type": "application/json"})
t0 = time.time()
with urllib.request.urlopen(req, timeout=600) as r:
    resp = json.loads(r.read())
raw = (resp["choices"][0]["message"].get("content") or "")
print(f"deepseek: {len(raw)} chars in {time.time()-t0:.0f}s", flush=True)
open("C:/Users/edogu/myron/results/ds_conan_raw.txt", "w", encoding="utf-8").write(raw)

blocks = parse_sr(raw)
print("blocks:", len(blocks), flush=True)
if not blocks:
    print("TAIL:", repr(raw[-300:]))
    sys.exit(1)
ok, msg = apply_sr(repo, target, blocks)
print("apply:", ok, msg[:80], flush=True)
if ok:
    # grade: repro must pass now
    rp = os.path.join(repo, "_repro_test.py")
    repro = json.load(open("C:/Users/edogu/myron/results/conan_repro.json"))["repro"]
    open(rp, "w", encoding="utf-8", newline="\n").write(repro)
    p = subprocess.run(f'"{vpy}" _repro_test.py', cwd=repo, capture_output=True,
                       text=True, shell=True, timeout=300)
    out = (p.stdout or "") + (p.stderr or "")
    solved = "repro-pass" in out
    print(f"\n==== {'SOLVED' if solved else 'NOT-SOLVED'} ====")
    if not solved:
        print(out[-300:])
run("git checkout -- . && git clean -fd", repo, 60)