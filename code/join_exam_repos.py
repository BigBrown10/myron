import json

corpus = {}
bad = 0
with open(r"C:\bugdata\corpus_verified.jsonl", encoding="utf-8") as f:
    for i, l in enumerate(f):
        l = l.strip()
        if not l:
            continue
        try:
            r = json.loads(l)
        except Exception as e:
            bad += 1
            if bad <= 3:
                print("BAD LINE", i, repr(l[:120]))
            continue
        corpus[r["id"]] = r.get("repo")

print("corpus rows:", len(corpus), "bad lines:", bad)

rows = [json.loads(l) for l in open(r"C:\Users\edogu\boostar\exam_bugs_hard.jsonl", encoding="utf-8") if l.strip()]
miss = 0
out = []
for r in rows:
    repo = corpus.get(r["id"])
    if not repo:
        miss += 1
        print("MISS", r["id"])
    r["repo"] = repo
    out.append(r)
print("joined", len(out) - miss, "of", len(out))
with open(r"C:\Users\edogu\boostar\exam_hard_repos.jsonl", "w", encoding="utf-8") as f:
    for r in out:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
