"""swebench_ingest.py — FRESH BUG SUPPLY. Downloads SWE-bench Verified
(500 human-verified real GitHub bugs, each with repo + base_commit +
gold patch + failing tests) and converts them into Myron pool format.
No archaeology: every task arrives complete. Rating: this is the same
benchmark Claude/Devin/FrogNano report on — our numbers become comparable.
"""
import json
import os
import sys
import urllib.request

OUT = "C:/Users/edogu/myron/results/swebench_pool.json"
EXAM_OUT = "C:/Users/edogu/myron/exams/swebench_verified.jsonl"

URL = ("https://huggingface.co/datasets/princeton-nlp/SWE-bench_Verified/"
       "resolve/main/data/test-00000-of-00001.parquet")

print("downloading SWE-bench Verified parquet (2MB)...", flush=True)
os.makedirs("C:/Users/edogu/myron/exams", exist_ok=True)
pq_path = "C:/Users/edogu/myron/results/swebench_verified.parquet"
urllib.request.urlretrieve(URL, pq_path)
print("downloaded", os.path.getsize(pq_path), "bytes", flush=True)

# parse parquet with stdlib-free pandas if available; else streams API
try:
    import pandas as pd
    df = pd.read_parquet(pq_path)
    rows = df.to_dict("records")
    print(f"parsed {len(rows)} tasks via pandas", flush=True)
except ImportError:
    print("no pandas — using HF datasets-server paging", flush=True)
    rows = []
    offset = 0
    while True:
        u = ("https://datasets-server.huggingface.co/rows"
             "?dataset=princeton-nlp%2FSWE-bench_Verified"
             "&config=default&split=test&offset=" + str(offset) + "&length=100")
        with urllib.request.urlopen(u, timeout=60) as r:
            d = json.loads(r.read())
        batch = d.get("rows", [])
        if not batch:
            break
        rows.extend(r_.get("row", {}) for r_ in batch)
        offset += len(batch)
        print(f"  paged {len(rows)}/500", flush=True)
        if len(rows) >= 500:
            break

os.makedirs(os.path.dirname(EXAM_OUT), exist_ok=True)
pool = {"source": "swebench_verified", "rows": {}}
n = 0
with open(EXAM_OUT, "w", encoding="utf-8") as fh:
    for r_ in rows:
        iid = r_.get("instance_id", "")
        if not iid:
            continue
        row = {
            "id": iid,
            "repo": r_.get("repo", ""),
            "base_commit": r_.get("base_commit", ""),
            "problem_statement": (r_.get("problem_statement") or "")[:8000],
            "patch": r_.get("patch", "") or "",
            "fail_tests": [
                t for t in (r_.get("test_directives") or
                            (r_.get("FAIL_TO_PASS") or "").splitlines() or [])
                if t
            ],
        }
        pool["rows"][iid] = {
            "id": iid,
            "verdict": "fresh",
            "f2p": row["fail_tests"],
            "base_commit": row["base_commit"],
            "patch": row["patch"],
        }
        fh.write(json.dumps(row) + "\n")
        n += 1

json.dump(pool, open(OUT, "w", encoding="utf-8"), indent=1)
print(f"\nINGESTED: {n} fresh bugs -> {EXAM_OUT}", flush=True)
print("Next: pool_builder consumes these (base_commit = exact photo commit,", flush=True)
print("no history walk needed — the factory's supply chain arrives built).", flush=True)
