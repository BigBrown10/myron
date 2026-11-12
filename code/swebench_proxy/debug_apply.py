"""Debug: apply task 1's test patch to its clone with the host's git and
print the real error that apply_patch's fallback path swallows."""
import json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).parent
tasks = json.loads((HERE / "tasks_hard.json").read_text())
tid = "django__django-11019"
repo = HERE / "repos" / tid

# reset tests dir first, like grade() does
subprocess.run(["git", "checkout", "--", "tests/"], cwd=repo, capture_output=True)
subprocess.run(["git", "clean", "-fdq", "tests/"], cwd=repo, capture_output=True)

patch = tasks[tid]["test_patch"]
r = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"],
                   input=patch, cwd=repo, capture_output=True, text=True,
                   encoding="utf-8", errors="replace")
print("rc =", r.returncode)
print("stdout:", r.stdout[-800:])
print("stderr:", r.stderr[-2000:])
