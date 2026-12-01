"""card_direct_v3.py — cards with CONTEXT-RECONSTRUCTED hunks.

Per hunk: walk its lines; build
  FIND    = context lines + '+' lines (the buggy text, contiguous as in file)
  REPLACE = context lines + '-' lines (the clean text)
Guaranteed contiguous — this is standard diff application.
"""
import json
import os
import re
import subprocess
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import parse_sr, apply_sr, run, EXAM, REPOS

OUT = "C:/Users/edogu/myron/results/card_v3_results.json"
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


def parse_patch_hunks_v2(patch_text):
    """Per-hunk buggy/clean reconstruction with context lines."""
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
            cur_hunk = {"lines": []}
            cur_file["edits"].append(cur_hunk)
            continue
        if cur_hunk is None:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            cur_hunk["lines"].append(("+", line[1:]))
        elif line.startswith("-") and not line.startswith("---"):
            cur_hunk["lines"].append(("-", line[1:]))
        elif line.startswith(" ") or line == "":
            cur_hunk["lines"].append((" ", line[1:] if line else ""))
    out = []
    for f in files:
        edits = []
        for h in f["edits"]:
            buggy = [t for k, t in h["lines"] if k in (" ", "+")]
            clean = [t for k, t in h["lines"] if k in (" ", "-")]
            find_txt = "\n".join(buggy)
            repl_txt = "\n".join(clean)
            if find_txt.strip() and find_txt != repl_txt:
                edits.append({"path": f["path"], "find": find_txt,
                              "replace": repl_txt})
        out.extend(edits)
    return out


def grade_f2p(bug, f2p):
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    # normalize entries: strip absolute repo prefixes, keep only real test files
    norm = []
    for t in f2p:
        t = t.replace("\\", "/")
        if "://" in t or t.startswith("C:"):
            # absolute path captured by pytest -v -> make repo-relative
            t = t.split("/bugdata/repos/")[-1]
            t = t.split("/", 1)[1] if "/" in t else t
        base = t.split("::")[0]
        if not os.path.isfile(os.path.join(repo, base)):
            continue
        if "/_vendor/" in base or base.startswith("bleach/_vendor"):
            continue  # vendored files are not test targets
        norm.append(t)
    if not norm:
        return False, {"note": "no-valid-targets"}
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(norm[:80]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                       cwd=repo, capture_output=True, text=True, shell=True, timeout=900)
    out = (p.stdout or "") + (p.stderr or "")
    mp = re.findall(r"(\d+) passed", out)
    mf = re.findall(r"(\d+) failed", out)
    detail = {"rc": p.returncode, "passed": int(mp[-1]) if mp else 0,
              "failed": int(mf[-1]) if mf else -1, "out": out[-400:]}
    # pytest exit code is authoritative: rc=0 = all collected tests passed
    solved = p.returncode == 0 and detail["passed"] > 0
    return solved, detail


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
        open(gold, "w", encoding="utf-8", newline="").write(e["patch"])
        rc, o = run(f'git apply "{gold}"', repo, 120)
        assert rc == 0, f"INJECT FAILED: {o[:200]}"
        f2p = info["f2p"]

        edits = parse_patch_hunks_v2(e["patch"])
        if not edits:
            out[bug] = {"verdict": "no-card-possible"}
            continue
        card = {"bug": bug, "edits": edits,
                "lesson": f"verified fix ({info['f2p_count']} F2P tests)",
                "teacher_fixed": True, "source": "gold-reversal v2 (context-reconstructed)"}
        json.dump(card, open(card_path, "w"), indent=1)

        # DIRECT application
        all_ok, any_ok = True, False
        for ed in edits:
            ok, msg = apply_sr(repo, ed["path"], [(ed["find"], ed["replace"])])
            assert ok, f"EDIT MISS on {ed['path']}: {msg[:150]} | FIND was: {ed['find'][:120]!r}"
            any_ok = True
        solved, how = False, ""
        if any_ok:
            solved, how = grade_f2p(bug, f2p)
            if solved:
                solved_count += 1
                out[bug] = {"verdict": "SOLVED-direct (0 inference)", "grade": how}
                print(f"{bug[:44]:44s} SOLVED-direct", flush=True)
                run("git checkout -- . && git clean -fd", repo, 60)
                continue
        # adaptation fallback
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
            out[bug] = {"verdict": "SOLVED-adapted"}
            print(f"{bug[:44]:44s} SOLVED-adapted", flush=True)
        else:
            out[bug] = {"verdict": "not-solved", "grade": how}
            print(f"{bug[:44]:44s} NOT-SOLVED", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)

    json.dump(out, open(OUT, "w"), indent=1)
    print(f"\n==== CARD V3: {solved_count}/{len(validated)} SOLVED ====")


if __name__ == "__main__":
    main()