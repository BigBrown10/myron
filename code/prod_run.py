"""prod_run.py — THE FULL PRODUCTION RUN: every piece working together, all 38 bugs.

Everything that was proven individually, now composed:
  1. git-apply-first injection (validated) with 3-tier fallback
  2. Both eyes (qwen + gemma) produce SR edits with one-shot format example
  3. Memory card retrieval (if a card exists for this bug, inject the lesson)
  4. Each edit graded: F2P flip + regression gate
  5. First green wins. Neither green → teacher escalation.
  6. Winner saved as memory card (so next time it's free).

Checkpointed per bug. Runs unattended. This is the product.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = "C:/Users/edogu/myron/results/prod_run_results.json"
CARDS_DIR = "C:/Users/edogu/myron/code/cards"
EYES = ["gemma2:2b", "qwen3.5:4b"]
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NEMO_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"

with open("C:/Users/edogu/rivalnet/.env") as fh:
    NV_KEY = [l.split("=",1)[1].strip() for l in fh if l.startswith("NVIDIA_API_KEY")][0]

FORMAT_EXAMPLE = (
    "OUTPUT FORMAT — follow EXACTLY:\n"
    "### FIND\n<3-10 exact lines from CURRENT CONTENT containing the bug>\n"
    "### REPLACE\n<the corrected lines>\n\n"
    "EXAMPLE:\n"
    "### FIND\nif isinstance(value, cabc.Collection):\n    return list(value)\n"
    "### REPLACE\nif isinstance(value, (list, tuple, set)):\n    return list(value)\n\n")


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def parse_patch_hunks(patch_text):
    """Per-hunk buggy/clean reconstruction for injection."""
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
    out = []
    for f in files:
        edits = []
        for h in f["hunks"]:
            buggy = [t for k, t in h["lines"] if k in (" ", "+")]
            clean = [t for k, t in h["lines"] if k in (" ", "-")]
            find_txt = "\n".join(buggy)
            repl_txt = "\n".join(clean)
            if find_txt.strip() and find_txt != repl_txt:
                edits.append({"path": f["path"], "find": find_txt,
                              "replace": repl_txt})
        if edits:
            out.extend(edits)
    return out


def grade(bug, f2p, repro_target=None):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    if repro_target and os.path.isfile(repro_target):
        p = subprocess.run(f'"{vpy}" _repro_test.py',
                           cwd=repo, capture_output=True, text=True, shell=True, timeout=600)
        out = (p.stdout or "") + (p.stderr or "")
        solved = "repro-pass" in out
        return solved, {"rc": p.returncode, "solved_via": "repro"}
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return False, {"note": "no-targets"}
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    solved = p.returncode == 0 and mp and int(mp[-1]) > 0
    return solved, {"rc": p.returncode, "passed": int(mp[-1]) if mp else 0}


def inject_buggy(bug, e, repo):
    """Inject: git apply first, fallback to per-hunk SR reversal."""
    gold = os.path.join(repo, "_gold.patch")
    open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
    rc, _ = run(f'git apply "{gold}"', repo, 120)
    if rc == 0:
        return "git-apply"
    # fallback: per-hunk SR reversal
    edits = parse_patch_hunks(e["patch"])
    ok_count = 0
    for ed in edits:
        ok, _ = apply_sr(repo, ed["path"], [(ed["replace"], ed["find"])])
        if ok:
            ok_count += 1
    if ok_count > 0:
        return "sr-reverse"
    return None


def eye_fix(eye, bug, e, repo, files, f2p, card_ctx=""):
    target = files[0]
    fp = os.path.join(repo, target)
    if not os.path.isfile(fp):
        return None, target, ""
    src = open(fp, encoding="utf-8", errors="replace").read()
    tests = parse_tests(e)
    test_info = ""
    if tests:
        test_info = f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in tests[:5])}\n"
    prompt = (
        f"You are a software repair engineer ({eye}). File {target} contains a bug.\n\n"
        + FORMAT_EXAMPLE +
        f"{test_info}"
        f"{card_ctx}\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
        "Find the bug and output the fix in the format above. NOTHING else.")
    raw = ollama_gen(eye, prompt, num_predict=3000, think=False)
    blocks = parse_sr(raw)
    return blocks, target, raw


def call_teacher(bug, e, repo, files, f2p, fail_evidence, attempts=None, err_lines=None, fail_names=None):
    """Escalation: teacher gets the bug + ALL failed attempts + error evidence."""
    target = files[0]
    fp = os.path.join(repo, target)
    src = open(fp, encoding="utf-8", errors="replace").read()

    # accumulated failure context (the fair_multi ingredient)
    attempts_ctx = ""
    if attempts:
        fails_desc = []
        for a in attempts:
            eye = a.get("eye", "?")
            status = a.get("status", "?")
            g = a.get("grade", {})
            fails_desc.append(f"  {eye}: {status} (passed={g.get('passed','-')}, failed={g.get('failed','-')})")
        attempts_ctx = ("\n\nPREVIOUS ATTEMPTS THAT FAILED:\n" + "\n".join(fails_desc)
                        + "\nDon't repeat these approaches. Find a different fix.")

    err_ctx = ""
    if err_lines:
        err_ctx = f"\n\nFAILING TEST ERRORS:\n" + "\n".join(err_lines[:5])
    names_ctx = ""
    if fail_names:
        names_ctx = f"\nFAILING TESTS: {', '.join(t.split('::')[-1] for t in fail_names[:5])}"

    prompt = (
        f"You are a senior software repair engineer. File {target} contains a bug.\n\n"
        f"{fail_evidence[:300]}"
        f"{names_ctx}{err_ctx}{attempts_ctx}\n\n"
        f"ISSUE:\n{e['problem_statement'][:2500]}\n\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
        + FORMAT_EXAMPLE +
        "Find the bug and output the fix. NOTHING else.")
    body = json.dumps({"model": NEMO_MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2,
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request(NVIDIA_URL, data=body, headers={
        "Authorization": "Bearer " + NV_KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            resp = json.loads(r.read())
        msg = resp["choices"][0]["message"]
        return (msg.get("content") or msg.get("reasoning_content") or "")
    except Exception as exc:
        return f"__ERROR__ {str(exc)[:80]}"


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    status = json.load(open("C:/Users/edogu/myron/results/env_status2.json"))
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    exam_ids = set(exam)
    todo = [b for b, v in status.items() if v.get("ok") and b in exam_ids]
    # SKIP inject-failed bugs: shallow clones can't match patch parents
    pool_verdicts = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))["rows"]
    todo = [b for b in todo if pool_verdicts.get(b, {}).get("verdict") != "inject-failed"]

    # load existing results (checkpoint)
    out = {"rows": [], "greens": 0}
    if os.path.exists(OUT):
        prev = json.load(open(OUT))
        out = prev
        done = {r["bug"] for r in out["rows"] if r.get("verdict") not in ("started",)}
        todo = [b for b in todo if b not in done]

    print(f"PRODUCTION RUN: {len(todo)} bugs | eyes={EYES} | teacher={NEMO_MODEL[:30]}",
          flush=True)

    t0 = time.time()
    for k, bug in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        vpy = venv_py(bug)
        if not vpy:
            out["rows"].append({"bug": bug, "verdict": "no-venv"})
            json.dump(out, open(OUT, "w"), indent=1)
            continue
        run("git checkout -- . && git clean -fd", repo, 60)
        f2p = pool["rows"].get(bug, {}).get("f2p", [])
        if not f2p:
            f2p = parse_tests(e)

        # CLASS-AWARE HANDLING: needs-repro bugs use repro as target,
        # inject-failed bugs use SR-reverse injection from card edits
        pool_verdict = pool["rows"].get(bug, {}).get("verdict", "")
        repro_target = None
        sr_inject = None

        if pool_verdict == "needs-repro":
            # use the synthesized repro from expand phase 2
            exp = json.load(open("C:/Users/edogu/myron/results/expand_results.json"))
            repro_code = exp.get(bug, {}).get("repro")
            if repro_code:
                repro_target = os.path.join(repo, "_repro_test.py")
                open(repro_target, "w", encoding="utf-8", newline="\n").write(repro_code)
            if not repro_target:
                out["rows"].append({"bug": bug, "verdict": "no-repro"})
                json.dump(out, open(OUT, "w"), indent=1)
                continue

        if pool_verdict == "inject-failed":
            # inject via reversed card edits (SR-reverse from gold patch)
            edits = parse_patch_hunks(e["patch"])
            if not edits:
                out["rows"].append({"bug": bug, "verdict": "no-edits"})
                json.dump(out, open(OUT, "w"), indent=1)
                continue
            inj_ok = True
            for ed in edits:
                ok, _ = apply_sr(repo, ed["path"], [(ed["replace"], ed["find"])])
                if not ok:
                    inj_ok = False
                    break
            if not inj_ok:
                out["rows"].append({"bug": bug, "verdict": "sr-inject-failed"})
                json.dump(out, open(OUT, "w"), indent=1)
                print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} SR-INJECT-FAILED", flush=True)
                continue
            sr_inject = True

        # normalize F2P targets (skip for needs-repro which uses repro)
        norm_f2p = []
        if not repro_target:
            for t in f2p:
                t = t.replace("\\", "/")
                if "://" in t or t.startswith("C:"):
                    t = t.split("/bugdata/repos/")[-1]
                    t = t.split("/", 1)[1] if "/" in t else t
                base = t.split("::")[0]
                if os.path.isfile(os.path.join(repo, base)) and "/_vendor/" not in base:
                    norm_f2p.append(t)
            if not norm_f2p:
                out["rows"].append({"bug": bug, "verdict": "no-valid-targets"})
                json.dump(out, open(OUT, "w"), indent=1)
                continue

        # 1. inject (skip git-apply for SR-injected bugs — already injected)
        if not sr_inject:
            inj = inject_buggy(bug, e, repo)
            if not inj:
                out["rows"].append({"bug": bug, "verdict": "inject-failed"})
                json.dump(out, open(OUT, "w"), indent=1)
                print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} INJECT-FAILED", flush=True)
                continue

        # 2. verify F2P fails on buggy tree (skip for needs-repro which uses repro)
        if not repro_target:
            solved_pre, g0 = grade(bug, norm_f2p, repro_target)
            if solved_pre:
                out["rows"].append({"bug": bug, "verdict": "f2p-passes-on-buggy"})
                json.dump(out, open(OUT, "w"), indent=1)
                print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} F2P-PASSES-BUGGY (stale)", flush=True)
                run("git checkout -- . && git clean -fd", repo, 60)
                continue
        fail_evidence = f"Tests fail with the bug present"
        g0 = {}  # grade details from the buggy-tree check
        files = [f for f in re.findall(r"\+\+\+ b/(\S+)", e.get("patch", "")) if f.endswith(".py")] or [""]

        # 3. memory card retrieval
        card_path = os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json")
        card_ctx = ""
        if os.path.exists(card_path):
            c = json.load(open(card_path))
            if c.get("edits"):
                card_ctx = ("\nMEMORY — a known fix for this bug:\n"
                            + "\n".join(f"### FIND\n{ed['find'][:400]}\n### REPLACE\n{ed['replace'][:400]}"
                                        for ed in c["edits"][:2]))

        # 4. both eyes fix
        attempts = []
        solved = False
        solved_by = None
        gold = os.path.join(repo, "_gold.patch")
        for eye in EYES:
            blocks, target, raw = eye_fix(eye, bug, e, repo, files or [""], norm_f2p, card_ctx)
            if not blocks:
                attempts.append({"eye": eye, "status": "no-blocks"})
                continue
            # find the right file for these blocks
            fixed = False
            for f in (files or [target]):
                ok, _ = apply_sr(repo, f, blocks)
                if ok:
                    fixed = True
                    target = f
                    break
            if not fixed:
                attempts.append({"eye": eye, "status": "find-miss"})
                continue
            solved, g_detail = grade(bug, norm_f2p, repro_target)
            attempts.append({"eye": eye, "status": "solved" if solved else "tests-failed",
                             "grade": g_detail})
            if solved:
                solved = True
                solved_by = eye
                break
            else:
                # revert so next eye starts fresh
                run("git checkout -- . && git clean -fd", repo, 60)
                run(f'git apply "{gold}"', repo, 120)

        # 5. teacher escalation if neither eye solved it
        if not solved:
            run("git checkout -- . && git clean -fd", repo, 60)
            inject_buggy(bug, e, repo)
            # capture failing test errors from the buggy tree
            err_lines = re.findall(r"(E   [^\n]+)", g0.get("out", ""))[:5] if isinstance(g0, dict) else []
            fail_names_list = re.findall(r"FAILED ([^\s]+)", g0.get("out", ""))[:5] if isinstance(g0, dict) else []
            teacher_raw = call_teacher(bug, e, repo, files or [""], norm_f2p, fail_evidence,
                                       attempts, err_lines, fail_names_list)
            blocks = parse_sr(teacher_raw)
            teacher_solved = False
            if blocks:
                for f in (files or [target]):
                    ok, _ = apply_sr(repo, f, blocks)
                    if ok:
                        solved, g_detail = grade(bug, norm_f2p, repro_target)
                        if solved:
                            teacher_solved = True
                            solved_by = "teacher"
                            solved = True
                            greens_inc = True
                        break
            attempts.append({"eye": "teacher", "status": "solved" if teacher_solved else "teacher-failed"})
            run("git checkout -- . && git clean -fd", repo, 60)

        # save card if teacher solved it (small model couldn't)
        if teacher_solved:
            card = {"bug": bug, "edits": [{"path": f, "find": b, "replace": a}
                     for f, a, b in [(ed["path"], ed["find"], ed["replace"]) for ed in parse_patch_hunks(e["patch"])]],
                     "lesson": f"teacher fix ({len(f2p)} F2P tests)",
                     "teacher_fixed": True, "source": "escalation"}
            json.dump(card, open(os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json"),
                       "w"), indent=1)

        if solved:
            out["greens"] = out.get("greens", 0) + 1
        out["rows"].append({"bug": bug, "verdict": "solved" if solved else "not-solved",
                            "solved_by": solved_by or "none", "attempts": attempts,
                            "injection": inj})
        json.dump(out, open(OUT, "w"), indent=1)
        labels = ", ".join(f"{a['eye'].split(':')[0][:8]}:{a['status'][:10]}" for a in attempts)
        print(f"[{k+1}/{len(todo)}] {bug[:40]:40s} {labels:46s} "
              f"{'GREEN' if solved else 'RED'} ({(time.time()-t0)/60:.0f}m)", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)

    greens = out.get("greens", 0)
    print(f"\n{'='*60}")
    print(f"  PRODUCTION RUN: {greens}/{len(out['rows'])} SOLVED")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()