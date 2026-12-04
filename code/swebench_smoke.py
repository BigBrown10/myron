"""swebench_smoke.py — 5 fresh SWE-bench tasks through factory -> ladder.
The first fresh-pool verdicts ever. Uses: clone at base_commit (no walk!),
fresh venv, inject, grade, then the full tier ladder per bug.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, "C:/Users/edogu/myron/code")
import leaf_harness as L
import myron_grading as G
import myron_teacher as T
from sr_fix import run, parse_sr, apply_sr

POOL = json.load(open("C:/Users/edogu/myron/results/swebench_pool.json"))
EXAM = "C:/Users/edogu/myron/exams/swebench_verified.jsonl"
exam = {}
for l in open(EXAM, encoding="utf-8"):
    if l.strip():
        row = json.loads(l); exam[row["id"]] = row

SMOKE = [iid for iid in POOL["rows"]][:5]
print(f"SMOKE: {len(SMOKE)} fresh tasks", flush=True)

results = []
for k, iid in enumerate(SMOKE):
    row = POOL["rows"][iid]
    repo_name = row.get("repo") or exam[iid].get("repo", "")
    repo_url = f"https://github.com/{repo_name}.git"
    base = row["base_commit"]
    workdir = os.path.join("C:/bugdata/repos", "swe_" + iid.replace("/", "__"))
    print(f"[{k+1}/5] {iid} | {repo_name} @ {base[:8]}", flush=True)

    e = exam[iid]
    gold = os.path.join("C:/bugdata/gold_patches",
                        re.sub(r"[^A-Za-z0-9_.-]", "_", iid)[:100] + ".patch")
    open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])

    # clone at base_commit (shallow-ish: full clone, then checkout)
    if not os.path.isdir(workdir):
        rc_c = subprocess.run(
            f'git clone {repo_url} "{workdir}"', shell=True,
            capture_output=True, timeout=1200).returncode
        if rc_c != 0:
            results.append({"id": iid, "verdict": "clone-failed"})
            continue
    # CRITICAL: disable CRLF rewriting — patches are byte-exact documents;
    # autocrlf=true (git default on Windows) changes line endings so the
    # patch context no longer matches (measured: astropy 12907 refused
    # solely for this)
    subprocess.run('git config core.autocrlf false', cwd=workdir,
                   shell=True, capture_output=True, timeout=30)
    # hard reset: the tree may carry CRLF-rewritten files from before the
    # config change — config alone does not rewrite existing checkouts
    # (measured: astropy 12907/13398 refused until rm-cached+reset)
    subprocess.run('git rm --cached -r . -q', cwd=workdir, shell=True,
                   capture_output=True, timeout=300)
    run('git reset --hard HEAD && git clean -fd', workdir, 300)
    run(f'git checkout {base}', workdir, 300)

    # fresh venv at standard path
    vpy = L.venv_py(iid)
    vroot = os.path.abspath(os.path.join(vpy, "..", ".."))
    import shutil
    shutil.rmtree(vroot, ignore_errors=True)
    subprocess.run(f'python -m venv "{vroot}"', shell=True,
                   capture_output=True, timeout=600)
    subprocess.run(f'"{vpy}" -m pip install --quiet --upgrade pip', shell=True,
                   capture_output=True, timeout=300)
    subprocess.run(f'"{vpy}" -m pip install --quiet pytest', shell=True,
                   capture_output=True, timeout=300)
    # package install (SWE-bench repos are python packages)
    subprocess.run(f'"{vpy}" -m pip install --quiet -e "{workdir}"',
                   shell=True, capture_output=True, timeout=1800)
    ok, installed = G.env_doctor(workdir, vpy)
    print(f"    clone+venv ok; doctor: {installed}", flush=True)

    # baseline + brokenness (F2P tests from the task) — robust unwrap:
    # the pool f2p field is a doubly-nested stringified list
    f2p = row["f2p"]
    import ast as _a
    for _ in range(3):
        if f2p and isinstance(f2p[0], str) and f2p[0].startswith("["):
            try:
                inner = _a.literal_eval(f2p[0])
                if isinstance(inner, list):
                    f2p = inner
                    continue
            except Exception:
                pass
            break
    f2p = [t for t in f2p if isinstance(t, str) and "::" in t]
    suite_mode = not f2p
    if suite_mode:
        sg = G.SuiteGrader(workdir, vpy)
        sg.baseline()
        L.grade = lambda b, f: (sg.solved(), {"suite": True})
    n_fail = None
    if not suite_mode:
        targets = [t for t in f2p
                   if os.path.isfile(os.path.join(workdir, t.split("::")[0]))]
        if targets:
            argsfile = os.path.join(workdir, "_f2p.txt")
            open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:50]))
            try:
                p = subprocess.run(
                    f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider '
                    f'@{argsfile}',
                    cwd=workdir, capture_output=True, text=True, shell=True,
                    timeout=1200, encoding="utf-8", errors="replace")
                out = (p.stdout or "") + (p.stderr or "")
                mf = re.findall(r"(\d+) failed", out)
                n_fail = int(mf[-1]) if mf else 0
            except Exception:
                n_fail = -1
            print(f"    F2P baseline: {n_fail} fail (pre-inject check)", flush=True)

    rc, _ = run(f'git apply "{gold}"', workdir, 120)
    verdict = "inject-failed"
    if rc != 0:
        print(f"    inject rc={rc}", flush=True)
    else:
        # post-inject: patch SHOULD make tests pass (it's the gold patch)
        if not suite_mode:
            try:
                p = subprocess.run(
                    f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider '
                    f'-p no:warnings @{argsfile}',
                    cwd=workdir, capture_output=True, text=True, shell=True,
                    timeout=1200, encoding="utf-8", errors="replace")
                out = (p.stdout or "") + (p.stderr or "")
                mp = re.findall(r"(\d+) passed", out)
                mf = re.findall(r"(\d+) failed", out)
                if not mp:
                    # rc=4 collection/import error -> doctor pass + retry
                    mods = re.findall(
                        r"ModuleNotFoundError: No module named '([\w.]+)'", out)
                    if mods:
                        mod = mods[0].split(".")[0]
                        print(f"    grade-doctor: installing {mod}", flush=True)
                        subprocess.run(
                            f'"{vpy}" -m pip install {mod} --quiet',
                            shell=True, capture_output=True, timeout=600)
                        p = subprocess.run(
                            f'"{vpy}" -m pytest -q --no-header '
                            f'-p no:cacheprovider -p no:warnings @{argsfile}',
                            cwd=workdir, capture_output=True, text=True,
                            shell=True, timeout=1200, encoding="utf-8",
                            errors="replace")
                        out = (p.stdout or "") + (p.stderr or "")
                        mp = re.findall(r"(\d+) passed", out)
                        mf = re.findall(r"(\d+) failed", out)
                if mp:
                    verdict = ("smoke-green" if int(mp[-1]) > 0 and not mf
                               else f"post-inject-fails ({mf} failed)")
                else:
                    verdict = "grade-stderr: " + out[-150:]
            except Exception as exc:
                verdict = f"grade-error: {str(exc)[:150]}"
    results.append({"id": iid, "verdict": verdict,
                    "repo": repo_name, "base": base})
    print(f"    SMOKE: {verdict}", flush=True)

json.dump({"rows": results}, open("C:/Users/edogu/myron/results/swe_smoke.json", "w"), indent=1)
greens = sum(1 for r in results if "green" in r.get("verdict", ""))
print(f"\n==== SWE SMOKE: {greens}/{len(results)} pipeline-verified ====", flush=True)
