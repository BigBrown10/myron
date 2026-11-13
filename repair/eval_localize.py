"""Measure deterministic localization on real buggy checkouts. No model, no oracle.

Needs the checkouts from:  python -m execgrade.gitcheck --exam EXAM --keep .work/repos
Run:                       python -m repair.eval_localize --exam EXAM --repos .work/repos

Gold = where the reference fix edits the BUGGY file (lines removed, or the
insertion point for pure additions), mapped to files and units.
"""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from execgrade.tasks import is_swesmith, load_exam, to_task  # noqa: E402
from repair.localize import TEST_PATH, localize, pack, read, unit_at, units_of  # noqa: E402

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
BUDGETS = (4000, 8000, 16000)       # chars of code shown to the model (~1.1k/2.3k/4.6k tokens)
SIGNALS = ("test_import", "test_path", "issue_bm25", "issue_symbol", "test_uses", "test_name")


def gold_lines(fix_patch):
    """{file: [buggy-side line numbers the fix touches]}"""
    out, cur, old = {}, None, 0
    for line in fix_patch.split("\n"):
        if line.startswith("--- "):
            p = line[4:].strip()
            cur = p[2:] if p[:2] in ("a/", "b/") else None
            continue
        if line.startswith("+++ ") or line.startswith("diff --git"):
            continue
        m = _HUNK.match(line)
        if m:
            old = int(m.group(1))
            continue
        if cur is None:
            continue
        if line.startswith("-"):
            out.setdefault(cur, []).append(old)
            old += 1
        elif line.startswith("+"):
            out.setdefault(cur, []).append(max(old - 1, 1))   # insertion point
        elif line.startswith(" ") or line == "":
            old += 1
    return {f: sorted(set(v)) for f, v in out.items() if not TEST_PATH.search(f)}


def gold_units(repo, glines):
    keys = set()
    for f, lines in glines.items():
        us = units_of(f, read(repo, f))
        for ln in lines:
            u = unit_at(us, f, ln)
            if u:
                keys.add(u.key)
    return keys


def _git(repo, *args):
    return subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "user.name=execgrade",
                           "-c", "user.email=execgrade@localhost", *args], cwd=repo,
                          capture_output=True).returncode


def prepare_redci(repo, test_ids):
    """Branch `redci` = buggy source + the failing test files restored from `clean`.

    The SWE-smith instance branch deletes the failing tests (hidden-test setup).
    A red CI run is the opposite: the tests are right there, failing.
    """
    if _git(repo, "rev-parse", "-q", "--verify", "redci") == 0:
        return True
    files = sorted({t.split("::")[0] for t in test_ids})
    _git(repo, "checkout", "-q", "-f", "-B", "redci", "buggy")
    for f in files:
        _git(repo, "checkout", "-q", "clean", "--", f)
    _git(repo, "add", "-A")
    ok = _git(repo, "commit", "-q", "--allow-empty", "-m", "restore failing tests") == 0
    _git(repo, "checkout", "-q", "-f", "buggy")
    _git(repo, "clean", "-fdq")
    return ok


def evaluate(tasks, repos, signals=None, setting="red_ci"):
    rows = []
    for t in tasks:
        repo = repos / t.id
        if not (repo / ".git").exists():
            continue
        gl = gold_lines(t.fix_patch)
        if not gl:
            continue
        t0 = time.perf_counter()
        if setting == "red_ci":
            prepare_redci(repo, t.fail_to_pass)
            files, units = localize(str(repo), t.issue, t.fail_to_pass, signals, rev="redci")
        else:   # issue_only: no test ids, tests stay deleted (SWE-bench-style hidden tests)
            files, units = localize(str(repo), t.issue, [], signals, rev="buggy")
        gfiles = set(gl)
        gunits = gold_units(str(repo), gl)
        frank = min((files.index(f) for f in gfiles if f in files), default=10**6)
        fall = max((files.index(f) if f in files else 10**6 for f in gfiles))
        ukeys = [u.key for u in units]
        urank = min((ukeys.index(k) for k in gunits if k in ukeys), default=10**6)
        rec = {"id": t.id, "tier": t.tier, "gold_files": len(gfiles), "gold_units": len(gunits),
               "file_rank": frank, "all_files_rank": fall, "unit_rank": urank,
               "seconds": round(time.perf_counter() - t0, 2)}
        for b in BUDGETS:
            shown = {u.key for u in pack(units, b)}
            rec[f"any_gold_in_{b}"] = bool(gunits & shown)
            rec[f"all_gold_in_{b}"] = bool(gunits) and gunits <= shown
        rows.append(rec)
    return rows


