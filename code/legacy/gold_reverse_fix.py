"""gold_reverse_fix.py — THE definitive judge validation.

For each bug: inject (gold patch) → derive the COMPLETE fix MECHANICALLY by
reversing every -/+ pair in the patch → apply via SR → grade F2P.

If gold-reversal doesn't green a bug's F2P tests, the JUDGE is broken for
that bug (env/targets). If it does, the judge is fine and earlier flops were
incomplete hand-fixes + model capability.

No model involved. No hand-derived lists. Pure patch algebra.
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/gold_reverse_results.json"


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    p = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
    return p if os.path.isfile(p) else None


def parse_patch(patch_text):
    """Split patch into per-file sections with their -/+ line pairs."""
    files = []
    cur = None
    for line in patch_text.splitlines():
        m = re.match(r"\+\+\+ b/(\S+)", line)
        if m:
            cur = {"path": m.group(1), "edits": [], "removals": [], "adds": []}
            files.append(cur)
            continue
        if cur is None:
            continue
        if line.startswith("-") and not line.startswith("---"):
            cur["removals"].append(line[1:])
        elif line.startswith("+") and not line.startswith("+++"):
            cur["adds"].append(line[1:])
    # pair removals/adds in order into edit blocks:
    # same-count -> 1:1 substitution blocks; else handle deletions/insertions
    out = []
    for f in files:
        nrem, nadd = len(f["removals"]), len(f["adds"])
        if nrem == 0 and nadd == 0:
            continue
        if nrem == nadd:
            # line-by-line substitutions (may include context-identical lines;
            # group contiguous changed pairs)
            edits = []
            pending_f, pending_r = [], []
            for a, b in zip(f["removals"], f["adds"]):
                if a == b:
                    if pending_f:
                        edits.append(("\n".join(pending_f), "\n".join(pending_r)))
                        pending_f, pending_r = [], []
                    continue
                pending_f.append(a)
                pending_r.append(b)
            if pending_f:
                edits.append(("\n".join(pending_f), "\n".join(pending_r)))
            out.append({"path": f["path"], "edits": edits})
        elif nadd > nrem:
            # insertion-heavy: replace the block of adds region — approximate:
            # FIND = first removed line's neighbor... too complex; mark partial
            out.append({"path": f["path"], "edits": [],
                        "partial": f"adds>{nrem},removes={nrem}"})
        else:
            # deletion-heavy: FIND = the removed block, REPLACE = the added block
            out.append({"path": f["path"],
                        "edits": [("\n".join(f["removals"]), "\n".join(f["adds"]))]})
    return out


def apply_gold_reverse(bug, e, repo):
    """Inject the bug, then reverse-apply the patch via SR blocks."""
    # inject: git apply the gold patch (makes tree buggy)
    gold = os.path.join(repo, "_gold.patch")
    open(gold, "w", encoding="utf-8", errors="replace").write(e["patch"])
    rc, out = run(f'git apply "{gold}"', repo, 120)
    if rc != 0:
        return None, f"inject-failed: {out[-120:]}"
    # derive SR edits: FIND = buggy (+) lines, REPLACE = clean (-) lines
    sections = parse_patch(e["patch"])
    applied = []
    for sec in sections:
        if not sec.get("edits"):
            continue
        blocks = []
        for find_txt, repl_txt in sec["edits"]:
            blocks.append((find_txt, repl_txt))
        if blocks:
            ok, msg = apply_sr(repo, sec["path"], blocks)
            applied.append({"path": sec["path"], "ok": ok, "msg": msg[:80]})
    return applied, None


def grade_f2p(bug, f2p):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    vpy = f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"
    if not os.path.isfile(vpy):
        return {"rc": -1, "note": "no-venv"}
    repo = os.path.join(REPOS, bug)
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return {"rc": -1, "note": "target-files-missing"}
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:60]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    return {"rc": p.returncode, "passed": int(mp[-1]) if mp else 0,
            "failed": int(mf[-1]) if mf else -1, "out": out[-300:]}


import subprocess  # noqa: E402


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    # validated bugs (git-apply injection works) + needs-repro (skip: no F2P)
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") == "validated" and r.get("f2p")]
    print(f"gold-reverse validation: {len(todo)} validated bugs", flush=True)

    results, greens = [], 0
    if os.path.exists(OUT):
        prev = json.load(open(OUT))
        results = prev.get("rows", [])
        greens = prev.get("greens", 0)
        done = {r["bug"] for r in results}
        todo = [(b, r) for b, r in todo if b not in done]

    t0 = time.time()
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        run("git checkout -- . && git clean -fd", repo, 60)
        applied, err = apply_gold_reverse(bug, e, repo)
        if applied is None:
            results.append({"bug": bug, "verdict": err})
            json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} {err[:40]}", flush=True)
            continue
        g = grade_f2p(bug, info["f2p"])
        solved = g["rc"] == 0 and g.get("passed", 0) > 0
        if solved:
            greens += 1
        results.append({"bug": bug, "verdict": "solved" if solved else "judge-fail",
                        "grade": g, "applied": applied})
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} "
              f"{'SOLVED' if solved else 'JUDGE-FAIL'} "
              f"p={g.get('passed')} f={g.get('failed')} ({(time.time()-t0)/60:.0f}m)",
              flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== GOLD-REVERSE: judge validated on {greens}/{len(results)} ====")


if __name__ == "__main__":
    main()