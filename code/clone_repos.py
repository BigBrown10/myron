import json
import os
import subprocess
import sys
from pathlib import Path

# clone_repos.py - shallow-clone the swesmith repos for the hard exam.
# Each repo's HEAD is the bugged snapshot ("Initial commit"), so depth 1 is exact.
exam, dest = sys.argv[1], sys.argv[2]
Path(dest).mkdir(parents=True, exist_ok=True)
rows = [json.loads(l) for l in open(exam, encoding="utf-8") if l.strip()]
ok = fail = skip = 0
for r in rows:
    d = Path(dest) / r["id"]
    if d.exists():
        skip += 1
        continue
    url = f"https://github.com/{r['repo']}.git"
    rc = subprocess.run(["git", "clone", "--depth", "1", "--quiet", url, str(d)],
                        capture_output=True, text=True)
    if rc.returncode == 0:
        ok += 1
        print("OK  ", r["id"][:50], flush=True)
    else:
        fail += 1
        print("FAIL", r["id"][:50], rc.stderr.strip()[-120:], flush=True)
print(f"done: ok={ok} fail={fail} skip={skip} total={len(rows)}")
