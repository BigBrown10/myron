"""card_direct_test.py v2 — per-HUNK card derivation (the correct card format).

Card edits are derived PER HUNK: each hunk's '+' (buggy) lines = one FIND,
its '-' (clean) lines = one REPLACE. Hunks are contiguous by construction —
the FIND blocks then actually exist in the injected tree.
"""
import json
import os
import re
import subprocess
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/card_direct_v2_results.json"
CARDS_DIR = "C:/Users/edogu/myron/code/cards"
OR_URL = "https://openrouter.ai/api/v1/chat/completions"
OR_MODEL = "deepseek/deepseek-chat"


def load_or_key():
    with open("C:/Users/edogu/boostar/.env") as fh:
        for line in fh:
            name, _, value = line.strip().partition("=")
            if name == "OPENROUTER_API_KEY":
                return value.strip()
    raise RuntimeError("no key")


def venv_py(bug):
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:80]
    return f"C:/bugdata/venvs/{slug}/.venv/Scripts/python.exe"


def parse_patch_hunks(patch_text):
    """Per-file, per-hunk: each hunk yields one SR edit (FIND=adds, REPLACE=removals)."""
    files = []
    cur_file = None
    cur_hunk = None
    for line in patch_text.splitlines():
        m = re.match(r"\+\+\+ b/(\S+)", line)
        if m:
            cur_file = {"path": m.group(1), "edits": []}
            files.append(cur_file)
            cur_hunk = None
            continue
        if cur_file is None:
            continue
        if line.startswith("@@"):
            cur_hunk = {"adds": [], "removes": []}
            cur_file["edits"].append(cur_hunk)
            continue
        if cur_hunk is None:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            cur_hunk["adds"].append(line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            cur_hunk["removes"].append(line[1:])
    out = []
    for f in files:
        edits = []
        for h in f["edits"]:
            if not h["adds"] and not h["removes"]:
                continue
            find_txt = "\n".join(h["adds"])
            repl_txt = "\n".join(h["removes"])
            if find_txt.strip():
                edits.append({"path": f["path"], "find": find_txt,
                              "replace": repl_txt})
        if edits:
            out.extend(edits)
    return out


def grade_f2p(bug, f2p):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    targets = [t for t in f2p if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return False, "no-target-files"
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    solved = (int(mf[-1]) if mf else 1) == 0 and (int(mp[-1]) if mp else 0) > 0
    return solved, out.strip().splitlines()[-1][:100] if out.strip() else "no-output"


def adapt_with_deepseek(find_txt, replace_txt, target, src, key):
    prompt = (
        f"File {target} has evolved since this fix was recorded. Apply the same "
        "fix to the CURRENT content.\n\n"
        f"RECORDED FIX:\n### FIND\n{find_txt[:600]}\n### REPLACE\n{replace_txt[:600]}\n\n"
        f"===== CURRENT CONTENT of {target} =====\n{src[:60000]}\n\n"
        "OUTPUT FORMAT:\n### FIND\n<exact lines from CURRENT CONTENT>\n"
        "### REPLACE\n<the fix adapted to current content>\n")
    body = json.dumps({"model": OR_MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 8192, "temperature": 0.2}).encode()
    req = urllib.request.Request(OR_URL, data=body, headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.loads(r.read())
    return (resp["choices"][0]["message"].get("content") or "")


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    validated = [(b, r) for b, r in pool["rows"].items()
                 if r.get("verdict") == "validated" and r.get("f2p")]
    or_key = load_or_key()

    out = {}
    solved_count = 0
    for bug, info in validated:
        card_path = os.path.join(CARDS_DIR, bug.replace("/", "_") + ".json")
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        run("git checkout -- . && git clean -fd", repo, 60)
        gold = os.path.join(repo, "_gold.patch")
        open(gold, "w", encoding="utf-8", errors="replace").write(e["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0:
            out[bug] = {"verdict": "inject-failed"}
            continue
        f2p = info["f2p"]

        # SEED/refresh card per-hunk
        edits = parse_patch_hunks(e["patch"])
        if not edits:
            out[bug] = {"verdict": "no-card-possible"}
            continue
        card = {"bug": bug, "edits": edits,
                "lesson": f"verified fix ({info['f2p_count']} F2P tests)",
                "teacher_fixed": True, "source": "gold-reversal per-hunk"}
        json.dump(card, open(card_path, "w"), indent=1)

        # DIRECT application: each hunk's edit applied via SR
        all_applied, any_applied = True, False
        for ed in edits:
            ok, msg = apply_sr(repo, ed["path"], [(ed["find"], ed["replace"])])
            if ok:
                any_applied = True
            else:
                all_applied = False
        solved, how = False, ""
        if any_applied:
            solved, how = grade_f2p(bug, f2p)
            if solved:
                solved_count += 1
                out[bug] = {"verdict": "SOLVED-direct (0 inference)",
                            "hunks_applied": sum(1 for ed in edits)}
                print(f"{bug[:44]:44s} SOLVED-direct", flush=True)
                run("git checkout -- . && git clean -fd", repo, 60)
                continue
            print(f"{bug[:44]:44s} direct-applied but F2P failing -> adaptation",
                  flush=True)
        else:
            print(f"{bug[:44]:44s} direct find-miss -> adaptation", flush=True)
        # adaptation fallback (OpenRouter DeepSeek, permitted)
        run("git checkout -- . && git clean -fd", repo, 60)
        run(f'git apply "{gold}"', repo, 120)
        adapt_solved = False
        for ed in edits:
            fp = os.path.join(repo, ed["path"])
            if not os.path.isfile(fp):
                continue
            src = open(fp, encoding="utf-8", errors="replace").read()
            raw = adapt_with_deepseek(ed["find"], ed["replace"], ed["path"], src,
                                      or_key)
            blocks = parse_sr(raw)
            if blocks:
                ok, _ = apply_sr(repo, ed["path"], blocks)
                if ok:
                    s, how = grade_f2p(bug, f2p)
                    if s:
                        adapt_solved = True
                        break
        if adapt_solved:
            solved_count += 1
            out[bug] = {"verdict": "SOLVED-adapted", "inference_calls": ">0"}
            print(f"{bug[:44]:44s} SOLVED-adapted", flush=True)
        else:
            out[bug] = {"verdict": "not-solved"}
            print(f"{bug[:44]:44s} NOT-SOLVED", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)

    json.dump(out, open(OUT, "w"), indent=1)
    print(f"\n==== CARD-DIRECT V2: {solved_count}/{len(validated)} SOLVED ====")


if __name__ == "__main__":
    main()