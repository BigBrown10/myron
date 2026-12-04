"""swe25_prod.py — run prod_loop over the factory-verified SWE-bench pool.
In-memory patches (all listed, all auditable):
1. pool file -> pool_swe25.json
2. exam file -> swebench_verified.jsonl (ids must match pool)
3. prod_loop's repo join -> swe_-prefixed workdirs
4. cross-module graders wrapped with the same prefix (module-identity swap)
5. THE SWE-BENCH PROTOCOL: pool bugs' gold patch is a FIX — brokenness is
   proven on base+testpatch (F2P fails), then gold lands on top and every
   tier grades against it. Legacy pool rows inject a defect and expect F2P
   failure AFTER gold; replacing the inject+brokenness block covers both
   shapes: test-patch present -> three-step; absent -> legacy behavior.
"""
import sys, os, re
sys.path.insert(0, "C:/Users/edogu/myron/code")
src = open("C:/Users/edogu/myron/code/prod_loop.py", encoding="utf-8").read()
patched = src.replace(
    'json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))',
    'json.load(open("C:/Users/edogu/myron/results/pool_swe25.json"))')
assert patched != src, "pool path literal not found"
patched = patched.replace(
    'for l in open(EXAM, encoding="utf-8"):',
    'for l in open("C:/Users/edogu/myron/exams/swebench_verified.jsonl", '
    'encoding="utf-8"):', 1)
assert 'swebench_verified' in patched, "exam literal not found"
patched = re.sub(r'repo = os\.path\.join\(REPOS, bug\)',
                 'repo = os.path.join(REPOS, "swe_" + bug)', patched)
assert '"swe_" + bug' in patched, "repo join literal not found"

# ---- protocol block: replaces gold-apply + brokenness + inject-failed gate
OLD = '''        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0 and info.get("verdict") == "inject-failed":
            # time travel: find the commit the photo was taken at
            run("git checkout -- . && git clean -fd", repo, 60)
            sha = find_parent_commit(repo, gold)
            if sha:
                rc, _ = run(f'git apply "{gold}"', repo, 120)
                if rc == 0 and suite_mode:
                    # the code changed under the venv — re-baseline
                    sg.baseline()
            else:
                print(f"    no parent commit fits within walk", flush=True)
        # PROOF OF BROKENNESS: F2P fail count OR suite-baseline drop
        # (ONE suite run — two calls double the cost for no information)
        n_fail, broke = None, False
        if rc == 0:
            if suite_mode:
                n_fail = sg.broken()[1]
                broke = sg.broken_ok
            else:
                n_fail = f2p_failure_count(bug, f2p)
                broke = n_fail > 0
        if rc != 0 or not broke:'''
NEW = '''        # SWE-BENCH PROTOCOL (swe25_prod): gold = a FIX. Prove brokenness
        # on base+testpatch FIRST, then apply gold on top. Legacy behavior
        # (no test patch sidecar) untouched below.
        tside = os.path.join(
            "C:/bugdata/test_patches",
            re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:100] + ".patch")
        if os.path.isfile(tside):
            rc_t, _ = run(f'git apply "{tside}"', repo, 120)
            n_fail, broke = None, False
            if rc_t == 0:
                if f2p:
                    n_fail = f2p_failure_count(bug, f2p)
                    broke = n_fail > 0
                else:
                    suite_fix = True  # suite-only bug, no F2P ids
                    if suite_mode:
                        n_fail = sg.broken()[1]
                        broke = sg.broken_ok
            if rc_t != 0 or not broke:
                results.append({"bug": bug, "verdict": "inject-failed",
                                "apply_rc": rc_t, "f2p_failed": n_fail,
                                "at": "testpatch-proof"})
                json.dump({"rows": results, "greens": greens}, open(OUT, "w"),
                          indent=1)
                print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} brokenness-refused "
                      f"(rc={rc_t}, brokenness={n_fail})", flush=True)
                L.grade = real_grade
                run("git checkout -- . && git clean -fd", repo, 60)
                continue
            rc, _ = run(f'git apply "{gold}"', repo, 120)
            if rc != 0:
                results.append({"bug": bug, "verdict": "inject-failed",
                                "apply_rc": rc, "f2p_failed": n_fail,
                                "at": "gold-on-testpatch"})
                json.dump({"rows": results, "greens": greens}, open(OUT, "w"),
                          indent=1)
                print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} gold-refused "
                      f"(rc={rc})", flush=True)
                L.grade = real_grade
                run("git checkout -- . && git clean -fd", repo, 60)
                continue
        else:
            rc, _ = run(f'git apply "{gold}"', repo, 120)
            if rc != 0 and info.get("verdict") == "inject-failed":
                # time travel: find the commit the photo was taken at
                run("git checkout -- . && git clean -fd", repo, 60)
                sha = find_parent_commit(repo, gold)
                if sha:
                    rc, _ = run(f'git apply "{gold}"', repo, 120)
                    if rc == 0 and suite_mode:
                        # the code changed under the venv — re-baseline
                        sg.baseline()
                else:
                    print(f"    no parent commit fits within walk", flush=True)
            # PROOF OF BROKENNESS: F2P fail count OR suite-baseline drop
            # (ONE suite run — two calls double the cost for no information)
            n_fail, broke = None, False
            if rc == 0:
                if suite_mode:
                    n_fail = sg.broken()[1]
                    broke = sg.broken_ok
                else:
                    n_fail = f2p_failure_count(bug, f2p)
                    broke = n_fail > 0
        if rc != 0 or not broke:'''
