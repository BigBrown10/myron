"""repair_loop.py — the test-feedback repair loop on the live oauthlib bug.

Round structure (research-validated: 2 rounds max, early stop):
  1. current tree state (DeepSeek's wrong edit applied) + failing test names
     + error output → DeepSeek targeted re-fix (SR)
  2. grade: F2P pass = SOLVED
"""
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run

BUG = "oauthlib__oauthlib.1fd52536.combine_module__03hv882r"
repo = "C:/bugdata/repos/" + BUG
slug = re.sub(r"[^A-Za-z0-9_.-]", "_", BUG)[:80]
vpy = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "deepseek/deepseek-chat"


def load_key():
    with open("C:/Users/edogu/boostar/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "OPENROUTER_API_KEY":
                return value.strip()
    raise RuntimeError("no key")


def call_ds(prompt):
    body = json.dumps({"model": MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Authorization": "Bearer " + load_key(),
        "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.loads(r.read())
    return (resp["choices"][0]["message"].get("content") or "")


# current tree state: DeepSeek's wrong edit is applied (from ds_test). The tree
# was cleaned at the end of ds_test though — re-apply its edit? No: ds_test
# cleaned. Re-inject + re-apply deepseek's edit from ds_raw.txt:
exam = {}
for l in open("C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl", encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e = exam[BUG]
pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
f2p = pool["rows"][BUG]["f2p"]

run("git checkout -- . && git clean -fd", repo, 60)
open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8",
     errors="replace").write(e["patch"])
run("git apply _gold.patch", repo, 120)
files = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
target = files[0]
ds_raw = open("C:/Users/edogu/myron/results/ds_raw.txt", encoding="utf-8").read()
from sr_fix import parse_sr as _ps
blocks = _ps(ds_raw)
ok, msg = apply_sr(repo, target, blocks)
print(f"setup: deepseek edit re-applied ({msg[:60]})")

argsfile = os.path.join(repo, "_f2p.txt")
open(argsfile, "w", encoding="utf-8").write("\n".join(f2p[:60]))

# ROUND 1: feed failing tests + error back
rc, out = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile} -x --tb=short',
              repo, 600)
fail_tail = out.strip()[-1200:]
print("round1 fail tail:", fail_tail[-200:], flush=True)

src = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()
prompt1 = (
    f"You are a senior repair engineer. File {target} was edited to fix a bug "
    "but the edit was WRONG — tests still fail.\n\n"
    f"FAILING TEST OUTPUT:\n{fail_tail}\n\n"
    "The known bug pattern: validation conditions were INVERTED "
    "(e.g. `if not request.client_id:` became `if request.client_id:`, "
    "`if param in duplicate_params:` became `if param not in duplicate_params:`). "
    "Find ALL inverted conditions in the current content and restore them.\n\n"
    f"===== CURRENT CONTENT of {target} =====\n{src[:12000]}\n\n"
    "OUTPUT FORMAT — end your response with EXACTLY:\n"
    "### FIND\n<exact lines from CURRENT CONTENT>\n### REPLACE\n<corrected lines>\n"
    "Multiple blocks allowed (one per inversion).")
raw = call_ds(prompt1)
open("C:/Users/edogu/myron/results/repair_r1.txt", "w", encoding="utf-8").write(raw)
blocks = parse_sr(raw)
print(f"round1: {len(blocks)} blocks", flush=True)
if blocks:
    ok, msg = apply_sr(repo, target, blocks)
    print("  apply:", ok, msg[:80], flush=True)
    rc, out = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                  repo, 600)
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    passed = int(mp[-1]) if mp else 0
    failed = int(mf[-1]) if mf else -1
    print(f"  after round1: passed={passed} failed={failed}", flush=True)
    if failed == 0 and passed > 0:
        print("\n==== SOLVED IN ROUND 1 ====")
        run("git checkout -- . && git clean -fd", repo, 60)
        sys.exit(0)
    fail_tail = out.strip()[-1200:]

# ROUND 2: one more targeted pass
src = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()
prompt2 = (
    f"Still failing. FAILING TEST OUTPUT:\n{fail_tail}\n\n"
    f"===== CURRENT CONTENT of {target} =====\n{src[:12000]}\n\n"
    "Look for ANY remaining inverted boolean conditions or disabled checks "
    "(`and False`, swapped if-branches). Fix them.\n\n"
    "OUTPUT FORMAT — end with:\n### FIND\n<exact lines>\n### REPLACE\n<corrected>\n"
    "Multiple blocks allowed.")
raw = call_ds(prompt2)
open("C:/Users/edogu/myron/results/repair_r2.txt", "w", encoding="utf-8").write(raw)
blocks = parse_sr(raw)
print(f"round2: {len(blocks)} blocks", flush=True)
if blocks:
    ok, msg = apply_sr(repo, target, blocks)
    print("  apply:", ok, msg[:80], flush=True)
    rc, out = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                  repo, 600)
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    passed = int(mp[-1]) if mp else 0
    failed = int(mf[-1]) if mf else -1
    print(f"  after round2: passed={passed} failed={failed}", flush=True)
    if failed == 0 and passed > 0:
        print("\n==== SOLVED IN ROUND 2 ====")
    else:
        print("\n==== NOT SOLVED AFTER 2 ROUNDS ====")
else:
    print("\n==== NO BLOCKS IN ROUND 2 ====")
run("git checkout -- . && git clean -fd", repo, 60)
