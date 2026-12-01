"""sr_smoke.py — one-bug end-to-end smoke for the SR fixer (werkzeug)."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import attempt, run, EXAM, REPOS

ref = json.load(open(os.path.join(os.path.dirname(__file__), "..", "results", "rival_referee_40.json")))
ref_by_id = {r["id"]: r for r in ref["rows"]}
exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row

b = "pallets__werkzeug-2995"
repo = os.path.join(REPOS, b)
run("git checkout -- . && git clean -fd", repo, 60)
res = attempt("qwen3.5:4b", b, exam[b], repo, ref_by_id[b])
print(json.dumps(res, indent=1)[:800])
