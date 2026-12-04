"""swe25_run.py — SWE-bench smoke factory: fresh SWE-bench tasks -> pool.
Pipeline per task: clone at base_commit, fresh venv, clean-tree guarantee,
F2P proof-of-brokenness PRE-inject, inject gold, verify gold landed, F2P
green POST-inject -> smoke-green = entry-ready.

3 Dec fix (the inject-failed-everywhere bug, measured on all 25 leftovers):
- ROOT CAUSE: pool f2p ids are SWE-bench format ('test_x (mod.Class)' or
  bare 'test_x'); the old '::'-only filter emptied the list -> suite_mode
  -> the verdict update was guarded by `if not suite_mode:` -> a SUCCESSFUL
  git apply still recorded the initial 'inject-failed'. All 24 surviving
  workdirs carried the gold patch applied (reverse-check passes) while the
  ledger said inject-failed.
- FIX: converter SWE-bench id -> pytest node id (module file located under
  tests/ or repo root; class split by CamelCase suffix; bare names located
  by `git grep 'def name('`). Suite fallback ONLY for prose-only tasks
  (django-13569, django-16116) with honest non-green labels.
- ORDER fix: working-tree reset now happens BEFORE the F2P baseline
  (measured: leftover dirty trees from killed runs made the baseline lie).
- DIAG fix: git apply stderr captured into the results row (was discarded).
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

def task_python(repo: str, version: str) -> str:
    """Host python for a task (measured 3 Dec: sympy<=1.9 imports
    collections.Mapping, dead on 3.10+; django<=3.2 imports distutils
    AND py3.9 venvs dodge both walls. Green set = django>=4.1/sympy>=1.10
    on 3.12.)"""
    try:
        v = tuple(int(x) for x in version.split(".")[:2])
    except Exception:
        return sys.executable
    if repo == "django" and v < (4, 0):
        return PY39
    if repo == "sympy" and v < (1, 10):
        return PY39
    return sys.executable


# host pythons: 3.12 default; py3.9 for old-era repos. Measured: the box's
# 3.9 is uv-managed (py -0p shows AppData\Roaming\uv), NOT Programs\Python.
def _find_py39() -> str:
    cands = [
        r"C:\Users\edogu\AppData\Roaming\uv\python\cpython-3.9.25-windows-x86_64-none\python.exe",
        r"C:\Users\edogu\AppData\Local\Programs\Python\Python39\python.exe",
    ]
    for c in cands:
        if os.path.isfile(c):
            return c
    cand = shutil.which("py")
    if cand:
        r = subprocess.run(f'"{cand}" -V:3.9 -c "import sys; print(sys.executable)"',
                           capture_output=True, text=True, shell=True,
                           timeout=60, encoding="utf-8", errors="replace")
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip().splitlines()[-1].strip()
    return sys.executable


PY39 = _find_py39()

# repo-era versions from the dataset (drives per-task python choice)
try:
    import pyarrow.parquet as _pq
    VERSIONS = {r["instance_id"]: r["version"]
                for r in _pq.read_table(
                    "C:/Users/edogu/myron/results/swebench_verified.parquet"
                ).to_pylist()}
except Exception:
    VERSIONS = {}


def pymodule_to_node(mod: str) -> 'tuple[str, str]':
    """'model_fields.test_decimalfield.DecimalFieldTests' ->
    ('model_fields.test_decimalfield', 'DecimalTests'). Splits trailing
    CamelCase components off as class path (SWE-bench convention:
    file/module path is lowercase, test classes CamelCase)."""
    parts = mod.split(".")
    cls_parts = []
    while parts and re.match(r"^[A-Z]", parts[-1]):
        cls_parts.insert(0, parts.pop())
    return ".".join(parts), ".".join(cls_parts)


def f2p_to_pytest(raw_ids: 'list[str]', workdir: str,
                  tside: 'str | None' = None) -> 'tuple[list, list]':
    """SWE-bench FAIL_TO_PASS ids -> real pytest node ids.
    Forms: 'test_x (pkg.mod.Cls)' -> pkg/mod.py::Cls::test_x (module file
    found under tests/ then repo root); 'test_x' -> `git grep 'def test_x('`
    file(s)::test_x; prose -> unmatched.
    NEW (measured: sympy-12489's test only exists in the test patch, so
    git grep on the base tree finds nothing): when a test-patch sidecar is
    supplied, files it touches ending in test*.py are candidate hosts;
    'def <name>(' must appear in the patch's + lines or the host file.
    Returns (ids, unmatched)."""
    ids, unmatched = [], []
    tp_files: 'list[str]' = []
    if tside and os.path.isfile(tside):
        for line in open(tside, encoding="utf-8", errors="replace"):
            if line.startswith("+++ b/") and "test" in line:
                tp_files.append(line[6:].strip())

    def add(path, cls, name):
        nid = f"{path}::{cls}::{name}" if cls else f"{path}::{name}"
        if nid not in ids:
            ids.append(nid)

    def try_tp_files(name, cls=None):
        """Locate a bare test name in files the test patch touches or adds.
        At base the file may not contain the test yet (the patch ADDS it),
        so match against the patch's own + lines too."""
        for f in tp_files:
            host = os.path.join(workdir, f)
            if not os.path.isfile(host):
                continue
            added = ""
            if tside and os.path.isfile(tside):
                cur_target = None
                for line in open(tside, encoding="utf-8", errors="replace"):
                    if line.startswith("+++ b/"):
                        cur_target = line[6:].strip()
                        continue
                    if line.startswith(("--- a/", "diff ")):
                        cur_target = None
                        continue
                    if cur_target == f and line.startswith("+"):
                        added += line[1:]
            body = open(host, encoding="utf-8", errors="replace").read()
            if f"def {name}(" in added or f"def {name}(" in body:
                add(f, cls, name)
                return True
        return False

    for t in raw_ids:
        t = t.strip()
        m = re.match(r"^([\w\[\]<>]+) \(([\w.]+)\)$", t)
        if m:
            name, mod = m.group(1), m.group(2)
            rel, cls = pymodule_to_node(mod)
            relpath = rel.replace(".", "/")
            found = False
            for cand in (f"{relpath}.py", f"tests/{relpath}.py"):
                if os.path.isfile(os.path.join(workdir, cand)):
                    add(cand, cls, name); found = True; break
            if not found:
                # django test patches live under tests/<app>/; the module
                # path may map there even when the file check above misses
                if not try_tp_files(name, cls or None):
                    unmatched.append(t)
            continue
        if re.match(r"^[\w\[\]<>]+$", t):
            p = subprocess.run(f'git grep -lI "def {t}(" -- "*.py"',
                               cwd=workdir, shell=True, capture_output=True,
                               text=True, timeout=60,
                               encoding="utf-8", errors="replace")
            files = [l.strip() for l in (p.stdout or "").splitlines()
                     if l.strip()]
            if files:
                for f in files[:6]:
                    add(f, None, t)
            elif try_tp_files(t):
                pass
            else:
                unmatched.append(t)
            continue
        unmatched.append(t)
    return ids, unmatched


