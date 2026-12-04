"""swe25.py — select 25 pure-python tasks (django + sympy), run through the
fixed pipeline. No compiler wall. No astropy. Small, honest batch."""
import json
import random

random.seed(42)
d = json.load(open("C:/Users/edogu/myron/results/swebench_pool.json"))
picks = []
for iid, r in sorted(d["rows"].items()):
    repo = iid.split("__")[0]
    if repo in ("django", "sympy"):
        picks.append(iid)
    if len(picks) >= 25:
        break
# random sample across repos for variety
random.shuffle(picks)
out = picks[:25]
json.dump({"selected": out}, open("C:/Users/edogu/myron/results/swe25_selected.json", "w"), indent=1)
from collections import Counter
c = Counter(p.split("__")[0] for p in out)
print("selected 25:", dict(c))
