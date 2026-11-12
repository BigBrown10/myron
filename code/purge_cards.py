"""Purge the rejected strategy cards (night #1 cards hurt the exam 46->28).
Uses the store's own atomic-save pattern; logs rejections to the audit log."""
import json
import os

P = r"C:\Users\edogu\boostar\memory.json"
mem = json.load(open(P))
bad_marks = ["judge-all-flawed", "Prioritize quorum", "hard stop after 3",
             'retry" justification']
kept, removed = [], []
for it in mem["items"]:
    if any(b in it["text"] for b in bad_marks):
        removed.append(it["text"][:60])
    else:
        kept.append(it)
mem["items"] = kept
tmp = P + ".tmp"
with open(tmp, "w") as f:
    json.dump(mem, f, indent=1)
os.replace(tmp, P)
print("removed", len(removed), "cards; items now", len(mem["items"]))
with open(r"C:\Users\edogu\boostar\sleep_cards.jsonl", "a") as f:
    for r in removed:
        f.write(json.dumps({"ts": "2026-11-06 PURGE", "card": r,
                            "rejected": "hurt exam 46->28"}) + "\n")
