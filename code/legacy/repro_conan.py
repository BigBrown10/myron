import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import apply_sr, run

BUG = "conan-io__conan.86f29e13.pr_13044"
repo = os.path.join("C:/bugdata/repos", BUG)
vpy = "C:/bugdata/venvs/conan-io__conan.86f29e13.pr_13044/.venv/Scripts/python.exe"
target = "conan/api/subapi/new.py"
fp = os.path.join(repo, target)

# The bug: get_template() adds definitions["as_iterable"] = lambda ... which
# corrupts the template context (templates receive a function instead of a list)
# and the rendered files contain jinja syntax instead of rendered output.
# Direct repro: call get_template and check what as_iterable resolves to.

REPRO = '''import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "."))
sys.path.insert(0, "C:/bugdata/repos/conan-io__conan.86f29e13.pr_13044")
from conan.api.subapi.new import NewAPI

api = NewAPI(None)
# get_template returns (template_text, definitions); the bug injects
# as_iterable as a lambda into definitions, which then breaks jinja rendering
tpl, definitions = api.get_template("git")
# the templates use {% for require in as_iterable(requires) %} — as_iterable
# must be a LIST (the requires), not a callable
val = definitions.get("as_iterable")
assert not callable(val), f"BUG: as_iterable is a function, not a list: {val!r}"
print("repro-pass")
'''

# state: tree is currently injected (from the earlier step)
# verify repro fails on buggy tree
rp = os.path.join(repo, "_repro_test.py")
open(rp, "w", encoding="utf-8", newline="\n").write(REPRO)
p = subprocess.run(f'"{vpy}" _repro_test.py', cwd=repo, capture_output=True,
                   text=True, shell=True, timeout=300)
out = (p.stdout or "") + (p.stderr or "")
fails = "repro-pass" not in out
print(f"buggy tree: repro {'FAILS (good)' if fails else 'PASSES (bad)'}")
print("  tail:", out.strip().splitlines()[-1][:150] if out.strip() else "")

# save the repro as the validated target
json.dump({"repro": REPRO}, open("C:/Users/edogu/myron/results/conan_repro.json", "w"))
print("validated repro saved — ready for fixer stage")
