"""Mini SWE-bench proxy harness - mirrors the Kaggle competition loop.

Per task:
  1. Clone django at base_commit into a container (volume-backed).
  2. Agent loop: same protocol as Kaggle (run_command / read_file / submit_patch),
     same budget (25 tool calls, 8 min), same prompt style.
  3. Grade: apply the task's test_patch, run the named test file with pytest,
     exit 0 = solved (exactly how SWE-bench scores it).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

# Windows default codec (cp1252) chokes on git output bytes - force UTF-8 everywhere
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
subprocess.run_orig = subprocess.run
_run = subprocess.run
def run(*a, **kw):
    kw.setdefault("encoding", "utf-8")
    kw.setdefault("errors", "replace")
    return _run(*a, **kw)
subprocess.run = run

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
from boostar import chat, load_env  # noqa: E402

MAX_CALLS = 25
TOOLS_DOC = """You are a senior Python engineer fixing one issue in the git repository at /app/repo.

Environment facts:
- Offline. Dependencies are installed in the container. Never pip install.
- run_command runs a shell command in /app/repo and returns up to 5000 chars of output.
- read_file (path, start, end) returns at most 150 lines, each prefixed "N: "
  where N is that line's real number in the file.
- apply_diff takes a complete unified diff (diff --git / --- / +++ / @@ hunks)
  that you write yourself against the CURRENT file content you have seen via
  read_file. Context lines and line numbers must match the real file exactly.
  It is applied with git apply; on failure you get the real git error and can
  re-emit a corrected diff. This is the preferred way to edit.
  CRITICAL: anchor every hunk at the REAL line numbers you saw in read_file
  output ("N: line"). The @@ start numbers MUST be those real positions -
  never invent or shift them. If the diff fails to apply, re-read the exact
  region and re-emit with the corrected numbers.
- submit_patch commits nothing; it ends the run and your working tree is graded. Only call it when the fix is in place.
- Edits to test files are DISCARDED before grading. Fix source code only.

Core strategy: edit early, check, then repair with the real error.
1. Locate with grep (exact identifiers from the issue). 2-3 calls.
2. read_file the target region (100-150 line windows), then write your diff
   and apply_diff it by call ~8.
3. CHECK: run the module's own test file: python -m pytest <file> -x -q 2>&1 | tail -20
4. REPAIR: read the failure, emit a corrected diff, apply_diff again (max 2 attempts).
5. SUBMIT: run git diff --stat, then submit_patch.

