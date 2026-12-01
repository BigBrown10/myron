"""teacher_pass.py — run the teacher+memory step over all tests-failed bugs
from the ledger (they were graded before the teacher step existed).

For each: inject bug -> nemotron writes fix -> apply -> grade -> save card.
Writes: cards/ + teacher_results.json
"""
import ast
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from memory_cards import nemo_fix, save_card
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "teacher_results.json")


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def main():
    v1 = json.load(open("C:/Users/edogu/myron/results/batch_green_results.json"))
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row

    todo = []
    for r in v1["rows"]:
        if r["verdict"] == "tests-failed":
            b = r["bug"]
            ft = parse_tests(exam.get(b, {}))
            slug = re.sub(r"[^A-Za-z0-9_.-]", "_", b)[:80]
            py = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
            if ft and os.path.isfile(py):
                todo.append((b, r))
    print(f"teacher pass: {len(todo)} bugs", flush=True)

    results, fixed = [], 0
    for k, (bug, r) in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
        vpy = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
        run("git checkout -- . && git clean -fd", repo, 60)

        # inject (hand-style: reverse the fix lines in the gold patch)
        from batch_green import inject_bug
        ok, files = inject_bug(bug, e.get("patch", ""))
        if not ok:
            print(f"[{k+1}] {bug[:44]} inject-failed"); continue

        # repro: write it fresh from the problem statement (LLM), then run
        from batch_green import synth_repro
        repro = synth_repro(bug, e, files)
        if not repro:
            repro = ("import sys\nsys.path.insert(0, 'src')\n"
                     "print('no-repro-available')\n")
        open(os.path.join(repo, "_repro_test.py"), "w", encoding="utf-8").write(repro)
        rc, out = run(f'"{vpy}" _repro_test.py', repo, 180)
        fail_msg = out.strip()[-280:]

        # teacher writes the fix on the file(s) the referee shipped
        from rival_referee import ollama_gen
        from sr_fix import sr_prompt
        shipped = r.get("shipped") or (ref_row.get("shipped") if (ref_row := next(
            (x for x in json.load(open("C:/Users/edogu/myron/results/rival_referee_40.json"))["rows"]
             if x["id"] == bug), None)) else [])
        teacher_fixed = False
        for target in (shipped[:1] or [None]):
            if target is None:
                continue
            fp = os.path.join(repo, target)
            if not os.path.isfile(fp):
                base = target.split("/")[-1]
                for root, dirs, files in os.walk(repo):
                    if base in files:
                        fp = os.path.join(root, base); break
                else:
                    continue
            src = open(fp, encoding="utf-8", errors="replace").read()
            edit_raw = nemo_fix(bug, e, repo, target, src, fail_msg)
            blocks = parse_sr(edit_raw) if hasattr(sys.modules['sr_fix'], 'parse_sr') else []
            from sr_fix import parse_sr as _ps
            blocks = _ps(edit_raw)
            if blocks:
                ok2, msg2 = apply_sr(repo, target, blocks)
                if ok2:
                    rc3, out3 = run(f'"{vpy}" _repro_test.py', repo, 180)
                    teacher_fixed = rc3 == 0 and "repro-pass" in out3
        fixed += teacher_fixed
        save_card(bug, {
            "bug": bug, "tier": e.get("tier"),
            "bug_summary": (e.get("problem_statement") or "")[:250],
            "wrong_attempt": fail_msg[:200],
            "lesson": ("teacher fix verified" if teacher_fixed else
                       "teacher attempt did not pass repro"),
            "teacher_fixed": teacher_fixed,
            "saved": time.strftime("%Y-%m-%d %H:%M"),
        })
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} teacher_fixed={teacher_fixed}", flush=True)
        results.append({"bug": bug, "teacher_fixed": teacher_fixed})
        json.dump({"rows": results, "fixed": fixed}, open(OUT, "w"), indent=1)
    print(f"\n==== TEACHER PASS: {fixed}/{len(results)} fixes verified ====")


if __name__ == "__main__":
    main()
