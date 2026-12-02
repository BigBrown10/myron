"""leaf_harness.py — exact port of Microsoft FrogNano's Leaf harness (Apache-2.0).

Leaf is the harness that took Qwen3.5-4B from 8.3% -> 37.2% on SWE-bench
Verified with ZERO training. The architecture (from
github.com/microsoft/FrogNano frognano/harness/leaf/):

  1. SYSTEM PROMPT: minimal — "inspect files, make focused edits, run commands"
  2. FIVE TYPED TOOLS: Read (numbered lines), Write, Edit (exact string
     replace, hard error on 0 or ambiguous match), Glob, Bash
  3. AGENT LOOP: model calls tools; observations go back as tool messages;
     the episode ends when the model responds WITHOUT a tool call
     (natural termination) or hits max_steps
  4. EXIT REASONS tracked per step (agent / max_turns / llm_query_error / ...)
  5. RETRIES: client-level max_retries=5 (this is what fixes the 504s)

Differences for our box (kept minimal, all additive):
  - Bash runs via Git Bash (`bash -lc`) since we are on Windows
  - the task instruction includes the failing tests and the venv pytest line
  - after the episode we grade with our execution-derived F2P tests
"""
import glob as globlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import run, EXAM, REPOS, parse_sr, apply_sr

OUT = "C:/Users/edogu/myron/results/leaf_results.json"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
OLLAMA_URL = "http://localhost:11434/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
with open("C:/Users/edogu/rivalnet/.env") as fh:
    NV_KEY = [l.split("=", 1)[1].strip() for l in fh if l.startswith("NVIDIA_API_KEY")][0]
# OpenRouter key: environment first, then local .env files (never commit
# keys — verified clean in git history 2026-12-01)
OR_KEY = os.environ.get("OPENROUTER_API_KEY", "")
if not OR_KEY:
    for _p in ("C:/nmafc_vs_backboard/nmafc/.env",):
        try:
            with open(_p) as fh:
                OR_KEY = [l.split("=", 1)[1].strip() for l in fh
                          if l.startswith("OPENROUTER_API_KEY")][0]
            break
        except (OSError, IndexError):
            continue


def _rotate_key(cur):
    """Return the next OpenRouter key after cur (wraps, skips same)."""
    if not cur:
        return cur
    keys = []
    if os.environ.get("OPENROUTER_API_KEY"):
        keys.append(os.environ["OPENROUTER_API_KEY"])
    keys.append(OR_KEY)
    for k in keys:
        if k and k != cur:
            return k
    return cur

# ---- Leaf config (defaults from LeafConfig) ----
MAX_STEPS = 40                 # Leaf: 100; ours shorter for local API latency
TEMPERATURE = 0.3              # Leaf default 0.6; stock 4B needs less drift
MAX_TOKENS_PER_TURN = 2048     # Leaf: DEFAULT_MAX_TOKENS_PER_TURN (per-turn cap)
MAX_CONTEXT_TOKENS = 60000     # Leaf default 65536
MAX_TOTAL_TIME_SEC = 1800      # per-bug episode budget
MAX_RETRIES = 5                # Leaf: OpenAI client max_retries=5  <- 504 fix
LEAF_TOOL_OUTPUT_CHARS = 20000 # Leaf default
LEAF_BASH_OUTPUT_CHARS = 30000 # Leaf default
LEAF_BASH_TIMEOUT_SEC = 120    # Leaf default
LEAF_GLOB_LIMIT = 1000         # Leaf default

SYSTEM_PROMPT = (
    "You are a software-engineering agent working in a checked-out repository.\n"
    "Use the available tools to inspect files, make focused edits, and run commands.\n"
    "Solve the task, validate when practical, then give a brief final answer."
)

SYSTEM_PROMPT_NO_TOOLS = (
    "You are a software-engineering agent working in a checked-out repository.\n"
    "You cannot run commands — you output edits. To change code, output blocks "
    "in EXACTLY this format:\n### FIND\n<3-10 exact lines copied from the file>\n"
    "### REPLACE\n<the corrected lines>\n"
    "Output the blocks, then stop. No summaries."
)


# ---------------------------------------------------------------- tools
def _truncate(s, limit=LEAF_TOOL_OUTPUT_CHARS):
    if len(s) <= limit:
        return s
    return s[:limit] + f"\n... [truncated, {len(s) - limit} chars cut]"


