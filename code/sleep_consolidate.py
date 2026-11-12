"""SLEEP — the nightly consolidation pass. The brain improves at sleep.

Runs unattended (Task Scheduler, after the exam baseline is banked):
  1. READ the day: every result file newer than the last sleep gets its
     verified outcomes (solved AND failed) turned into short strategy
     cards — what route worked, what error killed us, in one line each.
  2. COMPRESS with the local model itself (CPU, free): it reads today's
     traces and writes the cards. No outside model, no API key.
  3. MERGE into memory.json as 'active' tier lessons (decay applies —
     stale cards fade unless re-confirmed; retrieval strengthens them).
  4. The NEXT morning: exam_nightly.py candidate --local scores the model
     with these cards injected vs the banked baseline -> PROMOTE/REVERT.

This is the part that learns. It is deliberately tiny: one script, one
file of state (memory.json), all CPU, all local.

Usage:
  python sleep_consolidate.py          # consolidate anything new
  python sleep_consolidate.py --dry    # show cards, don't store
"""
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

WATERMARK = HERE / ".last_sleep"          # iso ts of last consolidation
CARDS_LOG = HERE / "sleep_cards.jsonl"    # every card ever written (audit)


def day_files():
    """Result files the harvesters read, newest-written first."""
    names = ["results_v3_500.json", "results_local_30.json",
             "gaia_level1_53.json", "proxy_results_10.json",
             "proxy_results_hard.json"]
    out = []
    wm = WATERMARK.read_text() if WATERMARK.exists() else "1970-01-01T00:00"
    for n in names:
        p = HERE / n
        if p.exists() and time.strftime("%Y-%m-%dT%H:%M",
                                        time.localtime(p.stat().st_mtime)) > wm:
            out.append(p)
    return out


def extract_outcomes(path):
    """Verified outcomes from one results file: (task, correct, route, calls)."""
    out = []
    d = json.loads(path.read_text(encoding="utf-8"))
    if "results" in d:                      # bench_math / bench_gaia shape
        for r in d["results"]:
            out.append({"task": r.get("id", r.get("task_id", "?")),
                        "ok": r.get("correct") is True,
                        "route": r.get("route", "?"),
                        "calls": r.get("calls", 0)})
    else:                                   # proxy shape
        for r in d:
            out.append({"task": r.get("instance_id", "?"),
                        "ok": bool(r.get("solved")),
                        "route": "swe", "calls": r.get("calls", 0)})
    return out


CARD_PROMPT = """You are the sleep-brain of a problem-solving framework.
Below are today's outcomes AND some problems you personally failed, with the
correct answers shown (you never saw them during the day). Write up to 6
STRATEGY CARDS, each starting with a scope tag:
  [MATH] - a solving technique or habit for competition-math questions
           (what to set up first, how to sanity-check, when the answer is
           suspicious). Learn from the failed problems + their answers.
  [LOOP] - a rule about routes, votes, and budgets for multi-step tasks.
  [WEB]  - a rule about searching/browsing.
Max 4 [MATH] cards; at most one [LOOP] card. Each card: one concrete,
testable line. Never repeat the problem statement; write the general habit.

Route stats: {summary}
Failed problems (with correct answers):
{failures}

Format: one card per line, exactly "CARD: [MATH] <rule>" etc. Nothing else."""


def math_failures(outcomes, limit=12):
    """Failed MATH tasks with gold answers, so the writer can learn the
    actual solving lessons (night #1's cards were route stats only — and
    they measurably HURT the math exam)."""
    m500 = {}
    p = HERE / "math500.jsonl"
    for line in open(p, encoding="utf-8"):
        r = json.loads(line)
        m500[r["unique_id"].split("/")[-1]] = r
    rows, seen = [], set()
    for o in outcomes:
        if o["ok"] or o["route"] not in ("quorum", "critique-vote",
                                         "critique-single", "judge-all-flawed"):
            continue
        key = str(o["task"]).split("/")[-1]
        if key in m500 and key not in seen:
            seen.add(key)
            rows.append(m500[key])
        if len(rows) >= limit:
            break
    return "\n".join(f"- problem: {r['problem'][:200]}... correct: {r['answer']}"
                     for r in rows)


def compress_with_local(outcomes):
    """The local model writes its own strategy cards from the day's outcomes."""
    sys.path.insert(0, str(HERE / "local"))
    import boostar_local   # chat -> ollama
    ok = [o for o in outcomes if o["ok"]]
    bad = [o for o in outcomes if not o["ok"]]
    by_route = {}
    for o in outcomes:
        by_route.setdefault(o["route"], [0, 0])
        by_route[o["route"]][0 if o["ok"] else 1] += 1
    summary = f"solved {len(ok)}, failed {len(bad)}. Per route: " + ", ".join(
        f"{r} {v[0]}W/{v[1]}L" for r, v in sorted(by_route.items()))
    calls_hist = [o["calls"] for o in outcomes]
    if calls_hist:
        summary += f". calls: min {min(calls_hist)}, max {max(calls_hist)}."
    text = boostar_local.chat(
        [{"role": "user", "content":
          CARD_PROMPT.format(summary=summary,
                             failures=math_failures(outcomes))}],
        max_tokens=600, temperature=0.4)
    cards = [l.replace("CARD:", "").strip() for l in text.splitlines()
             if l.strip().startswith("CARD:")]
    return cards[:6], summary


def store_cards(cards, mem):
    """Cards go in as 'active' tier — decay applies, so each night must
    re-earn its keep. Retrieval later strengthens survivors."""
    for c in cards:
        mem = add_memory(mem, c[:240], "active", w=1.0)
    return mem


def main():
    dry = "--dry" in sys.argv
    force = "--force" in sys.argv   # re-learn the same day's outcomes on
                                    # purpose (e.g. after a writer upgrade)
    files = day_files()
    if not files and not force:
        print("sleep: nothing new since last consolidation")
        return
    outcomes = []
    if files:
        for p in files:
            outcomes += extract_outcomes(p)
    else:
        for n in ["results_v3_500.json", "results_local_30.json",
                  "gaia_level1_53.json", "proxy_results_10.json",
                  "proxy_results_hard.json"]:
            p = HERE / n
            if p.exists():
                outcomes += extract_outcomes(p)
    print(f"sleep: {len(outcomes)} fresh outcomes from {len(files)} files")
    cards, summary = compress_with_local(outcomes)
    print(f"summary: {summary}")
    if not cards:
        print("sleep: model wrote no cards — nothing to store")
        return
    for c in cards:
        print("  CARD:", c)
    with CARDS_LOG.open("a", encoding="utf-8") as f:
        for c in cards:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M"),
                                "card": c}) + "\n")
    if dry:
        return
    mem = load_memory()
    before = len(mem["items"])
    mem = store_cards(cards, mem)
    mem["turns"] += 1
    mem = decay_and_prune(mem)
    save_memory(mem)
    WATERMARK.write_text(time.strftime("%Y-%m-%dT%H:%M"))
    print(f"sleep: stored {len(cards)} cards "
          f"({before} -> {len(mem['items'])} items, decay applied)")


# memory helpers reused from boostar (single source of truth for the store)
from boostar import load_memory, save_memory, decay_and_prune, add_memory  # noqa: E402

if __name__ == "__main__":
    main()
