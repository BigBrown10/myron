"""iso_test.py — set up fixed oauthlib tree, then run ONE F2P test alone with traceback."""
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

# setup: clean + inject + both-file fix (repeat of oauthlib_final2)
run("git checkout -- . && git clean -fd", repo, 60)
gold = os.path.join(repo, "_gold.patch")
open(gold, "w", encoding="utf-8", errors="replace").write(e["patch"])
rc, _ = run(f'git apply "{gold}"', repo, 120)
assert rc == 0
fixes1 = [
    ("duplicate_params = []", "duplicate_params = request.duplicate_params"),
    ("if request.client_id:", "if not request.client_id:"),
    ("if self.request_validator.validate_client_id(request.client_id, request) and False:",
     "if self.request_validator.validate_client_id(request.client_id, request):"),
]
ok1, _ = apply_sr(repo, target1, fixes1)
fixes2 = [
    ("raise errors.InvalidGrantError(request=request)  # Changed error type here",
     "raise errors.InvalidClientError(request=request)"),
    ("return headers, e.json, 500  # Changed status code here",
     "return headers, e.json, e.status_code"),
    ("return headers, json.dumps(token), 201  # Changed status code here",
     "return headers, json.dumps(token), 200"),
]
ok2, _ = apply_sr(repo, target2, fixes2)
print("setup:", ok1, ok2)

# run ONE failing test alone with full traceback
test = "tests/openid/connect/core/grant_types/test_authorization_code.py::OpenIDAuthCodeInterferenceTest::test_pkce_wrong_method"
p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider --tb=long "{test}"',
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=300)
out = (p.stdout or "") + (p.stderr or "")
print(f"isolated run rc={p.returncode}")
print(out[-1200:])
# restore
run("git checkout -- . && git clean -fd", repo, 60)