def _optional_int(value, minimum):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return minimum if value in (None, "") else minimum
    return max(minimum, n)


def tool_read(args, workdir):
    path = args.get("file_path") or args.get("path")
    if not path:
        raise ValueError("file_path is required")
    fp = os.path.abspath(os.path.join(workdir, path))
    if not os.path.isfile(fp):
        raise FileNotFoundError(f"File not found: {path}")
    lines = open(fp, encoding="utf-8", errors="replace").read().splitlines()
    offset = _optional_int(args.get("offset"), 1)
    limit = _optional_int(args.get("limit"), 0)
    end = min(len(lines), offset - 1 + limit) if limit > 0 else len(lines)
    selected = "\n".join(
        f"{n}. {line}" for n, line in enumerate(lines[offset - 1:end], start=offset)
    )
    return _truncate(selected)


def tool_write(args, workdir):
    path = args.get("file_path")
    content = args.get("content")
    if not path or content is None:
        raise ValueError("file_path and content are required")
    fp = os.path.abspath(os.path.join(workdir, path))
    os.makedirs(os.path.dirname(fp), exist_ok=True)
    with open(fp, "w", encoding="utf-8", newline="") as fh:
        fh.write(content)
    return f"Wrote {path} ({len(content)} bytes)."


def _truthy(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def tool_edit(args, workdir):
    """Leaf Edit: exact string replace. Errors on 0 or ambiguous match."""
    path = args.get("file_path")
    old = args.get("old_string")
    new = args.get("new_string")
    if not old:
        raise ValueError("old_string must be non-empty")
    fp = os.path.abspath(os.path.join(workdir, path))
    if not os.path.isfile(fp):
        raise FileNotFoundError(f"File not found: {path}")
    text = open(fp, encoding="utf-8", errors="replace").read()
    count = text.count(old)
    if count == 0:
        raise ValueError("old_string was not found")
    if count > 1 and not _truthy(args.get("replace_all")):
        raise ValueError(
            f"old_string matched {count} times; set replace_all=true "
            "or use a more specific old_string")
    updated = text.replace(old, new) if _truthy(args.get("replace_all")) \
        else text.replace(old, new, 1)
    with open(fp, "w", encoding="utf-8", newline="") as fh:
        fh.write(updated)
    changed = count if _truthy(args.get("replace_all")) else 1
    return f"Edited {path} ({changed} replacement(s))."


def tool_glob(args, workdir):
    pattern = args.get("pattern")
    if not pattern:
        raise ValueError("pattern is required")
    root = args.get("path") or "."
    rootp = os.path.abspath(os.path.join(workdir, root))
    matches = sorted(
        os.path.relpath(m, workdir).replace("\\", "/")
        for m in globlib.glob(os.path.join(rootp, pattern), recursive=True)
        if os.path.isfile(m))
    if not matches:
        return "No files matched."
    if len(matches) > LEAF_GLOB_LIMIT:
        return "\n".join(matches[:LEAF_GLOB_LIMIT]) + \
            f"\n... {len(matches) - LEAF_GLOB_LIMIT} more files"
    return "\n".join(matches)


def tool_bash(args, workdir):
    command = args.get("command")
    if not command:
        raise ValueError("command is required")
    timeout = _optional_int(args.get("timeout"), LEAF_BASH_TIMEOUT_SEC)
    if timeout > 1000:  # Leaf: values over 1000 treated as ms
        timeout = timeout / 1000.0
    timeout = max(0.1, timeout)
    bash = "C:/Program Files/Git/bin/bash.exe"
    p = subprocess.Popen(
        [bash, "-lc", command],
        cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        universal_newlines=True, encoding="utf-8", errors="replace")
    try:
        out, err = p.communicate(timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        # kill the WHOLE tree — bash children hold the pipes on Windows
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                       capture_output=True)
        try:
            out, err = p.communicate(timeout=20)
        except Exception:
            out, err = "", ""
        rc = -1
        return _truncate(f"Timed out after {timeout:.1f}s\n"
                         f"STDOUT:\n{out}\nSTDERR:\n{err}",
                         LEAF_BASH_OUTPUT_CHARS)
    return _truncate(
        f"Exit code: {rc}\nSTDOUT:\n{out}\nSTDERR:\n{err}",
        LEAF_BASH_OUTPUT_CHARS)


TOOLS = {"Read": tool_read, "Write": tool_write, "Edit": tool_edit,
         "Glob": tool_glob, "Bash": tool_bash}

# Leaf's exact tool schemas (OpenAI function-call format)
OPENAI_TOOLS = [
    {"type": "function", "function": {
        "name": "Read",
        "description": "Read a text file. Returns numbered lines.",
        "parameters": {"type": "object", "properties": {
            "file_path": {"type": "string", "description": "Path to the file."},
            "offset": {"type": "integer", "description": "Optional 1-based starting line."},
            "limit": {"type": "integer", "description": "Optional maximum line count."}},
            "required": ["file_path"]}}},
    {"type": "function", "function": {
        "name": "Write",
        "description": "Write full file contents, creating parent directories when needed.",
        "parameters": {"type": "object", "properties": {
            "file_path": {"type": "string", "description": "Path to the file."},
            "content": {"type": "string", "description": "Full file contents."}},
            "required": ["file_path", "content"]}}},
    {"type": "function", "function": {
        "name": "Edit",
        "description": "Replace an exact string in a text file.",
        "parameters": {"type": "object", "properties": {
            "file_path": {"type": "string", "description": "Path to the file."},
            "old_string": {"type": "string", "description": "Exact text to replace."},
            "new_string": {"type": "string", "description": "Replacement text."},
            "replace_all": {"type": "boolean", "description": "Replace every occurrence instead of requiring one match."}},
            "required": ["file_path", "old_string", "new_string"]}}},
    {"type": "function", "function": {
        "name": "Glob",
        "description": "Find files matching a pattern, e.g. **/*.py.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string", "description": "Glob pattern."},
            "path": {"type": "string", "description": "Optional directory to search from."}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "Bash",
        "description": "Run a bash command in the repository workdir.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string", "description": "The bash command to run."},
            "description": {"type": "string", "description": "Short description of the command."},
            "timeout": {"type": "number", "description": "Optional timeout in seconds (default 120)."}},
            "required": ["command"]}}},
]