def summarize(rows):
    n = len(rows) or 1
    s = {"n": len(rows)}
    for k in (1, 3, 5, 10):
        s[f"file_top{k}"] = sum(r["file_rank"] < k for r in rows) / n
        s[f"all_files_top{k}"] = sum(r["all_files_rank"] < k for r in rows) / n
        s[f"unit_top{k}"] = sum(r["unit_rank"] < k for r in rows) / n
    for b in BUDGETS:
        s[f"any_gold_in_{b}"] = sum(r[f"any_gold_in_{b}"] for r in rows) / n
        s[f"all_gold_in_{b}"] = sum(r[f"all_gold_in_{b}"] for r in rows) / n
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exam", required=True)
    ap.add_argument("--repos", default=str(ROOT / ".work" / "repos"))
    ap.add_argument("--ablate", action="store_true", help="also score each signal dropped")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    tasks = [to_task(r, fetch_meta=False) for r in load_exam(a.exam) if is_swesmith(r)]
    repos = Path(a.repos)
    pct = lambda x: f"{x:6.1%}"
    out = {"exam": str(a.exam)}
    for setting, label in (("issue_only", "ISSUE ONLY (hidden tests, SWE-bench style)"),
                           ("red_ci", "RED CI (failing tests present and named)")):
        rows = evaluate(tasks, repos, setting=setting)
        s = summarize(rows)
        n = s["n"]
        out[setting] = {"summary": s, "rows": rows}
        print()
        print(f"{label} - {n} buggy checkouts of {Path(a.exam).name}, 0 model tokens, "
              f"median {sorted(r['seconds'] for r in rows)[n // 2]:.1f}s per bug")
        print("                         top1    top3    top5   top10")
        print("  a gold FILE ranked  " + "  ".join(pct(s[f'file_top{k}']) for k in (1, 3, 5, 10)))
        print("  ALL gold files in   " + "  ".join(pct(s[f'all_files_top{k}']) for k in (1, 3, 5, 10)))
        print("  a gold UNIT ranked  " + "  ".join(pct(s[f'unit_top{k}']) for k in (1, 3, 5, 10)))
        print("  code budget shown to the model      any gold unit   all gold units")
        for b in BUDGETS:
            print(f"    {b:>6} chars (~{b / 3.5 / 1000:.1f}k tokens)        "
                  f"{pct(s[f'any_gold_in_{b}'])}          {pct(s[f'all_gold_in_{b}'])}")
        by_tier = {}
        for r in rows:
            by_tier.setdefault(r["tier"], []).append(r)
        for tier, rr in sorted(by_tier.items()):
            ss = summarize(rr)
            print(f"  tier {tier:<7} n={ss['n']:<3} file_top1 {pct(ss['file_top1'])}  "
                  f"unit_top5 {pct(ss['unit_top5'])}  all-gold-in-8k {pct(ss['all_gold_in_8000'])}")
    if a.ablate:
        out["ablation_red_ci"] = {}
        print()
        print("  ablation, red CI (drop one signal):  file_top1  unit_top5  all-gold-in-8k")
        for sig in SIGNALS:
            keep = tuple(x for x in SIGNALS if x != sig)
            ss = summarize(evaluate(tasks, repos, keep))
            out["ablation_red_ci"]["without_" + sig] = ss
            print(f"    without {sig:<13}              {pct(ss['file_top1'])}     "
                  f"{pct(ss['unit_top5'])}      {pct(ss['all_gold_in_8000'])}")
    out_path = Path(a.out or ROOT / "results" / "exec" / f"localize_{Path(a.exam).stem}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"-> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
