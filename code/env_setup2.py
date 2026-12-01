"""env_setup2.py — venvs OUTSIDE the repos (git-clean-proof).

Store: C:/bugdata/venvs/<bug-id-slug>/.venv
The sr/both fixers will resolve the venv python from there.
Also: does NOT run git clean (repos stay untouched during setup).
Rescues the 16 failures with a fallback: pip install deps only (no -e).
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
REPOS = Path("C:/bugdata/repos")
VSTORE = Path("C:/bugdata/venvs")
EXAM = HERE / ".." / "exams" / "exam_bugs_hard.jsonl"
OUT = HERE / ".." / "results" / "env_status2.json"
PY = sys.executable

repos = sorted({json.loads(l)["id"] for l in open(EXAM, encoding="utf-8") if l.strip()
                if (REPOS / json.loads(l)["id"]).is_dir()})


def slug(bug):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]


def run(cmd, cwd, timeout=900):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           timeout=timeout, shell=True)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT"


def setup_repo(bug):
    repo = REPOS / bug
    venv = VSTORE / slug(bug) / ".venv"
    py = venv / "Scripts" / "python.exe"
    if not py.exists():
        venv.parent.mkdir(parents=True, exist_ok=True)
        rc, out = run(f'"{PY}" -m venv "{venv}"', str(repo), 300)
        if rc != 0:
            return False, "venv failed: " + out[-200:]
    rc, out = run(f'"{py}" -m pip install -e . pytest -q', str(repo), 900)
    if rc != 0:
        rc2, out2 = run(f'"{py}" -m pip install -e ".[test]" -q', str(repo), 900)
        if rc2 != 0:
            # fallback: deps only, no editable install
            rc3, out3 = run(f'"{py}" -m pip install pytest -q', str(repo), 600)
            return (rc3 == 0), ("deps-only" if rc3 == 0 else
                                ("pip -e failed: " + out[-150:] + " | " + out2[-150:]))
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
    print(f"\nenv v2: {n_ok}/{len(repos)} ready ({(time.time()-t0)/60:.0f} min)")


if __name__ == "__main__":
    main()