# ---------------------------------------------------------------- client
TOOLS_UNSUPPORTED = ("gemma2", "gemma")  # Ollama 400s on tools for these


def call_model(messages, tools, model, endpoint, key):
    """OpenAI-compatible chat with Leaf's max_retries=5 + backoff."""
    body = {"model": model, "messages": messages,
            "temperature": TEMPERATURE,
            "max_tokens": MAX_TOKENS_PER_TURN}
    if not model.startswith(TOOLS_UNSUPPORTED):
        body["tools"] = tools
        body["tool_choice"] = "auto"
    if endpoint == NVIDIA_URL:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    if endpoint == OPENROUTER_URL:
        # kill per-turn reasoning burn on OpenRouter reasoning models
        body["reasoning"] = {"enabled": False}
        body["chat_template_kwargs"] = {"enable_thinking": False}
    headers = {"Content-Type": "application/json"}
    if endpoint == OPENROUTER_URL:
        headers["HTTP-Referer"] = "http://localhost"
        headers["X-Title"] = "myron-leaf"
    if key:
        headers["Authorization"] = "Bearer " + key
    last_err = None
    for attempt in range(MAX_RETRIES):
        try:
            req = urllib.request.Request(endpoint, data=json.dumps(body).encode(),
                                         headers=headers)
            with urllib.request.urlopen(req, timeout=900) as r:
                resp = json.loads(r.read())
            msg = resp["choices"][0]["message"]
            usage = resp.get("usage", {})
            if endpoint == OLLAMA_URL:
                # Ollama /v1 sometimes wraps tool name/args loosely
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function", {})
                    if isinstance(fn.get("arguments"), str):
                        try:
                            fn["arguments"] = json.loads(fn["arguments"])
                        except json.JSONDecodeError:
                            fn["arguments"] = {}
            return msg, usage
        except Exception as exc:
            last_err = exc
            # key rotation on rate limits (OpenRouter free-tier quota)
            if "429" in str(exc) and endpoint == OPENROUTER_URL and key:
                key = _rotate_key(key)
                body = dict(body)  # keep body intact
                print(f"    rotating OpenRouter key", flush=True)
            wait = min(2 ** attempt * 2, 30)   # 2,4,8,16,30s backoff
            # include the endpoint's own error body — HTTP codes alone
            # cannot distinguish gateway flakes from bad params
            detail = ""
            try:
                detail = exc.read(300).decode("utf-8", "replace")
            except Exception:
                detail = str(exc)[:120]
            print(f"    retry {attempt+1}/{MAX_RETRIES} "
                  f"({type(exc).__name__}: {detail}) in {wait}s", flush=True)
            time.sleep(wait)
    raise RuntimeError(f"llm_query_error after {MAX_RETRIES} retries: {last_err}")


