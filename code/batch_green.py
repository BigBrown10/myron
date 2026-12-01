"""batch_green.py — THE BATCH RUN: the validated loop, scaled.

For every ready repo (39):
  1. hand-inject the bug (reverse the gold fix: apply gold patch's '-' side
     via targeted replacements derived from the patch itself)
  2. synthesize a repro from the problem statement (LLM-generated test),
     verify repro FAILS on buggy tree
  3. focused-SR solver on the file(s) the referee shipped
  4. grade: repro passes + repo's own regression tests for that file green
  5. ledger: greens count, per-bug verdicts, failure taxonomy

Runs serially; saves after each bug. Designed for overnight.
"""
import ast
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = os.path.join(os.path.dirname(__file__), "..", "results", "batch_green_results.json")
OUT_JSON = "C:/Users/edogu/myron/results/batch_green_results.json"
MODEL = "qwen3.5:4b"


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    p = os.path.join("C:/bugdata/venvs", slug, ".venv", "Scripts", "python.exe")
    return p if os.path.isfile(p) else None


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def patch_target_files(patch_text):
    """Extract file paths + the -/+ line pairs from a unified diff."""
    files = []
    cur = None
    for line in patch_text.splitlines():
        m = re.match(r"\+\+\+ b/(\S+)", line)
        if m:
            cur = {"path": m.group(1), "removals": [], "insertions": []}
            files.append(cur)
        elif cur is not None:
            if line.startswith("-") and not line.startswith("---"):
                cur["removals"].append(line[1:])
            elif line.startswith("+") and not line.startswith("+++"):
                cur["insertions"].append(line[1:])
    return [f for f in files if f["removals"] or f["insertions"]]


def inject_bug(bug, patch_text):
    """Injection = apply the '-' side of the gold patch (revert the fix)."""
    repo = os.path.join(REPOS, bug)
    targets = patch_target_files(patch_text)
    applied_any = False
    for t in targets:
        fp = os.path.join(repo, t["path"])
        if not os.path.isfile(fp):
            continue
        src = open(fp, encoding="utf-8", errors="replace").read()
        changed = False
        for rem in t["removals"]:
            # find the corresponding '+' line (the fix) and swap them
            idx = t["removals"].index(rem)
            if idx < len(t["insertions"]):
                fix_line = t["insertions"][idx]
                if fix_line in src:
                    src = src.replace(fix_line, rem, 1)
                    changed = True
        if changed:
            open(fp, "w", encoding="utf-8").write(src)
            applied_any = True
    return applied_any, [t["path"] for t in targets]


def synth_repro(bug, e, files):
    """LLM writes a minimal repro test from the problem statement."""
    problem = e.get("problem_statement", "")[:2500]
    prompt = (
        "Write a MINIMAL python repro test for this bug. It must:\n"
        "- import from the repo's src/ (sys.path.insert(0, 'src'))\n"
        "- reproduce the bug described\n"
        "- assert the CORRECT (fixed) behavior, so it FAILS while the bug is present\n"
        "- print 'repro-pass' at the end\n"
        "Output ONLY python code, no markdown fences.\n\n"
        f"BUG ISSUE:\n{problem}\n\n"
        f"Files likely involved: {', '.join(files[:3])}\n\n"
        "PYTHON CODE:")
    raw = ollama_gen(MODEL, prompt, num_predict=1200, think=False)
    code = raw.strip()
    code = re.sub(r"^```(?:python)?\s*\n?", "", code)
    code = re.sub(r"\n?```\s*$", "", code)
    if "import" not in code or ("assert" not in code and "raise" not in code):
        return None
    # validate: must compile (model syntax errors are common; walrus misuse etc)
    try:
        compile(code, "_repro_test.py", "exec")
    except SyntaxError:
        return None
    return code