# --- django test-suite support (measured: django tests cannot run via bare
# pytest — they need DJANGO_SETTINGS_MODULE + the test apps in
# INSTALLED_APPS + migrations disabled; django's own runtests.py does this
# in-process. We mirror it as an EXTERNAL settings module (outside the repo
# so git clean can never eat it) + pytest-django. ---

DJ_ALWAYS = [
    "django.contrib.contenttypes", "django.contrib.auth",
    "django.contrib.sites", "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.admin.apps.SimpleAdminConfig",
    "django.contrib.staticfiles",
]
DJ_MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]
DJ_CONTRIB = {  # runtests.py CONTRIB_TESTS_TO_APPS
    "deprecation": ["django.contrib.flatpages", "django.contrib.redirects"],
    "flatpages_tests": ["django.contrib.flatpages"],
    "redirects_tests": ["django.contrib.redirects"],
}
DJ_SKIP = {"import_error_package", "test_runner_apps", "gis_tests"}


def dj_apps_from_ids(node_ids: 'list[str]') -> 'list[str]':
    """Test apps needed by F2P node ids: tests/<app>/... -> <app>."""
    apps = set()
    for nid in node_ids:
        parts = nid.split("::")[0].replace("\\", "/").split("/")
        if len(parts) >= 2 and parts[0] == "tests":
            apps.add(parts[1])
            apps.update(DJ_CONTRIB.get(parts[1], []))
    return sorted(apps)