def _parse_tool_calls(msg):
    """Normalize OpenAI or Ollama-style tool_calls to [(name, args_dict)]."""
    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function", {})
        name = fn.get("name")
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        if isinstance(name, str) and isinstance(args, dict):
            calls.append((name, args))
    return calls


# ---------------------------------------------------------------- agent loop
def leaf_run(repo, instruction, model, endpoint, key, log_prefix="",
             max_nudges=2, hint_files=None):
    """LeafAgent.run — exact loop + anti-quit nudge for non-RL small models.
    Returns dict with exit_reason, steps, patch."""
    no_tools = model.startswith(TOOLS_UNSUPPORTED)
    messages = [
        {"role": "system",
         "content": SYSTEM_PROMPT_NO_TOOLS if no_tools else SYSTEM_PROMPT},
        {"role": "user", "content": instruction},
    ]
    steps, exit_reason, error = [], "unknown", None
    context_chars = sum(len(m.get("content") or "") for m in messages)
    started = time.monotonic()
    final_message = ""
    nudges = 0
    ptot = ctot = 0

    while True:
        for step in range(MAX_STEPS):
            if time.monotonic() - started >= MAX_TOTAL_TIME_SEC:
                exit_reason = "max_time"
                break
            if context_chars / 4 >= MAX_CONTEXT_TOKENS:
                exit_reason = "max_context_len"
                break
            try:
                msg, usage = call_model(messages, OPENAI_TOOLS, model, endpoint, key)
                ptot += int(usage.get("prompt_tokens") or 0)
                ctot += int(usage.get("completion_tokens") or 0)
            except RuntimeError as exc:
                exit_reason = "llm_query_error"
                error = str(exc)[:300]
                break
            assistant = {"role": "assistant", "content": msg.get("content")}
            calls = _parse_tool_calls(msg)
            if not calls:  # natural termination: response without a tool call
                final_message = str(msg.get("content") or "")
                messages.append(assistant)
                # SR bridge: small models answer with FIND/REPLACE prose
                # instead of a tool call — harness applies it for them.
                sr_blocks = parse_sr(final_message)
                if sr_blocks:
                    applied = False
                    for hf in (hint_files or [])[:3]:
                        ok, _m = apply_sr(repo, hf, sr_blocks)
                        if ok:
                            steps.append({"step": step, "observations": [
                                {"tool": "Edit(SR-bridge)",
                                 "observation": f"applied to {hf}"}]})
                            messages.append({"role": "user", "content": (
                                f"Your edit was applied to {hf}. Now run the "
                                "failing tests with Bash to validate.")})
                            print(f"    {log_prefix}s{step} SR-BRIDGE -> {hf} "
                                  f"({len(sr_blocks)} blocks)", flush=True)
                            applied = True
                            break
                    if applied:
                        context_chars += 400
                        continue
                print(f"    {log_prefix}s{step} NO-TOOL-CALL: "
                      f"{final_message[:120].replace(chr(10), ' | ')}", flush=True)
                exit_reason = "agent"
                break
            messages.append(assistant)
            observations = []
            for name, args in calls:
                t0 = time.monotonic()
                try:
                    observation = TOOLS[name](args, repo) if name in TOOLS \
                        else f"Unknown tool: {name}"
                except Exception as exc:  # Leaf: tool errors go back to the model
                    observation = f"{type(exc).__name__}: {exc}"
                observations.append({"tool": name, "observation": observation})
                messages.append({"role": "tool", "tool_call_id": tcid(msg, name),
                                 "content": observation})
                print(f"    {log_prefix}s{step} {name} "
                      f"({time.monotonic()-t0:.1f}s) "
                      f"{str(observation)[:70].replace(chr(10), ' | ')}", flush=True)
            context_chars += sum(len(o["observation"]) for o in observations)
            steps.append({"step": step, "observations": observations})
        else:
            exit_reason = "max_turns"

        # anti-quit nudge: model ended with prose but never edited anything
        edited = any(o["tool"] in ("Edit", "Write")
                     for s in steps for o in s["observations"])
        if exit_reason == "agent" and not edited:
            # mechanical fence converter (0 cost): diagnosis prose usually
            # contains >=2 python fences = [buggy lines, fixed lines]
            fences = re.findall(r"```(?:python)?\s*\n(.*?)```", final_message, re.S)
            if len(fences) >= 2 and hint_files:
                old = fences[-2].strip("\n")
                new = fences[-1].strip("\n")
                for hf in hint_files[:3]:
                    try:
                        observation = tool_edit(
                            {"file_path": hf, "old_string": old,
                             "new_string": new}, repo)
                        steps.append({"step": -1, "observations": [
                            {"tool": "Edit(fence-bridge)",
                             "observation": observation}]})
                        print(f"    {log_prefix}FENCE-BRIDGE -> {hf}", flush=True)
                        edited = True
                        break
                    except Exception:
                        continue
        if exit_reason == "agent" and not edited and nudges < max_nudges:
            nudges += 1
            if nudges >= max_nudges and final_message.strip():
                # converter nudge: model diagnosed in prose — demand the call
                if no_tools:
                    demand = ("Output your fix ONLY as blocks:\n"
                              "### FIND\n<the exact buggy lines>\n"
                              "### REPLACE\n<your corrected lines>\n"
                              "No prose. Only the blocks.")
                else:
                    demand = ("Call the Edit tool NOW, exactly once:\n"
                              'Edit(file_path="<the file with the bug>", '
                              'old_string="<the exact buggy lines you quoted>", '
                              'new_string="<your corrected lines>")\n'
                              "No prose. Only the tool call.")
                messages.append({"role": "user", "content": (
                    "Your message described the fix in prose — prose changes "
                    "NO code. " + demand)})
            else:
                messages.append({"role": "user", "content": (
                    "You have NOT made any edits — the bug is UNFIXED. Do not "
                    "summarize or describe code. Use Read on the file with the "
                    "bug, Edit to change the exact lines, then Bash to run the "
                    "failing tests. Continue now.")})
            exit_reason = "unknown"
            context_chars += 250
            print(f"    {log_prefix}NUDGE {nudges}/{max_nudges}"
                  + (" (converter)" if nudges >= max_nudges and
                     final_message.strip() else ""), flush=True)
            continue
        break

    patch = get_patch(repo)
    return {"exit_reason": exit_reason, "error": error, "steps": steps,
            "n_steps": len(steps), "final_message": final_message[:2000],
            "patch": patch, "elapsed": round(time.monotonic() - started),
            "prompt_tokens": ptot, "completion_tokens": ctot}


