"""card_schema_v2.py — upgraded memory card schema + migration.

Old card (v1): a receipt — specific fix, specific file.
New card (v2): a recipe with slots — pattern + failure-cause + conditional lesson.

New schema:
{
  "bug": "...",
  "edits": [{"path": ..., "find": ..., "replace": ...}],
  "pattern": {
    "trigger": "<WHEN: what condition/code shape indicates this bug>",
    "scope": "<WHERE: what kind of code (validation, serialization, etc)>",
    "fix_pattern": "<DO: the general fix approach, not the specific lines>",
    "slots": {"<name>": "<description of what fills this blank>", ...}
  },
  "failure_cause": "wrong-logic | wrong-location | wrong-shape | wrong-format",
  "conditional_lessons": [
    "IF <situation X>, THEN <do Y>"
  ],
  "teacher_written": true,
  "referee_gated": true,
  ... legacy fields preserved for backwards compat
}
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rival_referee import ollama_gen

CARDS_DIR = "C:/Users/edogu/myron/code/cards"
TEACHER = "nvidia/nemotron-3-ultra-550b-a55b"

# the referee's failure-cause taxonomy (already computed deterministically)
CAUSES = {
    "wrong-location": "the fix was applied to the wrong file or wrong function",
    "wrong-logic": "the boolean/logic direction was inverted or the condition was wrong",
    "wrong-shape": "the patch format didn't match the expected structure",
    "wrong-format": "the model emitted the wrong output format (diff instead of SR, etc)",
    "insufficient-context": "the model didn't have enough information about the codebase",
}


def analyze_cause(attempts, gold_patch):
    """Derive failure_cause from the referee's attempt records."""
    if not attempts:
        return "unknown"
    statuses = [a.get("status", "") for a in attempts]
    if any("apply-failed" in s or "find-miss" in s for s in statuses):
        return "wrong-location"
    if any("tests-failed" in s for s in statuses):
        return "wrong-logic"
    if any("no-blocks" in s or "no-diff" in s for s in statuses):
        return "wrong-format"
    if any("inject-failed" in s for s in statuses):
        return "wrong-location"
    return "unknown"


def extract_slots(patch_text, target_files):
    """Extract the concrete values from a gold patch that fill the recipe slots."""
    slots = {}
    files = re.findall(r"\+\+\+ b/(\S+)", patch_text)
    if files:
        slots["file"] = files[0].split("/")[-1]
    # find the function name from the patch context
    ctx_lines = re.findall(r" (?:def|class) (\w+)", patch_text)
    if ctx_lines:
        slots["function"] = ctx_lines[-1]
    # find the variable/symbol names from - lines (what was wrong)
    removals = re.findall(r"^-(.*)$", patch_text, re.MULTILINE)
    vars_found = re.findall(r"\b([a-z_][a-z_0-9]*)\b", "\n".join(removals[:5]))
    if vars_found:
        slots["symbol"] = vars_found[0]
    return slots


def upgrade_card(old_card, exam_e, teacher_raw=None):
    """Convert a v1 card to v2 schema. Uses the teacher if available."""
    bug = old_card.get("bug", "")
    edits = old_card.get("edits", [])
    patch = exam_e.get("patch", "")
    problem = exam_e.get("problem_statement", "")[:500]

    # mechanical: derive slots from the patch
    slots = extract_slots(patch, [ed.get("path", "") for ed in edits])

    # derive failure cause from the attempts (referee taxonomy)
    cause = old_card.get("failure_cause") or analyze_cause(
        old_card.get("attempts", []), patch)

    # teacher writes the pattern + conditional lesson
    pattern = {}
    lessons = []
    if teacher_raw:
        pass  # teacher_raw already parsed below
    else:
        # ask the teacher to write the pattern + conditional lessons
        prompt = (
            "You are analyzing a bug fix to extract the GENERAL pattern.\n\n"
            f"BUG:\n{problem}\n\n"
            f"THE FIX (applied):\n" + "\n".join(
                f"  {ed.get('path','?')}: change '{ed.get('find','')[:80]}' "
                f"to '{ed.get('replace','')[:80]}'" for ed in edits[:3]) + "\n\n"
            "Output JSON with EXACTLY these keys:\n"
            '{"trigger": "<one sentence: what code shape indicates this bug>",\n'
            ' "scope": "<one word: validation|serialization|auth|parsing|...>",\n'
            ' "fix_pattern": "<one sentence: the general fix approach>",\n'
            ' "slots": {"<placeholder_name>": "<what fills this blank>"} ,\n'
            ' "conditional_lessons": ["IF <situation>, THEN <do Y>", ...]}\n'
            "Be specific but general enough to apply to similar bugs. "
            "Reply ONLY with JSON.")
        raw = ollama_gen(TEACHER, prompt, num_predict=1500, think=False)
        try:
            m = re.search(r"\{.*\}", raw, re.S)
            parsed = json.loads(m.group(0))
            pattern = {"trigger": parsed.get("trigger", ""),
                       "scope": parsed.get("scope", ""),
                       "fix_pattern": parsed.get("fix_pattern", ""),
                       "slots": parsed.get("slots", {})}
            lessons = parsed.get("conditional_lessons", [])
        except Exception:
            pattern = {"trigger": problem[:200], "scope": "unknown",
                       "fix_pattern": "revert the injected changes"}
            lessons = []

    new_card = {
        "bug": bug,
        "edits": edits,
        "pattern": pattern,
        "failure_cause": cause,
        "conditional_lessons": lessons,
        "slots_extracted": slots,
        "teacher_written": True,
        "referee_gated": old_card.get("referee_gated", True),
        # legacy fields preserved
        "lesson": old_card.get("lesson", ""),
        "teacher_fixed": old_card.get("teacher_fixed", True),
        "source": old_card.get("source", "migrated"),
    }
    return new_card


def migrate_all(teacher=True):
    """Upgrade all existing v1 cards to v2 schema."""
    migrated = 0
    for f in sorted(os.listdir(CARDS_DIR)):
        if not f.endswith(".json"):
            continue
        path = os.path.join(CARDS_DIR, f)
        old = json.load(open(path, encoding="utf-8"))
        if "pattern" in old:
            continue  # already v2
        bug = old.get("bug", "")
        exam_e = {}
        for l in open("C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl",
                      encoding="utf-8"):
            if l.strip():
                row = json.loads(l)
                if row["id"] == bug:
                    exam_e = row
                    break
        new = upgrade_card(old, exam_e)
        json.dump(new, open(path, "w"), indent=1)
        migrated += 1
        print(f"  migrated: {bug[:50]} (cause={new['failure_cause']}, "
              f"scope={new['pattern']['scope']})", flush=True)
    print(f"\nmigrated {migrated} cards to v2 schema")


if __name__ == "__main__":
    migrate_all(teacher=True)