def dj_apps_full_scan(workdir: str) -> 'list[str]':
    """All test apps with models (for whole-suite runs, runtests-style)."""
    apps = []
    tdir = os.path.join(workdir, "tests")
    for d in (sorted(os.listdir(tdir)) if os.path.isdir(tdir) else []):
        full = os.path.join(tdir, d)
        if not os.path.isdir(full) or d in DJ_SKIP or d.startswith("__"):
            continue
        if os.path.isfile(os.path.join(full, "models.py")) or \
                os.path.isdir(os.path.join(full, "models")):
            apps.append(d)
    return apps


def make_dj_settings(workdir: str, apps: 'list[str]', iid: str) -> 'tuple[str, str]':
    """Write an external django settings module (runtests.py equivalent).
    Returns (module_name, cfg_dir) for DJANGO_SETTINGS_MODULE/PYTHONPATH."""
    os.makedirs("C:/bugdata/dj_cfg", exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_]", "_", iid)
    tdir = os.path.join(workdir, "tests").replace("\\", "/")
    path = f"C:/bugdata/dj_cfg/djs_{safe}.py"
    templates = [{
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [f"{tdir}/templates"],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": [
            "django.template.context_processors.debug",
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
        ]},
    }]
    lines = [
        "# AUTO-GENERATED by swe25_run.py — django test settings",
        "# (mirrors tests/runtests.py: ALWAYS_INSTALLED_APPS, test apps,",
        "# migrations disabled, sqlite in-memory)",
        "import sys",
        f"sys.path.insert(0, r'{tdir}')",
        "from test_sqlite import *",
        f"INSTALLED_APPS = {DJ_ALWAYS!r} + {sorted(apps)!r}",
        'ROOT_URLCONF = "urls"',
        'STATIC_URL = "static/"',
        "SITE_ID = 1",
        'MIGRATION_MODULES = {"auth": None, "contenttypes": None, '
        '"sessions": None}',
        'SILENCED_SYSTEM_CHECKS = ["fields.W342"]',
        f"TEMPLATES = {templates!r}",
        f"MIDDLEWARE = {DJ_MIDDLEWARE!r}",
    ]
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    return f"djs_{safe}", "C:/bugdata/dj_cfg"


def run_pytest(argsfile: str, vpy: str, workdir: str,
               timeout: int = 1200, env: 'dict | None' = None) -> dict:
    """Run the F2P file; parse honest counts. fails=-1 means NO summary
    (collection/import error — never reported as 0)."""
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    try:
        p = subprocess.run(
            f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider '
            f'-p no:warnings @{argsfile}',
            cwd=workdir, capture_output=True, text=True, shell=True,
            timeout=timeout, encoding="utf-8", errors="replace",
            env=full_env)
        out = (p.stdout or "") + (p.stderr or "")
    except Exception as exc:
        return {"fails": -1, "passed": None, "tail": f"EXC {str(exc)[:200]}"}
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    if mf:
        fails = int(mf[-1])
    elif mp:
        fails = 0
    else:
        fails = -1
    return {"fails": fails,
            "passed": int(mp[-1]) if mp else None,
            "tail": out[-400:]}


RETRY_PKGS = {"distutils": "setuptools"}  # mod -> pip pkg (3.12 removed it)


def doctor_mods_from_tail(tail: str, vpy: str) -> 'list[str]':
    """Install missing modules from a pytest error tail (measured: old sympy
    imports distutils, removed in py3.12 -> venvs need setuptools)."""
    installed = []
    mods = re.findall(r"ModuleNotFoundError: No module named '([\w.]+)'", tail)
    for mod in mods:
        pkg = RETRY_PKGS.get(mod, mod.split(".")[0])
        if pkg:
            print(f"    grade-doctor: installing {pkg}", flush=True)
            r = subprocess.run(
                f'"{vpy}" -m pip install {pkg} --quiet', shell=True,
                capture_output=True, timeout=600)
            if r.returncode == 0:
                installed.append(pkg)
    return installed