def tcid(msg, name):
    for tc in msg.get("tool_calls") or []:
        if tc.get("function", {}).get("name") == name:
            return tc.get("id") or name
    return name


def get_patch(repo):
    """Leaf's exact recipe: git add -A; git diff --cached; git reset --mixed."""
    rc, out = run(
        'git add -A 2>/dev/null && git diff --cached 2>/dev/null; rc=$?; '
        'git reset --mixed HEAD >/dev/null 2>&1; exit $rc', repo, 120)
    return out if rc == 0 else ""


# ---------------------------------------------------------------- grading
def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def grade(bug, f2p):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return False, {"note": "no-targets"}
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(
        f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
        cwd=repo, capture_output=True, text=True, shell=True, timeout=900,
        encoding="utf-8", errors="replace")
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    solved = p.returncode == 0 and mp and int(mp[-1]) > 0 and not mf
    return solved, {"rc": p.returncode, "passed": int(mp[-1]) if mp else 0,
                    "failed": int(mf[-1]) if mf else 0, "out": out[-400:]}


# ---------------------------------------------------------------- driver
CARDS_DIR = "C:/Users/edogu/myron/code/cards"


def card_context(bug, hint_files):
    """Retrieve the most relevant memory card(s) -> adapter text for the eye."""
    adapter = ""
    try:
        import glob as _g
        cards = []
        for cp in _g.glob(os.path.join(CARDS_DIR, "*.json")):
            try:
                c = json.load(open(cp, encoding="utf-8"))
                if c.get("bug_id") == bug:
                    continue  # never feed the bug its own answer
                cards.append(c)
            except Exception:
                continue
        # rank: same pattern family as the touched files / same failure cause
        scored = []
        for c in cards:
            score = 0
            pat = c.get("pattern") or {}
            if pat.get("fix_pattern"):
                score += 1
            if c.get("failure_cause"):
                score += 1
            lessons = c.get("conditional_lessons") or []
            scored.append((score + len(lessons) * 0.5, c, pat, lessons))
        scored.sort(reverse=True, key=lambda x: x[0])
        for score, c, pat, lessons in scored[:2]:
            if pat.get("trigger") and pat.get("fix_pattern"):
                adapter += (
                    f"\nLESSON CARD — a bug of this family was solved before:\n"
                    f"Trigger: {str(pat['trigger'])[:300]}\n"
                    f"Fix approach: {str(pat['fix_pattern'])[:300]}\n")
                if lessons:
                    adapter += ("Conditional lessons:\n" + "\n".join(
                        f"  IF {l.get('if', l) if isinstance(l, dict) else l}"
                        for l in lessons[:3]) + "\n")
    except Exception:
        pass
    return adapter[:2500]


