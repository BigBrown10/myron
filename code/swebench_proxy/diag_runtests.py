"""Verify the runtests.py grader on one hard task (13551) end-to-end."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import run_proxy

tasks = json.load(open(run_proxy.HERE / "tasks_hard.json"))
tid = sys.argv[1] if len(sys.argv) > 1 else "django__django-13551"
repo = run_proxy.clone_task(dict(tasks[tid], instance_id=tid))
# self-heal like run_task does: strip any test patch left applied earlier
run_proxy.apply_patch(repo, tasks[tid]["test_patch"], reverse=True)
import subprocess as sp
sp.run(["git", "checkout", "--", "."], cwd=repo, capture_output=True)
sp.run(["git", "clean", "-fdq"], cwd=repo, capture_output=True)
ok, out = run_proxy.grade(tasks[tid], repo)
print("solved:", ok)
print(out[-600:])