def _run_factory():
    POOL = json.load(open("C:/Users/edogu/myron/results/swebench_pool.json"))
    EXAM = "C:/Users/edogu/myron/exams/swebench_verified.jsonl"
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l); exam[row["id"]] = row

    sel = json.load(open("C:/Users/edogu/myron/results/swe25_selected.json"))["selected"]
    SMOKE = [iid for iid in sel if iid in POOL["rows"]]
    import os as _os
    _shard = int(_os.environ.get("PROD_SHARD", "0"))
    _nshards = int(_os.environ.get("PROD_SHARDS", "1"))
    if _shard:
        SMOKE = [iid for i, iid in enumerate(SMOKE) if i % _nshards == _shard - 1]
        print(f"shard {_shard}/{_nshards}: {len(SMOKE)} tasks", flush=True)
    _prod_only = _os.environ.get("PROD_ONLY", "")
    if _prod_only:
        SMOKE = [iid for iid in SMOKE if _prod_only in iid]
        print(f"PROD_ONLY={_prod_only}: {len(SMOKE)} tasks", flush=True)
    # rerun file: replaces the shard selector when RERUN=1 (only failed ids,
    # in shard form so lanes stay balanced)
    if _os.environ.get("RERUN") == "1":
        rr = json.load(open("C:/Users/edogu/myron/results/swe25_rerun.json"))["selected"]
        rrset = set(rr)
        SMOKE = [iid for iid in SMOKE if iid in rrset]
        print(f"RERUN: {len(SMOKE)} of {len(rr)} failed tasks in this shard",
              flush=True)
    print(f"SMOKE: {len(SMOKE)} fresh tasks", flush=True)


    results = []
    for k, iid in enumerate(SMOKE):
        row = POOL["rows"][iid]
        repo_name = row.get("repo") or exam[iid].get("repo", "")
        repo_url = f"https://github.com/{repo_name}.git"
        base = row["base_commit"]
        workdir = os.path.join("C:/bugdata/repos", "swe_" + iid.replace("/", "__"))
        # host python per task-era (collections.Mapping / distutils walls)
        tver = VERSIONS.get(iid, "")
        PY = task_python(repo_name.split("/")[-1], tver)
        print(f"[{k+1}/{len(SMOKE)}] {iid} | {repo_name} {tver} @ {base[:8]} "
              f"| py={os.path.basename(os.path.dirname(os.path.dirname(PY)))}"
              if PY != sys.executable else
              f"[{k+1}/{len(SMOKE)}] {iid} | {repo_name} {tver} @ {base[:8]}",
              flush=True)

        e = exam[iid]
        gold = os.path.join("C:/bugdata/gold_patches",
                            re.sub(r"[^A-Za-z0-9_.-]", "_", iid)[:100] + ".patch")
        open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
        # SWE-bench protocol (measured 3 Dec): the F2P tests live in the
        # TEST PATCH, not the base tree — django-15731's test doesn't exist
        # in the repo at all until the test patch lands. Inject = gold + test.
        tside = os.path.join("C:/bugdata/test_patches",
                             re.sub(r"[^A-Za-z0-9_.-]", "_", iid)[:100] + ".patch")
        has_test_patch = os.path.isfile(tside) and os.path.getsize(tside) > 0
        if not has_test_patch:
            print("    NOTE: no test_patch sidecar (old-style pool bug?)",
                  flush=True)

        # clone at base_commit (shallow-ish: full clone, then checkout)
        if not os.path.isdir(workdir):
            rc_c = subprocess.run(
                f'git clone {repo_url} "{workdir}"', shell=True,
                capture_output=True, timeout=1200).returncode
            if rc_c != 0:
                results.append({"id": iid, "verdict": "clone-failed"})
                continue
        # CLONE VERIFICATION (measured: partial/failed clones passed as usable;
        # also measured: django-16527 kept a corrupt .git that rmtree silently
        # failed to clear — rename leftovers out instead of trusting the dir)
        v = subprocess.run('git rev-parse HEAD', cwd=workdir, shell=True,
                           capture_output=True, text=True)
        if v.returncode != 0:
            for i in range(4):
                broken = workdir + f".broken{i}"
                if not os.path.isdir(broken):
                    try:
                        os.rename(workdir, broken)
                    except OSError:
                        pass
                    break
            results.append({"id": iid, "verdict": "clone-verify-failed"})
            continue
        # CRLF off NOW, hard reset so existing files match bytes exactly
        subprocess.run('git config core.autocrlf false', cwd=workdir,
                       shell=True, capture_output=True, timeout=30)
        subprocess.run('git rm --cached -r . -q', cwd=workdir, shell=True,
                       capture_output=True, timeout=300)
        run('git reset --hard HEAD && git clean -fd', workdir, 600)
        run(f'git checkout {base}', workdir, 600)

        # fresh venv at standard path — built by the task-era python
        vpy = L.venv_py(iid)
        vroot = os.path.abspath(os.path.join(vpy, "..", ".."))
        import shutil
        shutil.rmtree(vroot, ignore_errors=True)
        subprocess.run(f'"{PY}" -m venv "{vroot}"', shell=True,
                       capture_output=True, timeout=600)
        subprocess.run(f'"{vpy}" -m pip install --quiet --upgrade pip', shell=True,
                       capture_output=True, timeout=300)
        subprocess.run(f'"{vpy}" -m pip install --quiet pytest', shell=True,
                       capture_output=True, timeout=300)
        # package install (SWE-bench repos are python packages)
        subprocess.run(f'"{vpy}" -m pip install --quiet -e "{workdir}"',
                       shell=True, capture_output=True, timeout=1800)
        ok, installed = G.env_doctor(workdir, vpy)
        # ORDER-CRITICAL reset (measured twice): pip install -e . on old-era
        # repos DIRTIES tracked files as a build side-effect — the reset must
        # come AFTER the venv build, immediately before measurement/inject
        print(f"    clone+venv ok; doctor: {installed}", flush=True)

        # unwrap the doubly-nested stringified f2p field
        import ast as _a
        raw = row["f2p"]
        for _ in range(3):
            if raw and isinstance(raw[0], str) and raw[0].startswith("["):
                try:
                    inner = _a.literal_eval(raw[0])
                    if isinstance(inner, list):
                        raw = inner
                        continue
                except Exception:
                    pass
                break
        raw = [t for t in raw if isinstance(t, str) and t.strip()]

        argsfile = os.path.join(workdir, "_f2p.txt")

        extra = {}
        suite_mode = False
        ids: 'list[str]' = []
        test_env = None
        if raw:
            ids, unmatched = f2p_to_pytest(raw, workdir, tside)
            extra["f2p_ids"] = ids[:12]
            if unmatched:
                extra["unmatched"] = unmatched[:4]
            print(f"    F2P: {len(ids)} pytest ids, {len(unmatched)} unmatched",
                  flush=True)
        if raw and not ids:
            suite_mode = True  # prose-only fail_tests (django-13569, 16116)

        # django test-suite support: settings module OUTSIDE the repo + env
        if repo_name.split("/")[-1] == "django":
            subprocess.run(f'"{vpy}" -m pip install --quiet pytest-django',
                           shell=True, capture_output=True, timeout=300)
            apps = (dj_apps_from_ids(ids) if ids else dj_apps_full_scan(workdir))
            modname, cfgdir = make_dj_settings(workdir, apps, iid)
            test_env = {"DJANGO_SETTINGS_MODULE": modname,
                        "PYTHONPATH": cfgdir}
            print(f"    django cfg: {modname} ({len(apps)} test apps)",
                  flush=True)

        # WORKING-TREE RESET — provenance gate BEFORE any measurement
        # (measured: sympy-13480's disk file carried the FIXED line from an
        # earlier killed run while HEAD had the buggy line; leftover dirty
        # trees from the 24 refl-turned runs would have graded the patch state)
        run('git checkout -- . && git clean -fd', workdir, 300)
        run(f'git checkout {base}', workdir, 300)
        run('git checkout -- .', workdir, 300)

        verdict = "inject-failed"
        if suite_mode:
            # prose-only fail_tests: only a suite-level, honestly-labeled gate.
            # runs under the django env too (suite_outcome inherits os.environ;
            # set it for this process's children for the duration)
            if test_env:
                _old = {k: os.environ.get(k) for k in test_env}
                os.environ.update(test_env)
            sg = G.SuiteGrader(workdir, vpy)
            sg.baseline()
            if getattr(sg, "base_pass", 0) == 0:
                verdict = "suite-unmeasurable"
            else:
                rc_i, apply_out = run(f'git apply "{gold}"', workdir, 120)
                if rc_i != 0:
                    extra["inject"] = apply_out[-300:]
                    print(f"    inject rc={rc_i}", flush=True)
                    verdict = "inject-failed"
                else:
                    rev_ok = run(f'git apply --reverse --check "{gold}"',
                                 workdir, 60)[0] == 0
                    extra["gold_reversible"] = rev_ok
                    solved = sg.solved()
                    # honest label: suite green is NOT a test-level proof
                    verdict = ("gold-reversible-suite-ok" if solved
                               else "gold-post-fails-suite")
                    extra["suite"] = getattr(sg, "broken_why", "")
            if test_env:
                for k2, v2 in _old.items():
                    if v2 is None:
                        os.environ.pop(k2, None)
                    else:
                        os.environ[k2] = v2
        elif ids:
            open(argsfile, "w", encoding="utf-8").write("\n".join(ids[:50]))
            # SWE-bench brokenness protocol: F2P must FAIL on base+test_patch
            # (test present, gold absent). The old order (F2P probe on bare
            # base) was wrong twice: tests absent pre-test-patch -> -1 error,
            # and if they existed they'd pass -> "no-brokenness".
            probe_tree_ok = True
            if has_test_patch:
                rc_t, t_out = run(f'git apply "{tside}"', workdir, 120)
                if rc_t != 0:
                    probe_tree_ok = False
                    extra["probe"] = f"test-patch preapply: {t_out[-200:]}"
                    print(f"    test-patch preapply rc={rc_t}", flush=True)
            pre = run_pytest(argsfile, vpy, workdir, env=test_env)
            if pre["fails"] == -1:
                # auto-repair: install missing modules, re-probe once
                if doctor_mods_from_tail(pre.get("tail") or "", vpy):
                    pre = run_pytest(argsfile, vpy, workdir, env=test_env)
            extra["pre_fail"] = pre["fails"]
            print(f"    F2P proof (base+testpatch): {pre['fails']} fail "
                  f"(of {len(ids)} ids)", flush=True)
            if not probe_tree_ok:
                verdict = "inject-failed"   # test patch itself refused
            elif pre["fails"] == -1:
                verdict = "f2p-pre-inject-error"
                extra["pre_out"] = pre["tail"]
            elif pre["fails"] == 0:
                verdict = "no-brokenness"   # ids pass without the fix: wrong
                extra["pre_out"] = pre["tail"]  # conversion or not a real bug
            else:
                # brokenness PROVEN; now full inject = gold on top of the
                # test-patched tree
                rc_i, apply_out = run(f'git apply "{gold}"', workdir, 120)
                if rc_i != 0:
                    extra["inject"] = apply_out[-300:]
                    print(f"    inject rc={rc_i}: {apply_out[-200:]}", flush=True)
                    verdict = "inject-failed"
                else:
                    extra["gold_reversible"] = run(
                        f'git apply --reverse --check "{gold}"',
                        workdir, 60)[0] == 0
                    post = run_pytest(argsfile, vpy, workdir, env=test_env)
                    mp, mf = post["passed"], post["fails"]
                    if mp is None:
                        # rc=4 collection/import error -> doctor pass + retry
                        mods = re.findall(
                            r"ModuleNotFoundError: No module named '([\w.]+)'",
                            post["tail"])
                        if mods:
                            mod = mods[0].split(".")[0]
                            print(f"    grade-doctor: installing {mod}",
                                  flush=True)
                            subprocess.run(
                                f'"{vpy}" -m pip install {mod} --quiet',
                                shell=True, capture_output=True, timeout=600)
                            post = run_pytest(argsfile, vpy, workdir,
                                              env=test_env)
                            mp, mf = post["passed"], post["fails"]
                    if mp is not None:
                        verdict = ("smoke-green" if mp > 0 and mf == 0
                                   else "gold-post-fails")
                        extra["post"] = f"passed={mp} fail={mf}"
                    else:
                        verdict = "grade-stderr"
                        extra["post_out"] = post["tail"]
        else:
            verdict = "no-f2p-data"

        results.append({"id": iid, "verdict": verdict,
                        "repo": repo_name, "base": base, **extra})
        print(f"    SMOKE: {verdict}", flush=True)

    out_path = os.environ.get(
        "PROD_OUT", "C:/Users/edogu/myron/results/swe25_results.json")
    json.dump({"rows": results}, open(out_path, "w"), indent=1)
    greens = sum(1 for r in results if r.get("verdict") == "smoke-green")
    other_greens = sum(1 for r in results if r.get("verdict")
                       == "gold-reversible-suite-ok")
    print(f"\n==== SWE SMOKE: {greens}/{len(results)} F2P-verified, "
          f"{other_greens} suite-only, ====", flush=True)


if __name__ == "__main__":
    _run_factory()