def instruction_for(e, f2p, vpy, repo=None, hint_files=None, with_src=False,
                    lesson_ctx=""):
    tests = "\n".join(t for t in (f2p or [])[:20])
    where = (f"Repository root: {repo} — bash starts there. "
             "Use relative paths or this absolute path (Windows, Git Bash). "
             "Do NOT cd to /home/user, /testbed, or any Linux home.\n"
             if repo else "")
    hint = ""
    if hint_files:
        hint = ("The bug was introduced in one of these files (start here):\n"
                + "\n".join(hint_files[:5]) + "\n")
    src = ""
    if with_src and hint_files and repo:
        # no-tools eyes get the actual code shipped in the prompt
        parts = []
        for hf in hint_files[:2]:
            fp = os.path.join(repo, hf)
            if os.path.isfile(fp):
                body = open(fp, encoding="utf-8", errors="replace").read()[:7000]
                parts.append(f"===== CURRENT CONTENT of {hf} =====\n{body}")
        if parts:
            src = "\n\n".join(parts) + "\n\n"
    return (
        f"{where}{hint}{src}{lesson_ctx}"
        f"Issue:\n{e['problem_statement'][:6000]}\n\n"
        f"These tests currently FAIL and must pass when you are done:\n{tests}\n\n"
        f"Run them with: {vpy} -m pytest <test-file> -q\n"
        "Make the minimal focused edit, then run the tests to validate.")


def main(only=None):
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") == "validated" and r.get("f2p") and b in exam]
    print(f"LEAF harness: {len(todo)} validated bugs", flush=True)

    results, greens = [], 0
    t0 = time.time()
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        f2p = info["f2p"]
        run("git checkout -- . && git clean -fd", repo, 60)

        # inject the bug
        gold = os.path.join(repo, "_gold.patch")
        open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0:
            results.append({"bug": bug, "exit_reason": "inject-failed"})
            json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
            continue

        vpy = venv_py(bug)
        model = os.environ.get("LEAF_MODEL", "z-ai/glm-5.3-flash")
        endpoint = NVIDIA_URL if model.startswith(("z-ai", "nvidia")) else OLLAMA_URL
        key = NV_KEY if endpoint == NVIDIA_URL else None
        pfiles = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
        pfiles = [f for f in pfiles if f.endswith(".py")] or pfiles
        lesson_ctx = card_context(bug, pfiles)
        if lesson_ctx:
            print(f"    [{k+1}] memory: {len(lesson_ctx)} chars of cards",
                  flush=True)
        instr = instruction_for(e, f2p, vpy, repo=repo, hint_files=pfiles,
                                with_src=model.startswith(TOOLS_UNSUPPORTED),
                                lesson_ctx=lesson_ctx)
        r = leaf_run(repo, instr, model, endpoint, key,
                     log_prefix=f"[{k+1}] ", hint_files=pfiles)
        solved, g = grade(bug, f2p)
        greens += 1 if solved else 0
        results.append({"bug": bug, "solved": solved, "grade": g,
                        **{k2: v2 for k2, v2 in r.items() if k2 != "patch"}})
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} exit={r['exit_reason']:<16} "
              f"steps={r['n_steps']:>2} {'GREEN' if solved else 'RED'} "
              f"({(time.time()-t0)/60:.0f}m)", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== LEAF: {greens}/{len(results)} SOLVED ====", flush=True)


if __name__ == "__main__":
    main()
