"""pattern_rules.py — build all 7 abstract fix-pattern rules from the gold patches.

Each rule is stored as a v2 card with:
  - pattern rule (the general fix approach)
  - the SPECIFIC changes as reference (for the teacher to verify)
  - matching criteria (scope, cause) for retrieval
Output: pattern_rules.json — the card library the fixer queries.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pattern_extract import extract_changes, classify_change

OUT = "C:/Users/edogu/myron/results/pattern_rules.json"
EXAM = "C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl"


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") in ("validated", "needs-repro") and b in exam]
    print(f"pattern rules: {len(todo)} bugs", flush=True)

    # collect ALL changes grouped by kind
    all_patterns = {}
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        changes = extract_changes(e["patch"])
        for ch in changes:
            kinds = classify_change(ch["adds"], ch["removes"])
            for kind in kinds:
                if kind not in all_patterns:
                    all_patterns[kind] = {"count": 0, "bugs": [], "examples": []}
                all_patterns[kind]["count"] += 1
                if bug not in all_patterns[kind]["bugs"]:
                    all_patterns[kind]["bugs"].append(bug)
                if len(all_patterns[kind]["examples"]) < 3:
                    all_patterns[kind]["examples"].append({
                        "bug": bug,
                        "file": ch["path"],
                        "old": ch["removes"][:3],
                        "new": ch["adds"][:3],
                    })

    # build the rule library
    rules = {}
    for kind, data in sorted(all_patterns.items(), key=lambda x: -x[1]["count"]):
        rules[kind] = {
            "count": data["count"],
            "bugs": data["bugs"],
            "examples": data["examples"],
            "rule": RULE_TEXT.get(kind, f"Find and fix {kind.replace('-', ' ')} changes."),
            "matching_hints": MATCHING_HINTS.get(kind, []),
        }

    json.dump(rules, open(OUT, "w"), indent=1)
    for kind, data in sorted(rules.items(), key=lambda x: -x[1]["count"]):
        print(f"{kind:26s} count={data['count']:3d} bugs={len(data['bugs']):2d}", flush=True)
    print(f"\nrule library: {len(rules)} rules covering {sum(r['count'] for r in rules.values())} changes")


RULE_TEXT = {
    "boolean-inversion": "Find boolean conditions where the logic direction is inverted (missing 'not', added 'not', swapped comparison operators like == to !=, in to not in). Restore the original logical direction.",
    "constant-change": "Find string literals, numbers, or named constants whose values were changed to incorrect alternatives. Restore the original value.",
    "return-value-change": "Find return statements that return the wrong value, wrong type, or wrong object. Restore the correct return.",
    "assignment-change": "Find variable assignments that assign the wrong value, wrong variable, or wrong expression. Restore the correct assignment.",
    "error-type-change": "Find raise statements or error handling that raises or catches the wrong exception type. Restore the correct exception.",
    "condition-modification": "Find conditional statements whose comparison operators were changed (== to !=, < to >, etc). Restore the original comparison.",
    "dead-code-removal": "Find code that was incorrectly removed or commented out. Restore the missing code.",
    "missing-check-added": "Find newly added validation or guard checks that don't belong. Remove them or restore the original logic.",
    "unknown": "Find the structural changes described by the failing test errors.",
}

MATCHING_HINTS = {
    "boolean-inversion": ["inverted condition", "wrong boolean direction", "missing not", "extra not", "swapped comparison"],
    "constant-change": ["wrong value", "wrong number", "wrong string", "changed constant", "hardcoded value"],
    "return-value-change": ["wrong return", "returns None", "returns wrong type", "missing return"],
    "assignment-change": ["wrong variable", "assigned to wrong", "wrong source", "copy-paste error"],
    "error-type-change": ["wrong exception", "wrong error type", "should raise", "wrong catch"],
    "condition-modification": ["wrong comparison", "changed operator", "swapped operators", "wrong check"],
}


if __name__ == "__main__":
    main()
