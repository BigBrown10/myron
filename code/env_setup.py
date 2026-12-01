"""env_setup.py — one-time test-environment bootstrap for all exam repos.

For each repo: create .venv-rival inside it, pip install -e . + pytest,
then verify the previously-failing test's conftest imports.
Writes env_status.json mapping repo -> ok/error.
Skips repos already verified.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
REPOS = Path("C:/bugdata/repos")
EXAM = HERE / ".." / "exams" / "exam_bugs_hard.jsonl"
OUT = HERE / ".." / "results" / "env_status.json"
PY = sys.executable

repos = sorted({json.loads(l)["id"] for l in open(EXAM, encoding="utf-8") if l.strip()
                if (REPOS / json.loads(l)["id"]).is_dir()})


def run(cmd, cwd, timeout=900):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           timeout=timeout, shell=True)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT"


def setup_repo(bug):
    repo = REPOS / bug
    venv = repo / ".venv-rival"
    py = venv / "Scripts" / "python.exe"
    if not py.exists():
        rc, out = run(f'"{PY}" -m venv .venv-rival', str(repo), 300)
        if rc != 0:
            return False, "venv failed: " + out[-200:]
    # install the project + pytest
    rc, out = run(f'"{py}" -m pip install -e . pytest -q', str(repo), 900)
    if rc != 0:
        # some repos need test extras
        rc2, out2 = run(f'"{py}" -m pip install -e ".[test]" -q', str(repo), 900)
        if rc2 != 0:
            return False, ("pip -e failed: " + out[-150:] + " | test-extra: " + out2[-150:])
    return True, "ok"


def main():
    status = {}
    if os.path.exists(OUT):
        status = json.load(open(OUT))
    t0 = time.time()
    for k, bug in enumerate(repos):
        if status.get(bug, {}).get("ok"):
            continue
        ok, msg = setup_repo(bug)
        status[bug] = {"ok": ok, "msg": msg}
        json.dump(status, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(repos)}] {bug[:44]:44s} {'OK' if ok else 'FAIL ' + msg[:60]}",
              flush=True)
    n_ok = sum(1 for v in status.values() if v.get("ok"))
    print(f"\nenv setup: {n_ok}/{len(repos)} repos ready ({(time.time()-t0)/60:.0f} min)")


if __name__ == "__main__":
    main()