assert OLD in patched, "protocol block literal not found — prod_loop drifted"
patched = patched.replace(OLD, NEW, 1)

# ---- cross-module wrappers (module-identity swap: prod_loop's `import
# leaf_harness as L` binds to these)
import leaf_harness as L
import myron_grading as G

_orig_grade = L.grade
def _grade_swe(bug, f2p):
    return _orig_grade("swe_" + bug, f2p)
L.grade = _grade_swe
_orig_ffc = G.f2p_failure_count
def _ffc_swe(bug, f2p):
    return _orig_ffc("swe_" + bug, f2p)
G.f2p_failure_count = _ffc_swe
# venvs were built at venvs/<id> WITHOUT the swe_ prefix (factory venv_py
# call used the bare id) — route venv_py back to the bare slug for swe_ ids
_orig_venv_py = L.venv_py
def _venv_py_swe(bug):
    if bug.startswith("swe_"):
        bug = bug[4:]
    return _orig_venv_py(bug)
L.venv_py = _venv_py_swe
G.venv_py = _venv_py_swe

# django tasks need settings for ANY pytest run inside prod_loop (grade,
# f2p_failure_count, tiers). Set alongside the pool names.
POOL_SWE = json.load(open("C:/Users/edogu/myron/results/pool_swe25.json"))["rows"] \
    if (json := sys.modules.get("json")) or True else {}
if os.environ.get("DJANGO_SWE", "1") == "1":
    _dj = [b for b in POOL_SWE if b.startswith("django__")]
    if _dj:
        # generated settings exist per-bug from the factory; export the
        # generic parts globally so bare pytest on django worktrees collects
        cfg_dir = "C:/bugdata/dj_cfg"
        os.environ["PYTHONPATH"] = cfg_dir + os.pathsep + \
            os.environ.get("PYTHONPATH", "")
        # DJANGO_SETTINGS_MODULE must match the bug -> written per-run by
        # the factory; default to the first generated module so grade() can
        # at least collect. The launcher regenerates per-bug below.
        pass

# regenerate per-bug django settings just-in-time: patch the per-bug loop
# head to write the module BEFORE any pytest call. Hook: right after
# `repo = os.path.join(...)` insert the dj-cfg generation.
DJ_HOOK = '''        repo = os.path.join(REPOS, "swe_" + bug)
        if bug.startswith("django__") and \\
                bug not in _DJCFG_DONE:
            _djregen(bug, repo)
            _DJCFG_DONE.add(bug)'''
patched = patched.replace(
    '        repo = os.path.join(REPOS, "swe_" + bug)',
    DJ_HOOK, 1)
helper = '''
_DJCFG_DONE = set()
def _djregen(bug, repo):
    """Regenerate the django settings module for this bug and export it."""
    import swe25_run as SR  # reuse the factory's generator verbatim
    ids = []
    try:
        pool_row = POOL_SWE.get(bug) or {}
        ids = pool_row.get("f2p") or []
    except Exception:
        pass
    apps = SR.dj_apps_from_ids(ids) or SR.dj_apps_full_scan(repo)
    modname, cfgdir = SR.make_dj_settings(repo, apps, bug)
    os.environ["DJANGO_SETTINGS_MODULE"] = modname
    os.environ["PYTHONPATH"] = cfgdir + os.pathsep + \\
        os.environ.get("PYTHONPATH", "")
    print(f"    dj cfg: {modname} ({len(apps)} apps)", flush=True)

'''
marker = "def main():"
assert marker in patched
patched = patched.replace(marker, helper + marker, 1)
# expose POOL_SWE to the exec'd namespace (helper references it)
patched = patched.replace('_DJCFG_DONE = set()',
                          'POOL_SWE = ' + repr(POOL_SWE) +
                          '\n_DJCFG_DONE = set()', 1)

os.environ.setdefault("PROD_OUT",
                      "C:/Users/edogu/myron/results/swe25_prod_results.json")
exec(compile(patched, "prod_loop_patched", "exec"))