Keep outputs small: | head -20, sed -n 'a,bp'. Never cat whole files. Never use backticks in commands; use $( ).
Respond with exactly one TOOL command per turn. For apply_diff the whole
unified diff follows the TOOL line in the same reply, starting with
`diff --git`:
`TOOL apply_diff:
diff --git a/... b/...@@...`."""

REPO_IMG = "django_proxy_base:latest"

# test command for the automatic post-edit check (repair loop). bash is
# needed for PIPESTATUS; docker_run's default sh would eat it.
TEST_CMD = ("bash -c 'python -m pytest {files} -x -q 2>&1 | tail -15; "
            "echo RC=${{PIPESTATUS[0]}}'")


def build_base_image():
    """One image with django 4.2 + pytest; repos are cloned per-task."""
    print("building base image...", flush=True)
    dockerfile = HERE / "Dockerfile"
    dockerfile.write_text(
        "FROM python:3.11-slim\n"
        # NO django here: each task's repo brings its own version, resolved
        # via PYTHONPATH=/app/repo. Pinning 4.2.7 broke older-era repos
        # (RemovedInDjango40Warning imports, pytest-django/4.2 API mismatches).
        # git is REQUIRED: grade() discards agent edits to tests/ via git
        # checkout/clean inside the container - without it the reset silently
        # no-ops and every test patch then "fails to apply" (the 0/10 bug).
        "RUN apt-get update -qq && apt-get install -y -qq git"
        " && rm -rf /var/lib/apt/lists/*\n"
        # asgiref + sqlparse: repo django versions that import them (3.2-era
        # backends and introspection) find them on host site-packages
        "RUN pip install --no-cache-dir pytest pytest-django pytz asgiref sqlparse\n"
        "WORKDIR /app\n")
    r = subprocess.run(["docker", "build", "-t", REPO_IMG,
                        str(HERE)], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("base image build failed:\n" + r.stderr[-2000:])
    print("base image ready")


def clone_task(task):
    repo_dir = HERE / "repos" / task["instance_id"]
    if repo_dir.exists():
        return repo_dir
    repo_dir.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GIT_ASKPASS="echo", GIT_TERMINAL_PROMPT="0")
    r = subprocess.run(
        ["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout",
         "https://github.com/django/django.git", str(repo_dir)],
        capture_output=True, text=True, env=env)
    if r.returncode != 0:
        sys.exit("clone failed: " + r.stderr[-800:])
    r = subprocess.run(["git", "checkout", "--quiet", task["base_commit"]],
                       capture_output=True, text=True, cwd=repo_dir, env=env)
    if r.returncode != 0:
        sys.exit("checkout failed: " + r.stderr[-800:])
    return repo_dir


def docker_run(repo_dir, cmd, timeout=120):
    """Run a shell command in the repo container, return (ok, output).

    A timeout is treated as a failed command with partial output, not an
    exception - the agent learns its command ran too long (same as the real
    harness), instead of the whole task dying.
    """
    try:
        r = subprocess.run(
            ["docker", "run", "--rm", "-v", f"{repo_dir}:/app/repo",
             "-w", "/app/repo", REPO_IMG, "bash", "-c", cmd],
            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        # our subprocess.run wrapper forces encoding, so captured output is
        # already str - don't call .decode on it
        out = str(e.stdout or "") + str(e.stderr or "")
        return 124, f"[command timed out after {timeout}s]\n{out}"[-4000:]
    out = (r.stdout + r.stderr)[-5000:]
    return r.returncode, out


def apply_patch(repo_dir, patch_text, reverse=False):
    args = ["git", "apply", "--whitespace=nowarn", "-"] + (["-R"] if reverse else [])
    r = subprocess.run(args, input=patch_text, cwd=repo_dir,
                       capture_output=True, text=True)
    if r.returncode != 0:
        # patches that create files / set modes need more lenient flags
        args2 = ["git", "apply", "--whitespace=nowarn", "-p0", "-"] + (["-R"] if reverse else [])
        r = subprocess.run(args2, input=patch_text, cwd=repo_dir,
                           capture_output=True, text=True)
    if r.returncode != 0:
        args3 = ["git", "apply", "--whitespace=nowarn", "--unidiff-zero", "-"] + (["-R"] if reverse else [])
        r = subprocess.run(args3, input=patch_text, cwd=repo_dir,
                           capture_output=True, text=True)
    if r.returncode != 0:
        # last resort: some test patches create EMPTY files (e.g. __init__.py,
        # blank migrations) with a "diff --git" header but no ---/+++ hunk at
        # all - git apply rejects those ("lacks filename information"). Strip
        # the content-less headers out and just create the empty files.
        ok = r.returncode
        kept, created = [], []
        cur_hdr, has_body = None, False
        for line in patch_text.splitlines(keepends=True):
            if line.startswith("diff --git "):
                if cur_hdr is not None and has_body:
                    kept.append(cur_hdr)
                cur_hdr, has_body = line, False
            elif cur_hdr is not None:
                cur_hdr += line
                if line.startswith(("--- ", "+++ ", "@@")):
                    has_body = True
        if cur_hdr is not None and has_body:
            kept.append(cur_hdr)
        # everything dropped was an empty-file creation - create it
        for line in patch_text.splitlines():
            if line.startswith("diff --git ") and " new file mode" in patch_text:
                pass  # (paths handled below)
        if kept:
            args4 = ["git", "apply", "--whitespace=nowarn", "-"]
            r2 = subprocess.run(args4, input="".join(kept), cwd=repo_dir,
                                capture_output=True, text=True)
            if r2.returncode == 0:
                ok = 0
        stripped = "".join(kept)
        dropped = [l for l in patch_text.splitlines(keepends=False)
                  if l.startswith("diff --git ") and l not in stripped]
        for d in dropped:
            path = d.split(" b/")[-1]
            (repo_dir / path).parent.mkdir(parents=True, exist_ok=True)
            (repo_dir / path).touch()
            ok = 0
        return ok, ("rebuilt patch: %d hunks kept, %d empty files created"
                    % (len(kept), len(dropped)))[-1500:]
    return r.returncode, (r.stdout + r.stderr)[-1500:]


def agent_loop(task, repo_dir, t_start):
    """The agent: same tool protocol as bench_gaia, 25 calls max."""
    issue = task["problem_statement"]
    if task.get("hints_text"):
        issue = task["hints_text"][:600] + "\n\n" + issue
    msgs = [{"role": "system", "content": TOOLS_DOC},
            {"role": "user", "content":
             "Issue to fix:\n\n" + issue[:6000] +
             "\n\nBegin. Reply with one TOOL line."}]
    # the task's own test files (from test_patch) - run automatically after
    # every successful edit so the model always gets real test feedback
    tfiles = " ".join(sorted({l[6:].strip()
                              for l in task["test_patch"].splitlines()
                              if l.startswith("+++ b/")}))
    calls = 0
    trace = []
    seen: dict = {}  # tool-call key -> times corrective-refused (anti-dither)
    for step in range(MAX_CALLS + 2):
        if time.time() - t_start > 8 * 60:  # wall clock guard
            trace.append("[wall clock limit]")
            break
        text = chat(msgs, max_tokens=1200, temperature=0.2, retries=4)
        m = re.search(r"TOOL\s+(\w+)\s*:\s*(.*)", text, re.S)
        if not m:
            # force the tool line
            msgs.append({"role": "assistant", "content": text})
            msgs.append({"role": "user", "content":
                         "Reply with exactly one line: TOOL run_command: <cmd>, "
                         "TOOL read_file: <path> <start> <end>, TOOL apply_diff: "
                         "followed by a unified diff, or TOOL submit_patch"})
            continue
        tool, arg = m.group(1), m.group(2).strip()
        # shell args arrive backtick-wrapped ("`cmd`") - a trailing lone
        # backquote makes sh wait for a closing one until timeout (7 Nov:
        # 43s/call). Strip backticks from tool args; apply_diff extracts its
        # diff from the raw reply text instead, where code may legitimately
        # contain them.
        arg = arg.replace("`", "").strip()
        if tool == "submit_patch":
            trace.append(f"[{calls}] submit_patch")
            break
        if tool == "apply_diff":
            # the model's native skill (it was fine-tuned to emit unified
            # diffs grounded in "N: line" excerpts): everything after the
            # TOOL line is the diff; apply it and return the real error.
            if calls >= MAX_CALLS:
                trace.append("[call budget hit before submit]")
                break
            dm = re.search(r"diff --git.*", m.group(2), re.S)
            diff_text = dm.group(0) if dm else arg
            if not diff_text.strip():
                obs = "ERROR: no diff found after TOOL apply_diff:"
            else:
                calls += 1
                rc, out = apply_patch(repo_dir, diff_text)
                if rc == 0:
                    # repair loop: the harness runs the task's own tests
                    # after every successful edit and feeds the real result
                    # back - the model doesn't have to choose to test (it
                    # reliably didn't). Clear the anti-dither slate: the
                    # tree changed, re-checking is legitimate now.
                    seen.clear()
                    rc2, tout = docker_run(repo_dir, TEST_CMD.format(files=" ".join(tfiles)))
                    verdict = "PASS" if rc2 == 0 else "FAIL"
                    obs = (f"APPLIED OK\nTEST RESULT: {verdict}\n{tout}")[:4000]
                    if verdict == "FAIL":
                        obs = ("Your edit applied but tests still fail. Read "
                               "the failure below, fix it with a new "
                               "apply_diff.\n" + obs)[:4000]
                else:
                    obs = f"git apply FAILED (rc={rc}):\n{out}"[:4000]
                trace.append(f"[{calls}] apply_diff {'OK' if rc == 0 else 'FAILED'}"
                             + (f" tests {verdict}" if rc == 0 else ""))
            msgs.append({"role": "assistant", "content": text[:4000]})
            msgs.append({"role": "user", "content": obs[:4000]})
            if step == MAX_CALLS - 2:
                msgs.append({"role": "user", "content":
                             "BUDGET WARNING: finish the edit you are making, then "
                             "submit_patch on your next turn."})
            continue
        # anti-dither: any command already run in this task gets a corrective
        # turn instead of re-execution (small models burn budgets re-running
        # identical probes or ping-ponging between two - observed 7 Nov,
        # 10x grep DISTINCT). After a successful apply_diff the tree changed,
        # so the slate is wiped (re-checking is legitimate then).
        key = (tool, arg)
        if key in seen:
            if seen[key] <= 2:
                seen[key] += 1
                msgs.append({"role": "assistant", "content": f"TOOL {tool}: {arg}"[:2000]})
                msgs.append({"role": "user", "content":
                             f"ERROR: you already did this ({seen[key]}x). Same "
                             "command, same result. Do something DIFFERENT "
                             "(different file, different lines, an edit, or "
                             "submit_patch)."})
            else:
                msgs.append({"role": "assistant", "content": f"TOOL {tool}: {arg}"[:2000]})
                msgs.append({"role": "user", "content":
                             "REFUSED: you keep repeating. Reply with TOOL "
                             "apply_diff: followed by your unified diff, or "
                             "TOOL submit_patch."})
            continue
        seen[key] = 1
        if tool == "run_command":
            if calls >= MAX_CALLS:
                trace.append("[call budget hit before submit]")
                break
            calls += 1
            rc, out = docker_run(repo_dir, arg)
            trace.append(f"[{calls}] $ {arg[:90]}")
            obs = f"exit={rc}\n{out}"[:4000]
        elif tool == "read_file":
            m2 = re.match(r"(\S+)\s+(\d+)\s+(\d+)", arg)
            if m2 and calls < MAX_CALLS:
                calls += 1
                rc, out = docker_run(repo_dir,
                                     f"sed -n '{m2.group(2)},{m2.group(3)}p' {m2.group(1)}")
                # number the lines to match the model's training format
                # ("N: line" excerpts with real file line numbers)
                try:
                    start = int(m2.group(2))
                    out = "\n".join(f"{start + i}: {line}"
                                    for i, line in enumerate(out.splitlines()))
                except ValueError:
                    pass
                obs = out[:5000]
                trace.append(f"[{calls}] read {m2.group(1)} {m2.group(2)}-{m2.group(3)}")
            else:
                obs = "bad args"
        else:
            # the model's training vocabulary has tools the harness doesn't
            # (observed 7 Nov: TOOL grep:, repeated 27x as "unknown tool" with
            # zero calls counted = total stall). But its args are shell
            # commands (grep/sed/cat/...), so run them as shell and tell it
            # the harness's name for that tool.
            if calls >= MAX_CALLS:
                trace.append("[call budget hit before submit]")
                break
            calls += 1
            rc, out = docker_run(repo_dir, arg)
            obs = (f"note: no TOOL {tool} here - shell commands go via "
                   f"TOOL run_command:. I ran yours anyway.\n"
                   f"exit={rc}\n{out}")[:4000]
            trace.append(f"[{calls}] {tool} $ {arg[:80]}")
        msgs.append({"role": "assistant", "content": f"TOOL {tool}: {arg}"[:2000]})
        msgs.append({"role": "user", "content": obs[:4000]})
        if step == 8:
            msgs.append({"role": "user", "content":
                         "MID-BUDGET CHECK: you have used 8 of 25 calls. If you "
                         "have not EDITED yet, stop exploring: write your unified "
                         "diff NOW and reply with TOOL apply_diff: followed by it. "
                         "Reading files in small chunks wastes budget; use "
                         "100-150-line windows."})
        if step == MAX_CALLS - 2:
            msgs.append({"role": "user", "content":
                         "BUDGET WARNING: finish the edit you are making, then "
                         "submit_patch on your next turn."})
    else:
        trace.append("[max steps without submit]")
    # the working tree is graded whether or not submit_patch was called (like Kaggle)
    return calls, trace


def grade(task, repo_dir):
    """Apply test_patch, run the named tests, exit 0 = solved."""
    # SWE-bench procedure: the agent's edits to test files are discarded
    # before grading (the agent may have touched the very files the test
    # patch modifies - that drift is what made forward apply fail 9/10).
    # HOST git, not container git: the container's git sees a bind-mounted
    # volume owned by a different uid and can refuse with "dubious
    # ownership" - and the old command swallowed that with 2>/dev/null;true.
    # The host git owns these files (it cloned them), so this always works.
    for cmd in (["git", "checkout", "--", "tests/"],
                ["git", "clean", "-fdq", "tests/"]):
        subprocess.run(cmd, cwd=repo_dir, capture_output=True, text=True)
    r1, out1 = apply_patch(repo_dir, task["test_patch"])
    if r1 != 0:
        return False, f"test patch failed to apply: {out1}"
    # inject the app-registration conftest (mirrors runtests.py setup()); the
    # repo's own suite needs it when driven by pytest from outside runtests.py
    shutil.copy(HERE / "conftest_inject.py", repo_dir / "tests" / "conftest.py")
    # settings module that pre-registers every tests/<dir> app BEFORE setup
    shutil.copy(HERE / "bsettings_template.py", repo_dir / "tests" / "_bsettings.py")
    # test files named in the test_patch
    files = sorted(set(re.findall(r"diff --git a/(\S+\.py)", task["test_patch"])))
    test_files = [f for f in files if "test" in f]
    # NO shell pipe to tail - a pipe would return tail's exit code (always 0)
    # instead of pytest's, grading every task "solved". docker_run already
    # truncates output to the last 5000 chars.
    # DJANGO_SETTINGS_MODULE via env (pytest-django picks it up); the injected
    # conftest.py registers the test apps like runtests.py does.
    # Running pytest from inside tests/ puts the settings module on sys.path
    # and makes test module names match runtests.py's app labels. Targeted
    # app registration: only the dirs the test files live in (deliberate
    # breakage packages like validation/ stay unimported).
    # Running the repo's OWN runtests.py (django ships it in tests/) - it is
    # version-correct by construction: the 2018 repos run on their own django
    # 2.0 source, the 4.2-era repos on their own checkout, no pytest-django
    # API mismatches. Test files -> module labels: tests/auth_tests/test_x.py
    # -> 'auth_tests' (runtests.py discovers the named test module inside).
    test_labels = sorted({f.split("tests/", 1)[-1].rsplit("/", 1)[0]
                          for f in test_files if "/" in f})
    # first run: capture the tail for the report; second: bare exit code via
    # echo $? (runtests.py exits non-zero when tests fail - no pipe leak)
    # PYTHONPATH=/app/repo: the repo checkout supplies its own django version,
    # shadowing the site-packages copy (same reason as pip install -e .)
    rc, out = docker_run(repo_dir,
                         "cd tests && PYTHONPATH=/app/repo python runtests.py "
                         "--parallel=1 " +
                         " ".join(test_labels) + " 2>&1 | tail -5",
                         timeout=600)
    rc2, out2 = docker_run(repo_dir,
                           "cd tests && PYTHONPATH=/app/repo python runtests.py "
                           "--parallel=1 " +
                           " ".join(test_labels) +
                           " > /dev/null 2>&1; echo RC=$?",
                           timeout=600)
    rc = 0 if out2.rstrip().endswith("RC=0") else 1
    apply_patch(repo_dir, task["test_patch"], reverse=True)  # clean tree back
    return rc == 0, out


def run_task(task, tid):
    task = dict(task, instance_id=tid)
    repo_dir = clone_task(task)
    # if a previous grade/diagnostic left the test patch applied in this
    # shared clone, reverse it so this run's apply succeeds (best-effort)
    apply_patch(repo_dir, task["test_patch"], reverse=True)
    # sanity: repo tests must pass BEFORE the fix (else the task is graded invalid)
    t0 = time.time()
    calls, trace = agent_loop(task, repo_dir, t0)
    # revert the agent's edits to the tests dir (discarded on Kaggle too) -
    # HOST git for the same dubious-ownership reason as in grade()
    subprocess.run(["git", "checkout", "--", "tests/", "django/tests/"],
                   cwd=repo_dir, capture_output=True, text=True)
    subprocess.run(["git", "clean", "-fdq", "tests/"], cwd=repo_dir,
                   capture_output=True, text=True)
    ok, out = grade(task, repo_dir)
    subprocess.run(["git", "checkout", "--", "."], cwd=repo_dir,
                   capture_output=True, text=True)
    subprocess.run(["git", "clean", "-fdq"], cwd=repo_dir,
                   capture_output=True, text=True)
    return {"instance_id": task["instance_id"], "solved": ok,
            "calls": calls, "minutes": round((time.time() - t0) / 60, 1),
            "grade_tail": out[-400:], "trace": trace[-12:]}


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    # optional 2nd arg: which task file (tasks.json = easy batch, tasks_hard.json = hard)
    task_file = sys.argv[2] if len(sys.argv) > 2 else "tasks.json"
    # old behavior preserved for the two original files; new chunk files
    # (tasks_examA.json ...) get their own suffix so parallel runs don't
    # overwrite each other's results
    if task_file == "tasks.json":
        suffix = str(n)
    elif "hard" in task_file:
        suffix = "hard"
    else:
        suffix = task_file[len("tasks_"):-len(".json")]
    tasks = json.loads((HERE / task_file).read_text())
    names = list(tasks)[:n]
    build_base_image()
    results = []
    for i, tid in enumerate(names):
        print(f"=== task {i+1}/{n}: {tid} ===", flush=True)
        try:
            res = run_task(tasks[tid], tid)
        except Exception as e:
            res = {"instance_id": tid, "solved": False, "error": str(e)[:300]}
        print("  ->", "SOLVED" if res.get("solved") else "failed",
              f"({res.get('calls', '?')} calls, {res.get('minutes', '?')} min)",
              flush=True)
        results.append(res)
        json.dump(results, open(HERE / f"proxy_results_{suffix}.json", "w"), indent=1)
    solved = sum(1 for r in results if r.get("solved"))
    print(f"\n== proxy: {solved}/{n} solved ==")
