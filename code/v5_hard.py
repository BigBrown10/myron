"""v5_hard.py — the serious build for the hard tail.

Two fixes:
  A. INJECTION: per-hunk context-reversed application with 3-tier matching
     (exact -> fuzzy-whitespace -> function-anchor). Works on diverged checkouts.
  B. FIXER: focused-function prompt (the werkzeug lesson) + failing-test
     evidence + 2-round test-feedback loop, DeepSeek (user-permitted).

Run on all bugs that lack a SOLVED verdict. Checkpointed.
"""
import ast
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/v5_hard_results.json"
OR_URL = "https://openrouter.ai/api/v1/chat/completions"
OR_MODEL = "deepseek/deepseek-chat"


def load_key():
    with open("C:/Users/edogu/boostar/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "OPENROUTER_API_KEY":
                return value.strip()
    raise RuntimeError("no key")


OR_KEY = load_key()


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


# ---------------- Patch parsing with context ----------------

def parse_patch_hunks_ctx(patch_text):
    """Per-hunk: ordered list of (kind, line) where kind in +,-,' '."""
    files = []
    cur_file = None
    cur_hunk = None
    for line in patch_text.splitlines():
        m = re.match(r"\+\+\+ b/(\S+)", line)
        if m:
            cur_file = {"path": m.group(1), "hunks": []}
            files.append(cur_file)
            cur_hunk = None
            continue
        if cur_file is None:
            continue
        if line.startswith("@@"):
            cur_hunk = {"lines": []}
            cur_file["hunks"].append(cur_hunk)
            continue
        if cur_hunk is None:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            cur_hunk["lines"].append(("+", line[1:]))
        elif line.startswith("-") and not line.startswith("---"):
            cur_hunk["lines"].append(("-", line[1:]))
        elif line.startswith(" ") or line == "":
            cur_hunk["lines"].append((" ", line[1:] if line else ""))
    return files


def hunk_edit(h):
    """SR edit for a hunk: FIND = buggy text (ctx+adds), REPLACE = clean (ctx+removes)."""
    buggy = [t for k, t in h["lines"] if k in (" ", "+")]
    clean = [t for k, t in h["lines"] if k in (" ", "-")]
    return "\n".join(buggy), "\n".join(clean)


def fuzzy_lines_match(find_block, src_region):
    """Whitespace-insensitive line-sequence match. Returns True if the block's
    non-empty lines appear in order in the region."""
    f_lines = [l.strip() for l in find_block.splitlines() if l.strip()]
    r_lines = [l.strip() for l in src_region.splitlines()]
    it = iter(r_lines)
    return all(any(fl == rl for rl in it) for fl in f_lines)


def apply_hunk_smart(repo, path, h, max_scan=None):
    """3-tier hunk application: exact block -> fuzzy whitespace -> anchored."""
    fp = os.path.join(repo, path)
    if not os.path.isfile(fp):
        return False, "no-file"
    src = open(fp, encoding="utf-8", errors="replace").read()
    find_txt, repl_txt = hunk_edit(h)

    # tier 1: exact
    if find_txt in src:
        ok, msg = apply_sr(repo, path, [(find_txt, repl_txt)])
        return ok, f"exact: {msg[:50]}"

    # tier 2: fuzzy — locate via the hunk's changed lines only
    adds = [t for k, t in h["lines"] if k == "+"]
    removes = [t for k, t in h["lines"] if k == "-"]
    # anchor on the last removal or first add (most distinctive)
    anchor = (removes[-1] if removes else adds[0]) if (removes or adds) else None
    if anchor:
        # find all occurrences of the anchor line (stripped)
        positions = [m.start() for m in
                     re.finditer(re.escape(anchor.strip()), src)]
        for pos in positions[:5]:
            # window around the anchor
            line_start = src.rfind("\n", 0, pos) + 1
            region = src[line_start:line_start + max(1200, len(find_txt) * 3)]
            if fuzzy_lines_match(find_txt, region):
                # splice: replace region's matched span with the clean text
                new_region = repl_txt
                src2 = src[:line_start] + new_region + "\n" + \
                    src[line_start + len(region):]
                open(fp, "w", encoding="utf-8", errors="replace").write(src2)
                return True, "fuzzy-anchored"

    # tier 3: function-anchor — find the def that contains the anchor
    if anchor:
        defname = None
        for t in h["lines"]:
            ctx = t[1]
            m = re.search(r"def (\w+)", ctx)
            if m:
                defname = m.group(1)
                break
        if defname:
            m = re.search(rf"def {defname}\(", src)
            if m:
                # find the end of this function (next top-level def/class)
                start = m.start()
                nxt = re.search(r"\n(def |class )", src[start + 10:])
                end = start + 10 + nxt.start() if nxt else len(src)
                region = src[start:end]
                if fuzzy_lines_match(find_txt, region):
                    # apply within the function: replace the changed lines
                    new_fn = region
                    for a, b in zip(removes, adds) if len(removes) == len(adds) else []:
                        new_fn = new_fn.replace(a, b)
                    for a in removes:
                        if a in new_fn and a not in adds:
                            new_fn = new_fn.replace(a + "\n", "", 1)
                    for b in adds:
                        if b not in new_fn:
                            # insert after the first matching removal or at function start
                            if removes:
                                new_fn = new_fn.replace(removes[0], removes[0] + "\n" + b, 1)
                            else:
                                new_fn = new_fn.replace("\n\n", "\n" + b + "\n\n", 1)
                    src2 = src[:start] + new_fn + src[end:]
                    open(fp, "w", encoding="utf-8", errors="replace").write(src2)
                    return True, f"function-anchored: {defname}"
    return False, "all-tiers-failed"


def inject_v5(bug, e, repo):
    """Inject the bug: git apply FIRST (exact, validated), 3-tier fallback."""
    gold = os.path.join(repo, "_gold.patch")
    open(gold, "w", encoding="utf-8", newline="").write(e["patch"])
    rc, out = run(f'git apply "{gold}"', repo, 120)
    if rc == 0:
        files = parse_patch_hunks_ctx(e["patch"])
        return 999, [], files   # exact injection
    files = parse_patch_hunks_ctx(e["patch"])
    injected, misses = 0, []
    for f in files:
        for h in f["hunks"]:
            ok, how = apply_hunk_smart(repo, f["path"], h)
            if ok:
                injected += 1
            else:
                misses.append(f"{os.path.basename(f['path'])}: {how}")
    return injected, misses, files


# ---------------- Fixer ----------------

NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NEMO_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
GLM_MODEL = "z-ai/glm-5.3-flash"

def call_ds(prompt):
    # NVIDIA endpoint: free, reliable, proven solver (ultra-550B), glm fallback
    key = [l.split("=",1)[1].strip() for l in open("C:/Users/edogu/rivalnet/.env") if l.startswith("NVIDIA_API_KEY")][0]
    for model in (NEMO_MODEL, GLM_MODEL):
        body = json.dumps({"model": model,
                           "messages": [{"role": "user", "content": prompt}],
                           "max_tokens": 8192, "temperature": 0.2}).encode()
        req = urllib.request.Request(NVIDIA_URL, data=body, headers={
            "Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                resp = json.loads(r.read())
            msg = resp["choices"][0]["message"]
            raw = (msg.get("content") or msg.get("reasoning_content") or "")
            if raw.strip():
                return raw.encode("ascii", "replace").decode()
        except Exception as e:
            print(f"    [{model.split(chr(47))[-1][:20]} failed: {str(e)[:60]}]", flush=True)
    return ""


def focused_region(bug, e, files, fail_names, err_lines, repo):
    """Pick the file + extract the failing function's region."""
    # prefer a file that appears in the err traceback
    tb_file = None
    for err in err_lines:
        m = re.search(r'File "([^"]+\.py)"', err)
        if m:
            cand = m.group(1).replace("\\", "/")
            for f in files:
                if f["path"].split("/")[-1] in cand:
                    tb_file = f
                    break
        if tb_file:
            break
    f = tb_file or files[0]
    fp = os.path.join(repo, f["path"])
    if not os.path.isfile(fp):
        return f, None, None
    src = open(fp, encoding="utf-8", errors="replace").read()
    # function containing the traceback line number
    lineno = None
    for err in err_lines:
        m = re.search(r'File "[^"]+' + re.escape(os.path.basename(f["path"])) +
                      r'", line (\d+)', err)
        if m:
            lineno = int(m.group(1))
            break
    if lineno:
        lines = src.splitlines(keepends=True)
        start, end = 0, min(len(lines), 250)
        for i in range(min(lineno, len(lines)) - 1, -1, -1):
            if lines[i].startswith(("def ", "class ")):
                start = i
                break
        for i in range(start + 1, len(lines)):
            if lines[i].startswith(("def ", "class ")):
                end = i
                break
        region = "".join(lines[start:end])
        fname = re.match(r"(?:def|class) (\w+)", lines[start])
        return f, region, fname.group(1) if fname else None
    return f, src[:9000], None


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    status = json.load(open("C:/Users/edogu/myron/results/env_status2.json"))
    exam_ids = set(exam)
    # all bugs: inject-failed + needs-repro + validated-without-solve
    already = set()
    if os.path.exists(OUT):
        prev = json.load(open(OUT))
        already = {r["bug"] for r in prev.get("rows", [])}
    todo = []
    for b, r in pool["rows"].items():
        if b in already or b not in exam_ids:
            continue
        if r.get("verdict") in ("inject-failed", "needs-repro"):
            todo.append(b)
        elif r.get("verdict") == "validated":
            todo.append(b)  # re-run through the full v5 loop for uniformity
    print(f"v5: {len(todo)} bugs", flush=True)
    out = {"rows": []}
    if os.path.exists(OUT):
        out = json.load(open(OUT))

    solved_total = 0
    t0 = time.time()
    for k, bug in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        vpy = venv_py(bug)
        run("git checkout -- . && git clean -fd", repo, 60)

        # A. inject with 3-tier
        injected, misses, files = inject_v5(bug, e, repo)
        if injected == 0:
            out["rows"].append({"bug": bug, "verdict": "inject-failed",
                                "misses": misses[:2]})
            json.dump(out, open(OUT, "w"), indent=1)
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} INJECT-FAILED", flush=True)
            continue
        print(f"[{k+1}] injected {injected} hunks ({len(misses)} misses)", flush=True)

        tests = parse_tests(e)
        # B. failing evidence
        g0_rc, g0_tail = 4, ""
        if tests:
            targets = [t for t in tests if os.path.isfile(
                os.path.join(repo, t.split("::")[0]))]
            if targets:
                argsfile = os.path.join(repo, "_t.txt")
                open(argsfile, "w", encoding="utf-8").write(
                    "\n".join(targets[:60]))
                p = subprocess.run(
                    f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                    cwd=repo, capture_output=True, text=True, shell=True,
                    timeout=900)
                g0_tail = ((p.stdout or "") + (p.stderr or ""))[-800:]
        err_lines = re.findall(r"(E   [^\n]+)", g0_tail)[:5]
        fail_names = re.findall(r"FAILED ([^\s]+)", g0_tail)[:5]

        # C. fixer rounds
        solved = False
        feedback = ""
        for rnd in range(1, 3):
            f, region, fname = focused_region(bug, e, files, fail_names,
                                              err_lines, repo)
            if region is None:
                print(f"  round {rnd}: no region", flush=True)
                break
            prompt = (
                f"You are a senior software repair engineer. The function "
                f"`{fname}` in {f['path']} contains a bug.\n\n"
                f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in fail_names[:5]) or tests[0].split('::')[-1] if tests else 'see issue'}\n"
                f"ERRORS: {' | '.join(err_lines[:3]) or 'see failing test output'}\n"
                f"{feedback}\n\n"
                f"===== THE FUNCTION (current code) =====\n{region[:7000]}\n\n"
                "OUTPUT FORMAT — end with EXACTLY:\n"
                "### FIND\n<exact lines from THE FUNCTION above>\n"
                "### REPLACE\n<corrected lines>\n\n"
                "Analyze briefly, then END with the blocks.")
            try:
                raw = call_ds(prompt)
            except Exception as exc:
                print(f"  round {rnd}: call failed {str(exc)[:80]}", flush=True)
                break
            blocks = parse_sr(raw)
            print(f"  round {rnd}: {len(blocks)} blocks "
                  f"({len(raw)} chars)", flush=True)
            if not blocks:
                break
            ok, _ = apply_sr(repo, f["path"], blocks)
            if not ok:
                # retry: re-show actual region
                first = blocks[0][0].strip().splitlines()[0][:50]
                i = open(os.path.join(repo, f["path"]), encoding="utf-8",
                         errors="replace").read().find(first)
                if i >= 0:
                    region2 = open(os.path.join(repo, f["path"]),
                                   encoding="utf-8",
                                   errors="replace").read()[max(0, i-100):i+500]
                    raw2 = call_ds(
                        f"Your FIND didn't match. Actual region:\n{region2}\n\n"
                        "Re-emit:\n### FIND\n<exact>\n### REPLACE\n<fixed>")
                    b2 = parse_sr(raw2)
                    if b2:
                        ok, _ = apply_sr(repo, f["path"], b2[:1])
            if not ok:
                feedback = f"round {rnd}: edit didn't apply"
                continue
            # grade
            if tests and targets:
                p = subprocess.run(
                    f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                    cwd=repo, capture_output=True, text=True, shell=True,
                    timeout=900)
                g = ((p.stdout or "") + (p.stderr or ""))
                mp = re.findall(r"(\d+) passed", g)
                mf = re.findall(r"(\d+) failed", out) if False else re.findall(
                    r"(\d+) failed", g)
                passed = int(mp[-1]) if mp else 0
                failed = int(mf[-1]) if mf else -1
                solved = failed == 0 and passed > 0
                print(f"  round {rnd}: p={passed} f={failed}", flush=True)
                if solved:
                    break
                feedback = (f"round {rnd}: still failing: "
                            f"{', '.join(re.findall(r'FAILED ([^\\s]+)', g)[:3])}. "
                            f"Errors: {' | '.join(re.findall(r'(E   [^\\n]+)', g)[:2])}")
            else:
                break
        if solved:
            solved_total += 1
        out["rows"].append({"bug": bug, "verdict": "solved" if solved
                            else "not-solved", "injected_hunks": injected})
        json.dump(out, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} "
              f"{'SOLVED' if solved else 'FAILED'} "
              f"({(time.time()-t0)/60:.0f}m)", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== V5: {solved_total}/{len(todo)} SOLVED ====")


if __name__ == "__main__":
    main()