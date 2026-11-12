"""Diagnose the RuntimeError-at-collection class of failures.

Runs the exact failing test file via the harness's own docker_run and prints
the full output so the collection error body is visible (grade_tail only
keeps 400 chars).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import run_proxy

tasks = json.load(open(run_proxy.HERE / "tasks_hard.json" if "13551" in (sys.argv[1] if len(sys.argv) > 1 else "") else run_proxy.HERE / "tasks.json"))
tid = sys.argv[1] if len(sys.argv) > 1 else "django__django-12908"
repo = run_proxy.clone_task(dict(tasks[tid], instance_id=tid))
r1, o1 = run_proxy.apply_patch(repo, tasks[tid]["test_patch"])
print("test patch rc:", r1, o1[:120])
files = sorted(set(__import__("re").findall(
    r"diff --git a/(\S+\.py)", tasks[tid]["test_patch"])))
test_files = [f for f in files if "test" in f]
import run_proxy as rp
import shutil
shutil.copy(rp.HERE / 'conftest_inject.py', repo / 'tests' / 'conftest.py')
shutil.copy(rp.HERE / 'bsettings_template.py', repo / 'tests' / '_bsettings.py')
app_labels = sorted({f.split('tests/', 1)[-1].split('/')[0] for f in test_files if '/' in f})
rc, out = run_proxy.docker_run(
    repo,
    'cd tests && PYTHONPATH=/app/repo DJANGO_SETTINGS_MODULE=_bsettings BOOSTAR_TEST_APPS='
    + ','.join(app_labels) + ' python -m pytest '
    + ' '.join(f.split('tests/', 1)[-1] for f in test_files) + ' -q',
    timeout=300)
print("pytest rc:", rc)
print(out)
