"""batch_v2.py — rerun ONLY the tests-failed bugs from batch v1 with the
function-region focused fixer (the werkzeug lesson back-ported).

Reads batch_green_results.json, re-processes every 'tests-failed' bug through:
  inject -> repro (SAME repro as v1, re-synthesized if missing) -> focused-SR
  v2 -> judge. Ledger: batch_v2_results.json.
"""
import ast
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import batch_green as B

OUT_JSON = "C:/Users/edogu/myron/results/batch_v2_results.json"


def main():
    v1 = json.load(open("C:/Users/edogu/myron/results/batch_green_results.json"))
    todo = [r["bug"] for r in v1["rows"] if r["verdict"] == "tests-failed"]
    print(f"v2 rerun: {len(todo)} tests-failed bugs, model={B.MODEL}", flush=True)

    exam = {}
    for l in open(B.EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row

    results, greens = [], 0
    if os.path.exists(OUT_JSON):
        prev = json.load(open(OUT_JSON))
        results = prev.get("rows", [])
        greens = prev.get("greens", 0)
        done = {r["bug"] for r in results}
        todo = [b for b in todo if b not in done]

    t0 = time.time()
    for k, bug in enumerate(todo):
        r = B.one_bug(bug, exam[bug], None)
        results.append(r)
        if r["verdict"] == "solved" and r.get("clean"):
            greens += 1
        json.dump({"rows": results, "greens": greens}, open(OUT_JSON, "w"), indent=1)
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} {r['verdict']:>20s} "
              f"{r.get('regression','')[:20]:20s} ({(time.time()-t0)/60:.0f}m)", flush=True)
    print(f"\n==== V2: {greens}/{len(results)} SOLVED CLEAN ====")


if __name__ == "__main__":
    main()
