"""oauthlib_final2.py — both-file fix with absolute paths, every step verified."""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import apply_sr, run

BUG = "oauthlib__oauthlib.1fd52536.combine_module__03hv882r"
repo = os.path.join("C:/bugdata/repos", BUG)
slug = re.sub(r"[^A-Za-z0-9_.-]", "_", BUG)[:80]
vpy = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
target1 = "oauthlib/oauth2/rfc6749/grant_types/authorization_code.py"
target2 = "oauthlib/oauth2/rfc6749/grant_types/resource_owner_password_credentials.py"

exam = {}
for l in open("C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl", encoding="utf-8"):
    if l.strip():
        row = json.loads(l)
        exam[row["id"]] = row
e = exam[BUG]
f2p = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))["rows"][BUG]["f2p"]

# 1. clean
run("git checkout -- . && git clean -fd", repo, 60)
dirty = run("git status --short", repo, 30)[1].strip()
print("1. clean:", "OK" if not dirty else dirty[:80])

# 2. inject with ABSOLUTE patch path
gold = os.path.join(repo, "_gold.patch")
open(gold, "w", encoding="utf-8", errors="replace").write(e["patch"])
rc, out = run(f'git apply "{gold}"', repo, 120)
print("2. inject rc:", rc)
assert rc == 0, f"inject failed: {out[:200]}"

# verify buggy state actually has the bug line
src1 = open(os.path.join(repo, target1), encoding="utf-8", errors="replace").read()
print("   buggy marker present:", "duplicate_params = []" in src1)

# 3. apply complete fixes to BOTH files
fixes1 = [
    ("duplicate_params = []", "duplicate_params = request.duplicate_params"),
    ("if request.client_id:", "if not request.client_id:"),
    ("if self.request_validator.validate_client_id(request.client_id, request) and False:",
     "if self.request_validator.validate_client_id(request.client_id, request):"),
]
ok1, m1 = apply_sr(repo, target1, fixes1)
print("3a. file1 fixes:", ok1, m1[:60])
fixes2 = [
    ("raise errors.InvalidGrantError(request=request)  # Changed error type here",
     "raise errors.InvalidClientError(request=request)"),
    ("return headers, e.json, 500  # Changed status code here",
     "return headers, e.json, e.status_code"),
    ("return headers, json.dumps(token), 201  # Changed status code here",
     "return headers, json.dumps(token), 200"),
]
ok2, m2 = apply_sr(repo, target2, fixes2)
print("3b. file2 fixes:", ok2, m2[:60])
assert ok1 and ok2, "fix application failed"

# 4. grade with ABSOLUTE argsfile and cwd=repo
argsfile = os.path.join(repo, "_f2p.txt")
open(argsfile, "w", encoding="utf-8").write("\n".join(f2p[:60]))
p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
out = (p.stdout or "") + (p.stderr or "")
mp = re.findall(r"(\d+) passed", out)
mf = re.findall(r"(\d+) failed", out)
print(f"4. FIXED TREE: passed={mp[-1] if mp else 0} failed={mf[-1] if mf else '?'}")
solved = (int(mf[-1]) if mf else 1) == 0 and (int(mp[-1]) if mp else 0) > 0
print("\n==== JUDGE VERDICT:", "SOLVED" if solved else "NOT-SOLVED", "====")
if not solved:
    print(out[-500:])
run("git checkout -- . && git clean -fd", repo, 60)
