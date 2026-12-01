"""gen_transfer_v2.py — simplified prompt: same repo, same file family, show the pattern ON the target code.

Key change from v1: stop drowning the 4B model. The card says "inverted conditions
in auth validation" — the target bug IS in the same file family. Show the model:
1. The specific pattern found in the sibling bug (short, not the whole card)
2. The CURRENT buggy function (not the whole file)
3. "Apply the same fix here"

Also test with nemotron-lightning-30b (stronger than qwen-4b, free on NVIDIA).
"""
import json
import os
import re
import subprocess
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/gen_transfer_v2_results.json"
SOURCE_BUG = "oauthlib__oauthlib.1fd52536.combine_module__03hv882r"
TARGET_BUG = "oauthlib__oauthlib.1fd52536.lm_rewrite__90y8ho2d"
repo = os.path.join(REPOS, TARGET_BUG)
vpy = "C:/bugdata/venvs/oauthlib__oauthlib.1fd52536.combine_module__03hv/.venv/Scripts/python.exe"

with open("C:/Users/edogu/rivalnet/.env") as fh:
    NV_KEY = [l.split("=",1)[1].strip() for l in fh if l.startswith("NVIDIA_API_KEY")][0]
with open("C:/Users/edogu/boostar/.env") as fh:
    OR_KEY = [l.split("=",1)[1].strip() for l in fh if l.startswith("OPENROUTER_API_KEY")][0]

NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
OR_URL = "https://openrouter.ai/api/v1/chat/completions"


def call_model(url, key, model, prompt):
    body = json.dumps({"model": model,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.loads(r.read())
    msg = resp["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or "")


exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e_src = exam[SOURCE_BUG]
e_tgt = exam[TARGET_BUG]

# clean + inject target
run("git checkout -- . && git clean -fd", repo, 60)
gold = os.path.join(repo, "_gold.patch")
open(gold, "w", encoding="utf-8", newline="\n").write(e_tgt["patch"])
rc, _ = run(f'git apply "{gold}"', repo, 120)
print(f"inject rc: {rc}", flush=True)

# target file
tf = re.findall(r"\+\+\+ b/(\S+)", e_tgt["patch"])
target_file = next((f for f in tf if f.endswith(".py")), tf[0])
fp = os.path.join(repo, target_file)
tgt_src = open(fp, encoding="utf-8", errors="replace").read()

# source card (the pattern from combine_module)
card_path = os.path.join("C:/Users/edogu/myron/code/cards",
                         SOURCE_BUG.replace("/", "_") + ".json")
card = json.load(open(card_path, encoding="utf-8"))
pattern_lesson = card.get("pattern", {}).get("fix_pattern", "")
trigger = card.get("pattern", {}).get("trigger", "")
# get the actual FIND/REPLACE from the first edit
edits = card.get("edits", [])
example_find = edits[0]["find"][:300] if edits else ""
example_replace = edits[0]["replace"][:300] if edits else ""

print(f"target file: {target_file} ({len(tgt_src)} chars)", flush=True)
print(f"pattern: {pattern_lesson[:100]}", flush=True)

MODELS_TO_TEST = [
    ("nvidia", NV_KEY, "nvidia:nvidia/nemotron-3.5-lightning-30b-a3b",
     NVIDIA_URL, "nemotron-lightning-30b"),
    ("openrouter", OR_KEY, "deepseek/deepseek-chat",
     OR_URL, "deepseek-chat"),
]

results = []
for provider, key, model, url, label in MODELS_TO_TEST:
    prompt = (
        f"You are a software repair engineer working on the oauthlib codebase.\n\n"
        f"A bug was previously found and fixed in this codebase. The pattern was:\n"
        f'"{trigger}"\n'
        f"Fix approach: {pattern_lesson}\n\n"
        f"Example of what was changed (from a sibling bug):\n"
        f"FIND:\n{example_find}\nREPLACE:\n{example_replace}\n\n"
        f"NOW a DIFFERENT bug exists in the same file family. The current code "
        f"has inverted or broken validation logic.\n\n"
        f"ISSUE:\n{e_tgt['problem_statement'][:1500]}\n\n"
        f"===== CURRENT CONTENT of {target_file} =====\n{tgt_src[:8000]}\n\n"
        "Find the inverted/broken condition and fix it. Output ONLY:\n"
        "### FIND\n<exact lines from CURRENT CONTENT>\n"
        "### REPLACE\n<corrected lines>\n")

    try:
        raw = call_model(url, key, model, prompt)
    except Exception as exc:
        results.append({"model": label, "status": f"call-failed: {str(exc)[:60]}"})
        continue
    blocks = parse_sr(raw)
    print(f"  {label}: {len(blocks)} blocks from {len(raw)} chars", flush=True)
    if not blocks:
        results.append({"model": label, "status": "no-blocks"})
        continue
    ok, _ = apply_sr(repo, target_file, blocks)
    if not ok:
        results.append({"model": label, "status": "find-miss"})
        continue
    # grade
    ft = e_tgt.get("fail_tests") or []
    if isinstance(ft, str):
        import ast as _ast
        try:
            ft = _ast.literal_eval(ft)
        except Exception:
            ft = []
    if ft:
        argsfile = os.path.join(repo, "_t.txt")
        open(argsfile, "w", encoding="utf-8").write("\n".join(ft[:60]))
        p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                           cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
        out = (p.stdout or "") + (p.stderr or "")
        mp = re.findall(r"(\d+) passed", out)
        mf = re.findall(r"(\d+) failed", out)
        solved = p.returncode == 0 and mp and int(mp[-1]) > 0
        results.append({"model": label, "status": "solved" if solved else "tests-failed",
                        "passed": int(mp[-1]) if mp else 0,
                        "failed": int(mf[-1]) if mf else -1})
        print(f"  {label}: {'SOLVED' if solved else 'FAILED'} p={mp[-1] if mp else 0}", flush=True)
    else:
        results.append({"model": label, "status": "no-tests"})
    # reset for next model
    run("git checkout -- . && git clean -fd", repo, 60)

json.dump(results, open(OUT, "w"), indent=1)
print(f"\n==== TRANSFER V2 RESULTS ====")
for r in results:
    print(f"  {r.get('model', '?'):24s} {r['status']}")
