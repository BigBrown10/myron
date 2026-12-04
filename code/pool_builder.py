"""pool_builder.py — THE TOY FACTORY. Rebuilds the 25 refused bugs as
entry-ready: unshallow -> find parent commit -> checkout -> FRESH venv
(venv + pip install -e . + pytest) -> env doctor -> baseline -> inject ->
proof of brokenness. Output: rebuilt_pool.json (entry-ready bugs).
Run BEFORE prod_loop; prod_loop's resume skips solved, re-attempts ready.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, "C:/Users/edogu/myron/code")
import leaf_harness as L
import myron_grading as G
from sr_fix import run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/rebuilt_pool.json"
GOLD_DIR = "C:/bugdata/gold_patches"

exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l); exam[row["id"]] = row
ledger = json.load(open("C:/Users/edogu/myron/results/prod_loop_results.json"))
refused = [r["bug"] for r in ledger["rows"]
           if "inject-failed" in r.get("verdict", "")]
print(f"POOL BUILDER: rebuilding {len(refused)} refused bugs", flush=True)

results = []
for k, bug in enumerate(refused):
    e = exam.get(bug)
    if not e:
        continue
    repo = os.path.join(REPOS, bug)
    vpy = L.venv_py(bug)
    print(f"[{k+1}/{len(refused)}] {bug[:44]}", flush=True)
    steps = {}

    # 1. unshallow
    subprocess.run("git fetch --unshallow --tags", cwd=repo, shell=True,
                   capture_output=True, timeout=600)

    # 2. find parent commit + checkout
    gold = os.path.join(GOLD_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:100] + ".patch")
    os.makedirs(GOLD_DIR, exist_ok=True)
    open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
    sha = None
    log = subprocess.run("git log --format=%H", cwd=repo, shell=True,
                         capture_output=True, text=True, timeout=120)
    shas = (log.stdout or "").split()[:300]
    for s in shas:
        subprocess.run(f"git checkout {s}", cwd=repo, shell=True,
                       capture_output=True, timeout=120)
        rc, _ = run(f'git apply --check "{gold}"', repo, 120)
        if rc == 0:
            sha = s
            break
    steps["parent_commit"] = sha[:10] if sha else None
    if not sha:
        print(f"    no fitting commit in history", flush=True)
        results.append({"bug": bug, "entry": False, "steps": steps})
        continue

    # 3. FRESH VENV — deterministic: delete the standard .venv dir and
    # recreate at the EXACT standard path (measured: the previous path
    # math created nothing -> every suite run hit a missing python)
    import shutil
    vroot = os.path.abspath(os.path.join(vpy, "..", ".."))
    shutil.rmtree(vroot, ignore_errors=True)
    subprocess.run(f'python -m venv "{vroot}"', shell=True,
                   capture_output=True, timeout=600)
    if not os.path.isfile(vpy):
        steps["fresh_venv"] = "FAILED: venv python missing"
        print(f"    venv creation FAILED at {vroot}", flush=True)
        results.append({"bug": bug, "entry": False, "steps": steps,
                        "sha": sha})
        continue
    subprocess.run(f'"{vpy}" -m pip install --quiet --upgrade pip', shell=True,
                   capture_output=True, timeout=300)
    subprocess.run(f'"{vpy}" -m pip install --quiet pytest', shell=True,
                   capture_output=True, timeout=300)
    setup = ("pyproject.toml" if os.path.isfile(os.path.join(repo, "pyproject.toml"))
             else "setup.py" if os.path.isfile(os.path.join(repo, "setup.py")) else None)
    if setup:
        subprocess.run(f'"{vpy}" -m pip install --quiet -e "{repo}"',
                       shell=True, capture_output=True, timeout=1800)
    for rf in ("requirements.txt", "requirements-dev.txt", "requirements_test.txt"):
        if os.path.isfile(os.path.join(repo, rf)):
            subprocess.run(f'"{vpy}" -m pip install --quiet -r "{repo}/{rf}"',
                           shell=True, capture_output=True, timeout=1800)
            break
    subprocess.run(f'"{vpy}" -m pip install --quiet -e "{repo}[test]"',
                   shell=True, capture_output=True, timeout=1800)
    steps["fresh_venv"] = True

    # 4. env doctor
    ok, installed = G.env_doctor(repo, vpy)
    steps["env_doctor"] = installed

    # 5. baseline
    rc_b, passed, errors = G.suite_outcome(repo, vpy)
    steps["baseline"] = f"passed={passed} errors={errors} rc={rc_b}"
    measurable = passed > 0 or (rc_b == 0)

    # 6. inject + brokenness
    entry = False
    if measurable:
        rc, _ = run(f'git checkout -- . && git clean -fd && git checkout {sha}', repo, 120)
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc == 0:
            _, p2, e2 = G.suite_outcome(repo, vpy)
            broke = p2 < passed or e2 > errors
            steps["brokenness"] = f"passed {passed}->{p2}, errors {errors}->{e2}"
            entry = broke
    results.append({"bug": bug, "entry": entry, "steps": steps,
                    "sha": sha})
    print(f"    ENTRY: {'READY' if entry else 'NO'} | {steps}", flush=True)
    run("git checkout -- . && git clean -fd", repo, 60)

json.dump({"rows": results}, open(OUT, "w"), indent=1)
ready = sum(1 for r in results if r["entry"])
print(f"\n==== POOL BUILDER: {ready}/{len(results)} ENTRY-READY ====", flush=True)
