"""memory_cards.py — the prod memory layer: teacher fills when main models fail.

On solver failure:
  1. nemotron writes the correct fix (SR blocks)
  2. the harness applies + grades it (same judge)
  3. the WHOLE trace (bug, wrong attempts, teacher fix, verdict) is saved as a
     memory card into the repmem-style store: cards/<bug>.json
Later runs retrieve matching cards into the solver's prompt (solve_live /
sr_fix) — the main model "remembers" the lesson without retraining.
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rival_referee import ollama_gen
from sr_fix import sr_prompt, parse_sr, apply_sr, run
import urllib.request

CARDS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cards")
os.makedirs(CARDS_DIR, exist_ok=True)

NEMO_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NEMO_MODEL = "moonshotai/kimi-k3.1-pro"


def _key():
    with open("C:/Users/edogu/rivalnet/.env") as fh:
        for line in fh:
            if line.startswith("NVIDIA_API_KEY"):
                return line.split("=", 1)[1].strip()
    raise RuntimeError("key missing")


def nemo_fix(bug, e, repo, target_path, src, fail_msg):
    """Teacher writes the fix as SR blocks, given the real file + failure."""
    prompt = (
        "You are a senior repair engineer. The file below has a bug. A smaller "
        "model tried to fix it and failed; its test failure is shown.\n"
        "Produce the CORRECT edit as:\n"
        "### FIND\n<exact lines from the current content>\n"
        "### REPLACE\n<corrected lines>\n"
        "FIND must copy the file content EXACTLY. Keep the edit minimal.\n\n"
        f"FILE: {target_path}\n"
        f"CURRENT CONTENT:\n{src[:8000]}\n\n"
        f"BUG ISSUE:\n{e.get('problem_statement', '')[:2000]}\n\n"
        f"SOLVER'S TEST FAILURE:\n{fail_msg[:400]}\n\n"
        "EDIT:")
    body = json.dumps({"model": NEMO_MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 4096, "temperature": 0.2,
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request(NEMO_URL, data=body, headers={
        "Authorization": "Bearer " + _key(), "Content-Type": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                out = json.loads(r.read())
            msg = out["choices"][0]["message"]
            c = msg.get("content") or ""
            return c.encode("ascii", "replace").decode()
        except Exception as exc:
            if attempt == 2:
                return "__ERROR__ " + str(exc)
            time.sleep(8)
    return "__ERROR__"


def save_card(bug, card):
    path = os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json")
    json.dump(card, open(path, "w"), indent=1)
    return path


def load_card(bug):
    path = os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json")
    return json.load(open(path)) if os.path.exists(path) else None


def retrieve_similar(bug, e, cards_dir=CARDS_DIR, top_k=3):
    """Simple retrieval: same-repo cards first, then keyword overlap. v0: same
    repo + same tier. Upgrade path: vector search over card summaries."""
    out = []
    for f in sorted(os.listdir(cards_dir)):
        if not f.endswith(".json"):
            continue
        try:
            c = json.load(open(os.path.join(cards_dir, f)))
        except Exception:
            continue
        same_repo = bug.split("__")[0] == f.replace(".json", "").split("__")[0]
        same_tier = c.get("tier") == e.get("tier")
        score = (2 if same_repo else 0) + (1 if same_tier else 0)
        if score > 0:
            out.append((score, f, c))
    out.sort(reverse=True)
    return [c for _, _, c in out[:top_k]]


def card_context(cards):
    """Format retrieved cards for prompt injection."""
    if not cards:
        return ""
    parts = []
    for c in cards[:3]:
        parts.append("LESSON from a similar bug:\n"
                     f"  bug: {c.get('bug_summary', '')[:200]}\n"
                     f"  wrong attempt: {c.get('wrong_attempt', '')[:150]}\n"
                     f"  what fixed it: {c.get('lesson', '')[:300]}")
    return "\n\n".join(parts)
