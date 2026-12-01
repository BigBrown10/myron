"""myron_memory.py — card v3 store: schema, save, retrieval.

Extracted verbatim from prod_loop.py (hardening gate). The NMAFC lifecycle
layer (test-based validity, supersession, family consolidation) builds on
this module — ARCHITECTURE.md §11 item 0.
"""
import json
import os
import re
import time

CARDS_DIR = "C:/Users/edogu/myron/code/cards"

# family disease rules — extracted once from all solved bugs
FAMILY_RULES = {}
if os.path.isfile("C:/Users/edogu/myron/results/pattern_rules.json"):
    try:
        FAMILY_RULES = json.load(
            open("C:/Users/edogu/myron/results/pattern_rules.json",
                 encoding="utf-8"))
    except Exception:
        FAMILY_RULES = {}


def save_card(bug: str, edits: 'list[dict]', source: str,
              trigger: str, fix_pattern: str, strategy: str = "",
              state: 'dict | None' = None) -> None:
    card = {
        "bug": bug,
        "pattern": {"trigger": trigger[:400], "scope": "",
                    "fix_pattern": fix_pattern[:400]},
        "failure_cause": "",
        "conditional_lessons": [f"IF {trigger[:200]} THEN {fix_pattern[:200]}"],
        "strategy": strategy[:500],
        "edits": edits,
        "state": state,   # {pre:{file:content}, post:{file:content}}
        "source": source,
        "teacher_written": source == "teacher",
        "referee_gated": True,
        "saved_at": time.strftime("%Y-%m-%d %H:%M"),
    }
    path = os.path.join(CARDS_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", bug) + ".json")
    json.dump(card, open(path, "w", encoding="utf-8"), indent=1)
    print(f"    CARD SAVED ({source}) -> {os.path.basename(path)}", flush=True)


def retrieve_cards(bug: str) -> str:
    """All relevant cards (same-bug recurrence + related families)."""
    adapter = ""
    if not os.path.isdir(CARDS_DIR):
        return adapter
    for cp in sorted(os.listdir(CARDS_DIR)):
        if not cp.endswith(".json"):
            continue
        try:
            c = json.load(open(os.path.join(CARDS_DIR, cp), encoding="utf-8"))
        except Exception:
            continue
        pat = c.get("pattern") or {}
        lessons = c.get("conditional_lessons") or []
        same = (c.get("bug", c.get("bug_id")) == bug)
        if not same and not pat.get("trigger"):
            continue
        block = ("\nMEMORY (this exact bug was solved before):\n" if same
                 else "\nMEMORY (related solved bug):\n")
        if pat.get("trigger"):
            block += f"Trigger: {str(pat['trigger'])[:280]}\n"
        if pat.get("fix_pattern"):
            block += f"Fix approach: {str(pat['fix_pattern'])[:280]}\n"
        for l in lessons[:3]:
            block += f"  {l if isinstance(l, str) else json.dumps(l)}\n"
        if c.get("strategy"):
            block += f"Strategy used before: {str(c['strategy'])[:300]}\n"
        edits = c.get("edits") or []
        if same and edits:
            ed = edits[0]
            if ed.get("find") and ed.get("replace"):
                block += (f"Reference edit:\n### FIND\n{str(ed['find'])[:400]}\n"
                          f"### REPLACE\n{str(ed['replace'])[:400]}\n")
        adapter += block
    return adapter[:4000]
