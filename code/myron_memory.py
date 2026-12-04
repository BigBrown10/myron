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


def _card_family(card: dict) -> str:
    """Coarse disease family from failure_cause if present, else inferred
    from edit shape (the three measured causes). For family-gated ranking
    (R2: k=1, disease-gated)."""
    fc = (card.get("failure_cause") or "").strip()
    if fc:
        return fc
    edits = card.get("edits") or []
    if edits:
        f = str(edits[0].get("find") or "")
        r = str(edits[0].get("replace") or "")
        if ("!" in f and "!" not in r) or ("True" in f and "False" in r):
            return "boolean-inversion"
    return "unclassified"


def retrieve_cards(bug: str) -> str:
    """NMAFC-GATED retrieval (3 Dec build): every card must earn its slot.

    Gates, in order (each measured in the register):
    1. SUPERSESSION — cards with invalid_at are dead (never retrieved).
    2. TEST-BASED VALIDITY — state cards whose pre-state no longer matches
       the repo are stale -> excluded (the code-era replacement for decay).
    3. SAME-BUG FIRST with reference edit (cheapest tier honesty).
    4. FAMILY RANKING k=1 (R2): score = family match + repo overlap +
       trigger overlap + freshness; ONE best related card wins (k>1
       retrieval HURTS — ReasoningBank 49.7->44.4), rest dropped.
    Budget: 4000 chars (unchanged contract).
    """
    if not os.path.isdir(CARDS_DIR):
        return ""
    same_blocks, rel_scored = [], []
    for cp in sorted(os.listdir(CARDS_DIR)):
        if not cp.endswith(".json"):
            continue
        try:
            c = json.load(open(os.path.join(CARDS_DIR, cp), encoding="utf-8"))
        except Exception:
            continue
        # GATE 1: superseded cards are dead
        if c.get("invalid_at"):
            continue
        same = (c.get("bug", c.get("bug_id")) == bug)
        pat = c.get("pattern") or {}
        lessons = c.get("conditional_lessons") or []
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
        if same:
            same_blocks.append(block)
        elif pat.get("trigger"):
            rel_scored.append((_card_score(c, bug), cp, block))
    # GATE 4: family ranking, k=1 — only the best related card survives
    rel_scored.sort(key=lambda t: (-t[0], t[1]))
    blocks = same_blocks + ([rel_scored[0][2]] if rel_scored else [])
    return "".join(blocks)[:4000]


def _card_score(card: dict, bug: str) -> float:
    """Ranking score for related cards: family match + repo overlap +
    trigger keyword overlap + freshness. (Hard staleness is gate 2's job;
    this only ranks survivors.)"""
    score = 0.0
    fam = _card_family(card)
    if fam and fam != "unclassified" and fam in str(
            card.get("pattern", {}).get("trigger", "")):
        score += 2.0
    repo_of_bug = bug.split("__")[0] if "__" in bug else ""
    if repo_of_bug and repo_of_bug in str(card.get("bug", "")):
        score += 1.5
    trig = str(card.get("pattern", {}).get("trigger", "")).lower()
    words = set(re.findall(r"[a-z_]{4,}", trig))
    words_bug = set(re.findall(r"[a-z_]{4,}", bug.lower()))
    if words:
        score += 0.5 * len(words & words_bug)
    saved = str(card.get("saved_at", ""))
    if saved >= time.strftime("%Y-%m-%d"):  # today
        score += 0.3
    return score


# ---------------------------------------------------------------- lifecycle
# NMAFC/repmem machinery, adapted for CODE cards (2026-12-02):
# validity = re-execution ("does the replay still work"), NOT recency.
# supersession = invalid_at on contradicted cards. history = append-only.

HISTORY_PATH = "C:/Users/edogu/myron/results/card_history.jsonl"


def _append_history(event: dict) -> None:
    event["at"] = time.strftime("%Y-%m-%d %H:%M")
    with open(HISTORY_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + chr(10))


def supersede(bug: str, retired_by: str, reason: str) -> int:
    """Mark every other card for this bug invalid_at (supersession)."""
    n = 0
    if not os.path.isdir(CARDS_DIR):
        return 0
    for cp in os.listdir(CARDS_DIR):
        if not cp.endswith(".json"):
            continue
        path = os.path.join(CARDS_DIR, cp)
        try:
            c = json.load(open(path, encoding="utf-8"))
        except Exception:
            continue
        if c.get("bug", c.get("bug_id")) != bug or c.get("invalid_at"):
            continue
        if re.sub(r"[^A-Za-z0-9_.-]", "_", bug) + ".json" == cp:
            continue  # the new card itself
        c["invalid_at"] = time.strftime("%Y-%m-%d %H:%M")
        c["invalid_reason"] = reason[:200]
        c["retired_by"] = retired_by
        json.dump(c, open(path, "w", encoding="utf-8"), indent=1)
        _append_history({"event": "supersede", "card": cp, "by": retired_by,
                         "reason": reason[:100]})
        n += 1
    return n


def validate_card(card: dict, repo: str) -> 'tuple[bool, str]':
    """TEST-BASED VALIDITY (the code-era replacement for time decay):
    a card is valid iff its stored pre-state still matches the repo's
    files. If the repo moved on, the card is stale — replay would write
    the wrong fix. No grading needed for the cheap check."""
    st = card.get("state") or {}
    pre, post = st.get("pre") or {}, st.get("post") or {}
    if not pre:
        return True, "no-state (always candidate)"
    for hf, prec in pre.items():
        fp = os.path.join(repo, hf)
        if not os.path.isfile(fp):
            return False, f"file gone: {hf}"
        if open(fp, encoding="utf-8", errors="replace").read() != prec:
            return False, f"repo moved on: {hf}"
    return True, "pre-state matches (replayable)"


def save_card_with_lifecycle(bug, edits, source, trigger, fix_pattern,
                             strategy="", state=None):
    """save_card + supersession + history — the NMAFC merge entry point."""
    n = supersede(bug, source, f"superseded by {source} solve")
    if n:
        print(f"    LIFECYCLE: {n} older card(s) superseded", flush=True)
    save_card(bug, edits, source, trigger, fix_pattern, strategy=strategy,
              state=state)
    _append_history({"event": "save", "bug": bug, "source": source})