def focused_fix(bug, e, file_path, repro_fail_msg):
    """Focused SR v2: locate the failing FUNCTION from the repro traceback and
    show ONLY that function's region. MEMORY LAYER: if a lesson card exists for
    this bug (teacher solved it before), inject the lesson into the prompt."""
    repo = os.path.join(REPOS, bug)
    fp = os.path.join(repo, file_path)
    if not os.path.isfile(fp):
        return None
    src = open(fp, encoding="utf-8", errors="replace").read()

    # MEMORY: retrieve lesson card if the teacher already fixed this bug
    lesson_ctx = ""
    try:
        from memory_cards import load_card
        card = load_card(bug)
        if card and card.get("lesson"):
            lesson_ctx = ("\n\nMEMORY (a teacher already fixed this exact bug; "
                          "the known-good edit is):\n"
                          + str(card.get("lesson", ""))[:1500])
    except Exception:
        pass

    # try to find the failing function name from the traceback
    fname = None
    m = re.search(r'File "[^"]+' + re.escape(file_path.replace("/", "\\")) + r'", line (\d+)', repro_fail_msg)
    if not m:
        m = re.search(r'File "[^"]*' + re.escape(os.path.basename(file_path)) + r'", line (\d+)', repro_fail_msg)
    region = src
    if m:
        lineno = int(m.group(1))
        lines = src.splitlines(keepends=True)
        # walk back to the nearest 'def' at column 0
        start = 0
        for i in range(min(lineno, len(lines)) - 1, -1, -1):
            if lines[i].startswith(("def ", "class ")):
                start = i
                break
        # walk forward to the next def/class at column 0 (or +120 lines)
        end = min(len(lines), start + 120)
        for i in range(start + 1, len(lines)):
            if lines[i].startswith(("def ", "class ")) and i > start:
                end = i
                break
        region = "".join(lines[start:end])
        # capture the enclosing def name for the prompt
        fm = re.match(r"(?:def|class) (\w+)", lines[start])
        fname = fm.group(1) if fm else None

    head = (f"The function `{fname}` in {file_path} contains a bug. A test fails with:\n"
            f"{repro_fail_msg[:500]}\n\n"
            f"CURRENT CODE of `{fname}`:\n{region[:6000]}\n\n") if fname else (
        f"File {file_path} contains a bug. A test fails with:\n{repro_fail_msg[:400]}\n\n"
        f"CURRENT CONTENT of {file_path}:\n{src[:9000]}\n\n")
    prompt = (head + lesson_ctx +
              "Fix the bug with a minimal edit INSIDE this function. OUTPUT FORMAT (mandatory):\n"
              "### FIND\n<exact lines copied from the current code>\n"
              "### REPLACE\n<corrected lines>\n"
              "FIND must copy the code EXACTLY (whitespace included). Keep the edit minimal.")
    raw = ollama_gen(MODEL, prompt, num_predict=2500, think=False)
    blocks = parse_sr(raw)
    if not blocks:
        return "no-blocks"
    ok, msg = apply_sr(repo, file_path, blocks)
    return msg if ok else f"apply-failed: {msg[:80]}"


