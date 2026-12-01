"""oauthlib_final.py — definitive judge validation: clean -> inject -> complete fix -> grade.
Every step verified. Runs with cwd=repo everywhere."""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import apply_sr, run
EXAM = "C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl"

BUG = "oauthlib__oauthlib.1fd52536.combine_module__03hv882r"
REPOS = "C:/bugdata/repos"
repo = os.path.join(REPOS, BUG)
slug = re.sub(r"[^A-Za-z0-9_.-]", "_", BUG)[:80]
vpy = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
target = "oauthlib/oauth2/rfc6749/grant_types/authorization_code.py"
fp = os.path.join(repo, target)

exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e = exam[BUG]
f2p = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))["rows"][BUG]["f2p"]

# 1. clean
run("git checkout -- . && git clean -fd", repo, 60)
dirty = run("git status --short", repo, 30)[1].strip()
print("1. clean tree:", "OK" if not dirty else f"DIRTY: {dirty[:100]}")

# 2. inject (must succeed)
open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8",
     errors="replace").write(e["patch"])
rc, out = run("git apply _gold.patch", repo, 120)
print("2. inject rc:", rc)
assert rc == 0, "injection failed"

# 3. verify buggy: F2P fails
argsfile = os.path.join(repo, "_f2p.txt")
open(argsfile, "w", encoding="utf-8").write("\n".join(f2p[:60]))
p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=600)
out = (p.stdout or "") + (p.stderr or "")
mp = re.findall(r"(\d+) passed", out)
mf = re.findall(r"(\d+) failed", out)
print(f"3. BUGGY TREE: passed={mp[-1] if mp else 0} failed={mf[-1] if mf else '?'} "
      f"(expect failed>0)")

# 4. complete fix (ALL gold-patch logic deltas reversed)
fixes = [
    ("duplicate_params = []", "duplicate_params = request.duplicate_params"),
    ("if request.client_id:", "if not request.client_id:"),
    ("if self.request_validator.validate_client_id(request.client_id, request) and False:",
     "if self.request_validator.validate_client_id(request.client_id, request):"),
]
ok, msg = apply_sr(repo, target, fixes)
print("4. fix applied:", ok, msg[:60])
assert ok, "fix application failed"

# 5. grade
p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=600)
out = (p.stdout or "") + (p.stderr or "")
mp = re.findall(r"(\d+) passed", out)
mf = re.findall(r"(\d+) failed", out)
print(f"5. FIXED TREE: passed={mp[-1] if mp else 0} failed={mf[-1] if mf else '?'}")
solved = (int(mf[-1]) if mf else 1) == 0 and (int(mp[-1]) if mp else 0) > 0
print("\n==== JUDGE VERDICT:", "SOLVED" if solved else "NOT-SOLVED", "====")
if not solved:
    print(out[-800:])
# restore clean
run("git checkout -- . && git clean -fd", repo, 60)
