"""pattern_extract.py — derive ABSTRACT fix patterns from gold patches.

The research finding: 4B models can't abstract from examples, but they CAN
bind slots to a rule. So we extract the pattern OUTSIDE the model (deterministic
AST-level diff) and store the RULE, not the specific lines.

Input: gold patch (bug injection diff)
Output: an abstract pattern card:
  - trigger: what code shape indicates this bug type
  - fix_rule: the general fix as a template with slots
  - slots: what fills each blank per new bug

No LLM needed for extraction — pure diff algebra.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/abstract_patterns.json"


def extract_changes(patch_text):
    """Per-file, per-hunk: extract the CHANGED lines only (no context)."""
    files = []
    cur_file = None
    cur_hunk = None
    for line in patch_text.splitlines():
        m = re.match(r"\+\+\+ b/(\S+)", line)
        if m:
            cur_file = {"path": m.group(1), "hunks": []}
            files.append(cur_file)
            cur_hunk = None
            continue
        if cur_file is None:
            continue
        if line.startswith("@@"):
            cur_hunk = {"adds": [], "removes": []}
            cur_file["hunks"].append(cur_hunk)
            continue
        if cur_hunk is None:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            cur_hunk["adds"].append(line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            cur_hunk["removes"].append(line[1:])
    out = []
    for f in files:
        all_adds = []
        all_removes = []
        for h in f["hunks"]:
            all_adds.extend(h["adds"])
            all_removes.extend(h["removes"])
        if all_adds or all_removes:
            out.append({"path": f["path"], "adds": all_adds, "removes": all_removes})
    return out


def classify_change(adds, removes):
    """Classify the TYPE of change from the -/+ line pairs."""
    kinds = set()
    all_text = "\n".join(adds + removes)

    # boolean inversion: 'not X' -> 'X' or 'X' -> 'not X'
    for r in removes:
        for a in adds:
            if a.strip() == r.strip().replace("not ", "", 1):
                kinds.add("boolean-inversion")
            if a.strip() == "not " + r.strip():
                kinds.add("boolean-inversion")
            if r.strip().replace("not ", "") == a.strip():
                kinds.add("boolean-inversion")

    # condition tightening: 'if X:' -> 'if X and Y:' or 'if X or Y:'
    for r in removes:
        m_r = re.match(r"(\s*)if (.+):", r)
        for a in adds:
            m_a = re.match(r"(\s*)if (.+):", a)
            if m_r and m_a and m_r.group(2).strip() in m_a.group(2):
                if " and " in m_a.group(2) or " or " in m_a.group(2):
                    kinds.add("condition-tightening")
                elif m_a.group(2).strip() != m_r.group(2).strip():
                    kinds.add("condition-modification")

    # assignment change: X = A -> X = B (same variable, different value)
    for r in removes:
        m_r = re.match(r"(\s*)(\w+) = (.+)", r)
        for a in adds:
            m_a = re.match(r"(\s*)(\w+) = (.+)", a)
            if m_r and m_a and m_r.group(2) == m_a.group(2):
                kinds.add("assignment-change")

    # error type change: raise XError -> raise YError
    for r in removes:
        m_r = re.search(r"raise (\w+)", r)
        for a in adds:
            m_a = re.search(r"raise (\w+)", a)
            if m_r and m_a and m_r.group(1) != m_a.group(1):
                kinds.add("error-type-change")

    # literal change: number/string constant changed
    for r in removes:
        m_r = re.search(r"['\"](\w+)['\"]|(\b\d+\b)", r)
        for a in adds:
            m_a = re.search(r"['\"](\w+)['\"]|(\b\d+\b)", a)
            if m_r and m_a and (m_r.group(1) != m_a.group(1) or m_r.group(2) != m_a.group(2)):
                kinds.add("constant-change")

    # return value change
    for r in removes:
        m_r = re.match(r"(\s*)return (.+)", r)
        for a in adds:
            m_a = re.match(r"(\s*)return (.+)", a)
            if m_r and m_a:
                kinds.add("return-value-change")

    # line deletion (dead code removal)
    if removes and not adds:
        kinds.add("dead-code-removal")

    # line insertion (missing check added)
    if adds and not removes:
        kinds.add("missing-check-added")

    return kinds


def extract_pattern(bug, patch_text):
    """Extract the ABSTRACT pattern from a gold patch."""
    changes = extract_changes(patch_text)
    patterns = []
    for ch in changes:
        kinds = classify_change(ch["adds"], ch["removes"])
        # build the ABSTRACT rule (not the specific lines)
        for a, r in zip(ch["adds"][:3], ch["removes"][:3]):
            kind = kinds.pop() if kinds else "unknown"

            # extract the ABSTRACT shape
            m_r = re.match(r"(\s*)(.*)", r)
            m_a = re.match(r"(\s*)(.*)", a)
            indent = m_r.group(1) if m_r else ""
            old_code = m_r.group(2) if m_r else ""
            new_code = m_a.group(2) if m_a else ""

            # what KIND of token changed?
            old_tokens = re.findall(r"\w+|[^\w\s]", old_code)
            new_tokens = re.findall(r"\w+|[^\w\s]", new_code)

            # find the specific diff token
            diff_token = None
            for ot, nt in zip(old_tokens, new_tokens):
                if ot != nt:
                    diff_token = f"{ot} -> {nt}"
                    break

            if not diff_token and len(old_tokens) != len(new_tokens):
                diff_token = f"line-length {len(old_tokens)} -> {len(new_tokens)}"

            patterns.append({
                "file": ch["path"],
                "kind": kind,
                "diff_token": diff_token or "structural",
                "old_shape": old_code.strip()[:100],
                "new_shape": new_code.strip()[:100],
                "indent": len(indent),
                "rule": f"When you see a line matching the {kind} pattern, "
                        f"apply the {diff_token or 'structural'} change.",
            })

    return patterns


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") in ("validated", "needs-repro") and b in exam]
    print(f"pattern extraction: {len(todo)} bugs", flush=True)

    out = {"patterns": {}}
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        patterns = extract_pattern(bug, e["patch"])
        out["patterns"][bug] = {
            "patterns": patterns,
            "f2p_count": info.get("f2p_count", 0),
            "tier": e.get("tier"),
        }
        kinds = [p["kind"] for p in patterns]
        tokens = [p["diff_token"] for p in patterns]
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} "
              f"kinds={kinds} tokens={tokens[:2]}", flush=True)

    json.dump(out, open(OUT, "w"), indent=1)
    print(f"\npatterns extracted: {len(out['patterns'])} bugs")


if __name__ == "__main__":
    main()