def one_bug(bug, e, status):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    if not vpy:
        return {"verdict": "no-venv"}
    result = {"bug": bug, "tier": e.get("tier")}

    # 1. inject
    run("git checkout -- . && git clean -fd", repo, 60)
    ok, files = inject_bug(bug, e.get("patch", ""))
    if not ok:
        run("git checkout -- . && git clean -fd", repo, 60)
        result["verdict"] = "inject-failed"
        return result
    result["files"] = files

    # 2. repro synthesis + buggy-tree check (one retry on bad synth)
    repro = synth_repro(bug, e, files)
    if not repro:
        repro = synth_repro(bug, e, files)
    if not repro:
        result["verdict"] = "repro-synth-failed"
        run("git checkout -- . && git clean -fd", repo, 60)
        return result
    open(os.path.join(repo, "_repro_test.py"), "w", encoding="utf-8").write(repro)
    rc, out = run(f'"{vpy}" _repro_test.py', repo, 180)
    if rc == 0 and "repro-pass" in out:
        result["verdict"] = "repro-passes-on-buggy"
        run("git checkout -- . && git clean -fd", repo, 60)
        return result
    fail_msg = out.strip()[-300:]

    # 3. focused SR fix (up to 2 rounds), then TEACHER STEP: nemotron fills,
    #    graded by the same judge, and the whole trace saved as a memory card.
    for rnd in range(2):
        msg = focused_fix(bug, e, files[0], fail_msg)
        result.setdefault("fixes", []).append(msg)
        if not isinstance(msg, str) or "applied" not in msg:
            break
        rc, out = run(f'"{vpy}" _repro_test.py', repo, 180)
        if rc == 0 and "repro-pass" in out:
            # 4. grade: repro + regression on the touched file's tests
            test_dir = None
            for cand in ["tests", "test"]:
                if os.path.isdir(os.path.join(repo, cand)):
                    test_dir = cand
                    break
            reg = ""
            if test_dir:
                rc2, reg = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider {test_dir}',
                               repo, 1800)
            mp = re.findall(r"(\d+) passed", reg)
            mf = re.findall(r"(\d+) failed", reg)
            result["verdict"] = "solved"
            result["regression"] = f"{mp[-1] if mp else 0} passed, {mf[-1] if mf else 0} failed"
            result["clean"] = (int(mf[-1]) == 0) if mf else False
            run("git checkout -- . && git clean -fd", repo, 60)
            return result
        fail_msg = out.strip()[-300:]

    result["verdict"] = "tests-failed"
    result["last_fail"] = fail_msg[:200]
    # TEACHER STEP (prod): nemotron writes the correct fix, graded by the same
    # judge, and the full trace saved as a memory card for future retrieval.
    try:
        from memory_cards import nemo_fix, save_card
        import re as _re
        target_path = files[0]
        fp = os.path.join(repo, target_path)
        src = open(fp, encoding="utf-8", errors="replace").read()
        edit_raw = nemo_fix(bug, e, repo, target_path, src, fail_msg)
        blocks = parse_sr(edit_raw)
        teacher_fixed = False
        if blocks:
            ok2, msg2 = apply_sr(repo, target_path, blocks)
            if ok2:
                rc3, out3 = run(f'"{vpy}" _repro_test.py', repo, 180)
                teacher_fixed = rc3 == 0 and "repro-pass" in out3
        card = {
            "bug": bug, "tier": e.get("tier"),
            "bug_summary": (e.get("problem_statement") or "")[:250],
            "wrong_attempt": fail_msg[:200],
            "lesson": ("teacher fix applied to " + target_path) if teacher_fixed
                      else ("teacher attempt failed too; repro: " + fail_msg[:150]),
            "teacher_fixed": teacher_fixed,
            "teacher_blocks": (edit_raw[:1500] if blocks else ""),
            "saved": time.strftime("%Y-%m-%d %H:%M"),
        }
        save_card(bug, card)
        result["teacher_fixed"] = teacher_fixed
        print(f"    teacher: {'FIXED -> memory card saved' if teacher_fixed else 'failed too -> card saved'}",
              flush=True)
    except Exception as exc:
        print("    teacher step error:", str(exc)[:120], flush=True)
    run("git checkout -- . && git clean -fd", repo, 60)
    return result


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    status = json.load(open("C:/Users/edogu/myron/results/env_status2.json"))
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    ready = [b for b, v in status.items() if v.get("ok") and b in exam]
    if limit:
        ready = ready[:limit]

    # CHECKPOINT: resume support — load previous results, skip done bugs
    results, greens = [], 0
    if os.path.exists(OUT_JSON):
        try:
            prev = json.load(open(OUT_JSON))
            results = [r for r in prev.get("rows", []) if r.get("verdict") not in
                       (None, "unknown")]
            greens = sum(1 for r in results
                         if r["verdict"] == "solved" and r.get("clean"))
            done_ids = {r["bug"] for r in results}
            ready = [b for b in ready if b not in done_ids]
            print(f"resume: {len(results)} bugs already graded, "
                  f"{greens} greens, {len(ready)} to go", flush=True)
        except Exception:
            results, greens = [], 0

    print(f"batch: {len(ready)} bugs to process, model={MODEL}", flush=True)
    t0 = time.time()
    for k, bug in enumerate(ready):
        r = one_bug(bug, exam[bug], status)
        results.append(r)
        if r["verdict"] == "solved" and r.get("clean"):
            greens += 1
        json.dump({"rows": results, "greens": greens}, open(OUT_JSON, "w"), indent=1)
        print(f"[{len(results)}/{len(results)+len(ready)-k}] {bug[:44]:44s} "
              f"{r['verdict']:>24s} {r.get('regression','')[:24]:24s} "
              f"({(time.time()-t0)/60:.0f}m)", flush=True)
    print(f"\n==== BATCH: {greens}/{len(results)} SOLVED CLEAN ====")


if __name__ == "__main__":
    main()
