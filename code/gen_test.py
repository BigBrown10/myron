"""gen_test.py — THE GENERALIZATION TEST (the paper's core claim).

Question: does a verified fix-card for bug A improve the small model's solve
rate on an UNSEEN bug B of the same pattern family?

Design (3 conditions per held-out bug B, all graded by B's validated repro):
  - BASELINE:  qwen alone (known: 0% on these)
  - TYPE-XFER: card from a bug with the SAME SWE-smith injection type
               (e.g. func_pm_class_rm card -> func_pm_class_rm bug)
  - CONTROL:   card from an UNRELATED bug (should not help if cards are specific)

Card usage: the card's FIND/REPLACE is shown as a PATTERN EXAMPLE — the model
adapts it to bug B's code. Not direct application (that's memorization).

Report: solve counts per condition. Type-xfer > control = pattern transfer
is real = the learning claim holds.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS
from rival_referee import ollama_gen

OUT = "C:/Users/edogu/myron/results/gen_test_results.json"
CARDS_DIR = "C:/Users/edogu/myron/code/cards"
OR_URL = "https://openrouter.ai/api/v1/chat/completions"
OR_MODEL = "deepseek/deepseek-chat"
FIXER = "qwen3.5:4b"


def load_keys():
    with open("C:/Users/edogu/boostar/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "OPENROUTER_API_KEY":
                return value.strip()
    raise RuntimeError("no key")


OR_KEY = load_keys()


def call_ds(prompt):
    body = json.dumps({"model": OR_MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2}).encode()
    req = urllib.request.Request(OR_URL, data=body, headers={
        "Authorization": "Bearer " + OR_KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.loads(r.read())
    return (resp["choices"][0]["message"].get("content") or "")


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def inj_type(bug):
    """Extract the SWE-smith injection type from the bug id."""
    m = re.search(r"(func_pm_\w+|func_basic|combine_file|combine_module|lm_rewrite)", bug)
    return m.group(1) if m else "other"


def parse_tests(e):
    ft = e.get("fail_tests") or []
    if isinstance(ft, str):
        try:
            ft = ast.literal_eval(ft)
        except Exception:
            ft = []
    return ft if isinstance(ft, list) else []


def run_validated_target(bug, repro=None, tests=None):
    """Run the bug's validated target (repro preferred). Returns (solved, tail)."""
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    if repro:
        rp = os.path.join(repo, "_repro_test.py")
        open(rp, "w", encoding="utf-8", newline="\n").write(repro)
        p = subprocess.run(f'"{vpy}" _repro_test.py', cwd=repo, capture_output=True,
                           text=True, shell=True, timeout=300)
        out = (p.stdout or "") + (p.stderr or "")
        return ("repro-pass" in out), out.strip().splitlines()[-1][:100]
    if tests:
        targets = [t for t in tests if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
        if targets:
            argsfile = os.path.join(repo, "_t.txt")
            open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:60]))
            p = subprocess.run(
                f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
            out = (p.stdout or "") + (p.stderr or "")
            mp = re.findall(r"(\d+) passed", out)
            return (p.returncode == 0 and mp and int(mp[-1]) > 0), out[-150:]
    return False, "no-target"


def attempt(bug, e, card, label):
    """One fixer attempt on bug B with an optional pattern card."""
    repo = os.path.join(REPOS, bug)
    tests = parse_tests(e)
    files = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
    files = [f for f in files if f.endswith(".py")] or files
    target = files[0]
    fp = os.path.join(repo, target)
    if not os.path.isfile(fp):
        return {"label": label, "status": "no-file"}
    src = open(fp, encoding="utf-8", errors="replace").read()
    card_ctx = ""
    if card:
        card_ctx = (
            "\n\nREFERENCE — how a SIMILAR bug was fixed in another project "
            "(pattern example, adapt to this code):\n"
            f"### FIND\n{card['find'][:500]}\n### REPLACE\n{card['replace'][:500]}\n"
            "The pattern: identify the faulty condition/check and restore correct logic.")
    prompt = (
        f"You are a software repair engineer. File {target} contains a bug.\n\n"
        f"ISSUE:\n{e['problem_statement'][:2000]}\n"
        f"{card_ctx}\n\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:9000]}\n\n"
        "OUTPUT FORMAT:\n### FIND\n<exact lines>\n### REPLACE\n<corrected lines>\n")
    raw = call_ds(prompt)
    blocks = parse_sr(raw)
    if not blocks:
        return {"label": label, "status": "no-blocks"}
    ok, _ = apply_sr(repo, target, blocks)
    if not ok:
        return {"label": label, "status": "find-miss"}
    solved, tail = run_validated_target(bug, tests=tests)
    return {"label": label, "status": "solved" if solved else "tests-failed",
            "tail": tail}


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    gated = json.load(open("C:/Users/edogu/myron/results/gated_repros.json")).get("gated", {})

    # the gradeable set: validated (with F2P) + gated (with repros)
    gradeable = []
    for bug, r in pool["rows"].items():
        if r.get("verdict") == "validated" and r.get("f2p"):
            gradeable.append((bug, {"f2p": r["f2p"], "repro": None}))
    for bug, g in gated.items():
        if bug not in {b for b, _ in gradeable}:
            gradeable.append((bug, {"f2p": [], "repro": g["repro"]}))
    print(f"gradeable pool: {len(gradeable)} bugs", flush=True)
    for b, _ in gradeable:
        print(f"  {b[:60]} [{inj_type(b)}]", flush=True)

    out = {}
    if os.path.exists(OUT):
        out = json.load(open(OUT))
    solved_by_type, solved_by_control = 0, 0
    tested = 0
    for bug, info in gradeable:
        if bug in out:
            continue
        e = exam.get(bug)
        if not e:
            continue
        repo = os.path.join(REPOS, bug)
        run("git checkout -- . && git clean -fd", repo, 60)
        gold = os.path.join(repo, "_gold.patch")
        open(gold, "w", encoding="utf-8", newline="").write(e["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0:
            out[bug] = {"verdict": "inject-failed"}
            continue
        my_type = inj_type(bug)
        # pick cards: same-type card from a DIFFERENT bug; unrelated control card
        cards_by_bug = {}
        for f in os.listdir(CARDS_DIR):
            if f.endswith(".json"):
                c = json.load(open(os.path.join(CARDS_DIR, f)))
                if c.get("edits") and isinstance(c["edits"], list) and                         c["edits"][0].get("find") and c["edits"][0].get("replace"):
                    # normalize: first edit's find/replace at top level
                    c["find"] = c["edits"][0]["find"]
                    c["replace"] = c["edits"][0]["replace"]
                    cards_by_bug[c["bug"]] = c
                elif c.get("find") and c.get("replace"):
                    cards_by_bug[c["bug"]] = c
        same_type_card = next((c for b2, c in cards_by_bug.items()
                               if b2 != bug and inj_type(b2) == my_type), None)
        control_card = next((c for b2, c in cards_by_bug.items()
                             if inj_type(b2) != my_type), None)
        attempts = []
        # BASELINE (no card)
        attempts.append(attempt(bug, e, None, "baseline"))
        # TYPE-XFER (same-type card)
        if same_type_card:
            attempts.append(attempt(bug, e, same_type_card, "type-xfer"))
        # CONTROL (unrelated card)
        if control_card:
            attempts.append(attempt(bug, e, control_card, "control"))
        # verdicts
        solved_labels = [a["label"] for a in attempts if a["status"] == "solved"]
        if "type-xfer" in solved_labels:
            solved_by_type += 1
        if "control" in solved_labels:
            solved_by_control += 1
        tested += 1
        out[bug] = {"type": my_type, "attempts": attempts,
                    "solved_labels": solved_labels}
        json.dump(out, open(OUT, "w"), indent=1)
        labels_str = ", ".join(f"{a['label']}:{a['status']}" for a in attempts)
        print(f"[{tested}] {bug[:40]:40s} [{my_type}] {labels_str}", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== GEN TEST: type-xfer solved {solved_by_type}, "
          f"control solved {solved_by_control}, of {tested} bugs ====")


if __name__ == "__main__":
    main()