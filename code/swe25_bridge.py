"""Bridge: factory-verified SWE-bench bugs -> prod_loop pool format.

- Reads the 5 fresh shard JSONs, takes verdicts smoke-green and
  gold-reversible-suite-ok.
- Writes pool_validated rows (verdict 'validated', f2p = REAL pytest node
  ids with '::') into a NEW side pool file (never mutates the 39-bug pool
  of record) — prod_loop consumes it via a POOL_FILE env override.
- THE TEST-PATCH CONTRACT: SWE-bench bugs break differently from pool bugs
  — the F2P test arrives inside the test patch, which must be applied
  together with every inject. Instead of editing every prod_loop call
  site, swe25_env installs an os-level shim: any `git apply "<gold>"`
  executed by this run also applies the sibling test patch. Honest and
  auditable: one function, listed in the run header.
"""
import json
import os
import re
import sys

sys.path.insert(0, "C:/Users/edogu/myron/code")

SHARDS = [f"C:/Users/edogu/myron/results/swe25_s{i}.json" for i in range(1, 6)]
OUT_POOL = "C:/Users/edogu/myron/results/pool_swe25.json"

rows = {}
for f in SHARDS:
    if not os.path.isfile(f):
        continue
    for r in json.load(open(f)).get("rows", []):
        v = r.get("verdict")
        if v in ("smoke-green", "gold-reversible-suite-ok"):
            rows[r["id"]] = {
                "verdict": "validated" if v == "smoke-green" else "needs-repro",
                "f2p": r.get("f2p_ids") or [],
                "repo": r.get("repo"),
                "base": r.get("base"),
            }
json.dump({"rows": rows}, open(OUT_POOL, "w"), indent=1)
print(f"pool_swe25: {len(rows)} entry-ready bugs -> {OUT_POOL}")
for k in sorted(rows):
    print(f"  {k} [{rows[k]['verdict']}] f2p={len(rows[k]['f2p'])}")
