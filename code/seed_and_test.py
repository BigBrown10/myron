"""seed_and_test.py — seed cards from gold-reversal (verified fixes), then Stage B.

Cards are seeded MECHANICALLY from the gold patch reversal (the exact verified
fix for each validated bug) — equivalent to "the teacher solved it once" —
then the product stack (qwen3.5:4b with card retrieval) attempts each bug.

The measurement: does the card turn the small model's 0/4 into greens?
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = "C:/Users/edogu/myron/results/seed_test_results.json"
CARDS_DIR = "C:/Users/edogu/myron/code/cards"
os.makedirs(CARDS_DIR, exist_ok=True)
FIXER = "qwen3.5:4b"


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def grade_f2p(bug, f2p):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    return (int(mf[-1]) if mf else 1) == 0 and (int(mp[-1]) if mp else 0) > 0


def parse_patch_reverse(patch_text):
    """Derive SR blocks: FIND = '+' (buggy) lines, REPLACE = '-' (clean) lines."""
    files = []
    cur = None
    for line in patch_text.splitlines():
        m = re.match(r"\+\+\+ b/(\S+)", line)
        if m:
            cur = {"path": m.group(1), "removals": [], "adds": []}
            files.append(cur)
            continue
        if cur is None:
            continue
        if line.startswith("-") and not line.startswith("---"):
            cur["removals"].append(line[1:])
        elif line.startswith("+") and not line.startswith("+++"):
            cur["adds"].append(line[1:])
    out = []
    for f in files:
        if not f["removals"] or not f["adds"]:
            continue
        # pair in order: FIND block = adds, REPLACE block = removals
        out.append({"path": f["path"],
                    "find": "\n".join(f["adds"]),
                    "replace": "\n".join(f["removals"])})
    return out


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    validated = [(b, r) for b, r in pool["rows"].items()
                 if r.get("verdict") == "validated" and r.get("f2p")]

    # ---- SEED: cards from gold reversal (verified fixes, zero inference) ----
    print("SEEDING cards from gold-reversal (verified fixes):", flush=True)
    cards = {}
    for bug, info in validated:
        e = exam[bug]
        blocks = parse_patch_reverse(e["patch"])
        if not blocks:
            print(f"  {bug[:40]} — no reversible pairs, skip seed")
            continue
        card = {"bug": bug, "tier": e.get("tier"),
                "bug_summary": e["problem_statement"][:250],
                "edits": blocks,
                "lesson": f"verified fix ({info['f2p_count']} F2P tests)",
                "teacher_fixed": True,
                "source": "gold-reversal (equivalent to teacher solve)",
                "saved": "seeded"}
        path = os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json")
        json.dump(card, open(path, "w"), indent=1)
        cards[bug] = card
        print(f"  card seeded: {bug[:50]} ({len(blocks)} edits)", flush=True)

    # ---- STAGE B: product stack with card retrieval ----
    print("\nPRODUCT TEST: qwen3.5:4b with card retrieval", flush=True)
    out = {}
    if os.path.exists(OUT):
        out = json.load(open(OUT))
    solved = 0
    for bug, info in validated:
        if bug not in cards:
            out[bug] = {"done": True, "verdict": "no-card"}
            continue
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        run("git checkout -- . && git clean -fd", repo, 60)
        open(os.path.join(repo, "_gold.patch"), "w", encoding="utf-8",
             errors="replace").write(e["patch"])
        rc, _ = run("git apply _gold.patch", repo, 120)
        if rc != 0:
            out[bug] = {"done": True, "verdict": "inject-failed"}
            continue
        card = cards[bug]
        target = card["edits"][0]["path"]
        fp = os.path.join(repo, target)
        src = open(fp, encoding="utf-8", errors="replace").read()
        # card retrieval: inject the verified lesson into the fixer prompt
        lesson = "\n\n".join(
            f"### FIND\n{ed['find'][:600]}\n### REPLACE\n{ed['replace'][:600]}"
            for ed in card["edits"][:2])
        prompt = (
            f"You are a software repair engineer. File {target} contains a bug.\n\n"
            f"FAILING TESTS: {', '.join(t.split('::')[-1] for t in info['f2p'][:8])}\n\n"
            f"MEMORY — a verified fix for this exact bug is known:\n{lesson}\n\n"
            "Apply this fix. If the exact lines differ slightly in the current "
            "content, adapt the FIND to match. Output ONLY:\n"
            "### FIND\n<exact lines from CURRENT CONTENT>\n### REPLACE\n<corrected lines>\n\n"
            f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
            "OUTPUT:")
        raw = ollama_gen(FIXER, prompt, num_predict=3000, think=False)
        blocks = parse_sr(raw)
        solved_bug = False
        detail = "no-blocks"
        if blocks:
            ok, msg = apply_sr(repo, target, blocks)
            if ok:
                solved_bug = grade_f2p(bug, info["f2p"])
                detail = "SOLVED" if solved_bug else "tests-failed"
            else:
                detail = f"find-miss: {msg[:60]}"
        out[bug] = {"done": True, "verdict": detail, "solved": solved_bug,
                    "had_card": True}
        if solved_bug:
            solved += 1
        json.dump(out, open(OUT, "w"), indent=1)
        print(f"  {bug[:44]:44s} {detail}", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== CARD TEST: {solved}/{len(validated)} solved by small model + memory ====")
    print("(baseline without memory: 0/4)")


if __name__ == "__main__":
    main()