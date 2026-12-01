"""ds_test.py — DeepSeek (via OpenRouter) on the oauthlib SR edit. Same decisive test."""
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
    raise RuntimeError("no OPENROUTER_API_KEY")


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
rc, _ = run("git apply _gold.patch", repo, 120)
print("inject rc:", rc, flush=True)
files = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
target = files[0]
src = open(os.path.join(repo, target), encoding="utf-8", errors="replace").read()

prompt = (
    f"You are a senior software repair engineer. File {target} contains a bug.\n\n"
    "OUTPUT FORMAT — you MUST end your response with EXACTLY this structure:\n"
    "### FIND\n<copy 3-10 exact lines from CURRENT CONTENT that contain the bug>\n"
    "### REPLACE\n<the corrected version of those lines>\n\n"
    f"ISSUE:\n{e['problem_statement'][:2000]}\n\n"
    f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in f2p[:8])}\n\n"
    f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
    "Analyze briefly, then END with the FIND/REPLACE blocks.")
body = json.dumps({"model": MODEL,
                   "messages": [{"role": "user", "content": prompt}],
                   "max_tokens": 8192, "temperature": 0.2}).encode()
req = urllib.request.Request(URL, data=body, headers={
    "Authorization": "Bearer " + load_key(),
    "Content-Type": "application/json"})
t0 = time.time()
with urllib.request.urlopen(req, timeout=600) as r:
    resp = json.loads(r.read())
raw = (resp["choices"][0]["message"].get("content") or "")
print(f"deepseek: {len(raw)} chars in {time.time()-t0:.0f}s", flush=True)
open("C:/Users/edogu/myron/results/ds_raw.txt", "w", encoding="utf-8").write(raw)

blocks = parse_sr(raw)
print("blocks:", len(blocks))
if not blocks:
    print("TAIL:", repr(raw[-400:]))
    sys.exit(1)
for f, rp in blocks[:2]:
    print("FIND:", repr(f[:80]))
    print("REPL:", repr(rp[:80]))

ok, msg = apply_sr(repo, target, blocks)
print("apply:", ok, msg[:100])
if ok:
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(f2p[:60]))
    rc, out = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                  repo, 900)
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    print(f"FIXED: rc={rc} passed={mp[-1] if mp else 0} failed={mf[-1] if mf else '?'}")
    verdict = "SOLVED" if (rc == 0 and mp and int(mp[-1]) > 0) else "NOT-SOLVED"
    print(f"\n==== {verdict} ====")
run("git checkout -- . && git clean -fd", repo, 60)
