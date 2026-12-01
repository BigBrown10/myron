"""amd_test.py — DeepSeek-V4.1-Flash (AMD endpoint) on oauthlib SR edit + repair."""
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
BASE = "https://api.tokenlab.amd.com/v1"
MODEL = "DeepSeek-V4.1-Flash"


def load_key():
    with open("C:/Users/edogu/rivalnet/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "AMD_API_KEY":
                return value.strip()
    raise RuntimeError("no AMD_API_KEY")


KEY = load_key()


def call(prompt):
    body = json.dumps({"model": MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2}).encode()
    req = urllib.request.Request(BASE + "/chat/completions", data=body, headers={
        "Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.loads(r.read())
    raw = (resp["choices"][0]["message"].get("content") or "")
    return raw, time.time() - t0


exam = {}
for l in open("C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl", encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e = exam[BUG]
pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
f2p = pool["rows"][BUG]["f2p"]

# clean + inject (validated path)
run("git checkout -- . && git clean -fd", repo, 60)
open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8",
     errors="replace").write(e["patch"])
rc, _ = run("git apply _gold.patch", repo, 120)
print("inject rc:", rc, flush=True)
files = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
target = files[0]
src = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()

# verify F2P fails on buggy
argsfile = os.path.join(repo, "_f2p.txt")
open(argsfile, "w", encoding="utf-8").write("\n".join(f2p[:60]))
rc, out = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}', repo, 600)
print(f"buggy: {out.strip().splitlines()[-1][:80] if out.strip() else ''}", flush=True)

# SR edit round 1 (few-shot format prompt)
prompt = (
    f"You are a senior software repair engineer. File {target} contains a bug.\n\n"
    "OUTPUT FORMAT — follow EXACTLY, nothing else:\n"
    "### FIND\n<copy 3-10 exact lines from CURRENT CONTENT that contain the bug>\n"
    "### REPLACE\n<the corrected version of those lines>\n\n"
    "EXAMPLE (different file):\n"
    "### FIND\nif isinstance(value, cabc.Collection):\n    return list(value)\n"
    "### REPLACE\nif isinstance(value, (list, tuple, set)):\n    return list(value)\n\n"
    f"ISSUE:\n{e['problem_statement'][:2000]}\n\n"
    f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in f2p[:8])}\n\n"
    f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
    "OUTPUT:")
raw, dt = call(prompt)
print(f"round1: {len(raw)} chars in {dt:.0f}s", flush=True)
blocks = parse_sr(raw)
print("blocks:", len(blocks), flush=True)
if not blocks:
    open("C:/Users/edogu/myron/results/amd_r1.txt", "w", encoding="utf-8").write(raw)
    print("TAIL:", repr(raw[-300:]))
    sys.exit(1)
ok, msg = apply_sr(repo, target, blocks)
print("apply:", ok, msg[:80], flush=True)
if ok:
    rc, out = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                  repo, 600)
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    passed = int(mp[-1]) if mp else 0
    failed = int(mf[-1]) if mf else -1
    print(f"FIXED TREE: passed={passed} failed={failed}", flush=True)
    if failed == 0 and passed > 0:
        print("\n==== SOLVED ====")
    else:
        fail_tail = out.strip()[-800:]
        src2 = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()
        prompt2 = (
            f"Still failing. TEST OUTPUT:\n{fail_tail}\n\n"
            f"===== CURRENT CONTENT of {target} =====\n{src2[:9000]}\n\n"
            "The bug: validation conditions were INVERTED. Find and restore ALL "
            "of them.\n"
            "OUTPUT FORMAT: ### FIND / ### REPLACE blocks only.\n"
            "Multiple blocks allowed.")
        raw2, dt2 = call(prompt2)
        blocks2 = parse_sr(raw2)
        print(f"round2: {len(blocks2)} blocks in {dt2:.0f}s", flush=True)
        if blocks2:
            ok2, msg2 = apply_sr(repo, target, blocks2)
            print("  apply:", ok2, msg2[:80], flush=True)
            rc, out = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                          repo, 600)
            mp = re.findall(r"(\d+) passed", out)
            mf = re.findall(r"(\d+) failed", out)
            print(f"  FIXED TREE: passed={mp[-1] if mp else 0} failed={mf[-1] if mf else '?'}")
            if int(mf[-1]) == 0 and int(mp[-1]) > 0:
                print("\n==== SOLVED ROUND 2 ====")
            else:
                print("\n==== NOT SOLVED ====")
run("git checkout -- . && git clean -fd", repo, 60)
