"""agent_harness.py — agentic harness v0: let the model READ the repo before fixing.

Protocol (parser-friendly for a 1.7B model):
  context  = issue + failing tests + repo file listing (paths, truncated)
  model may answer with:
    READ: <relative path>     (up to 3 per round, up to MAX_ROUNDS rounds)
    FIX: ...                  (final answer: names files + the change)
  harness appends requested file contents (truncated) and re-prompts.
  If no FIX after MAX_ROUNDS, one final forced "FIX now" round.

Grading: identical file_hit grader as the closed-book exams -> comparable.
Usage (box): python agent_harness.py --arm base|--adapter --out results.json
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

HERE = Path(__file__).parent

# Env fix: torchvision's DLL is broken in this machine's XPU torch install and
# we never use it (text-only model). Hide it from transformers' package checks.
import importlib.util as _ilu

_orig_find_spec = _ilu.find_spec
_ilu.find_spec = lambda name, *a, **k: (
    None if name == "torchvision" else _orig_find_spec(name, *a, **k))

MAX_ROUNDS = 3
READS_PER_ROUND = 3
FILE_CAP = 3000          # chars of a file returned per READ
TREE_CAP = 150           # max paths shown in the listing
PROMPT_TOKEN_CAP = 4000  # input cap per round (components sized to fit)
GEN_READ = 120           # new tokens for a READ round
GEN_FIX = 320            # new tokens for the FIX round

CODE_EXT = (".py", ".pyx", ".rs", ".js", ".ts", ".c", ".h", ".cpp", ".java",
            ".toml", ".cfg", ".ini", ".yaml", ".yml", ".json", ".txt", ".rst",
            ".md", ".html")
PATH_RE = re.compile(r"[\w./\\-]{4,}")

def build_context(r, tree):
    listing = "\n".join(tree[:TREE_CAP])
    if len(tree) > TREE_CAP:
        listing += f"\n... ({len(tree) - TREE_CAP} more files)"
    # The closed-book exam template (byte-identical context) + agentic layer:
    # repo file list + up to MAX_ROUNDS-1 rounds of file inspection.
    return ("You are a software repair engine. Given the issue, the failing "
            "tests, and the relevant source code near the bug, output which "
            "file(s) to change and the code change.\n\n"
            f"ISSUE:\n{r['problem_statement'][:1200]}\n\n"
            f"FAILING TESTS: {', '.join((r.get('fail_tests') or [])[:3])}\n\n"
            "RELEVANT CODE (current source near the bug):\n"
            f"{r['grounding'][:4000]}\n\n"
            "FULL REPOSITORY FILE LIST (you may inspect any of these before "
            "answering):\n" + listing + "\n\n"
            "You may reply with file paths (one per line, max 3) to inspect "
            "their contents before your final answer, or go straight to your "
            "final answer.\n")


def parse_paths(text):
    """Accept every way a 1.7B model might name files: READ: lines,
    <file>...</file> tags, or bare path-looking tokens."""
    paths = []
    for m in re.finditer(r"READ[：:]\s*([^\n]+)", text):
        p = m.group(1).strip().strip("`'\"")
        if p:
            paths.append(p)
    for m in re.finditer(r"<file>([\s\S]*?)</file>", text):
        p = m.group(1).strip()
        for line in p.splitlines():
            line = line.strip().strip("`'\"")
            if line:
                paths.append(line)
    for tok in PATH_RE.findall(text):
        if tok.lower().endswith(CODE_EXT) and ("/" in tok or "\\" in tok):
            paths.append(tok.strip())
    seen, out = set(), []
    for p in paths:
        p = p.strip().strip("`'\"* ")
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def has_fix(text):
    return re.search(r"(?m)^\s*FIX[：:]", text) is not None


def existing_files(repo, paths, limit):
    out = []
    for p in paths:
        if len(out) >= limit:
            break
        cands = [p, p.replace("\\", "/"), p.lstrip("./")]
        for c in cands:
            if c and (Path(repo) / c).is_file() and c not in out:
                out.append(c)
                break
    return out


def file_body(repo, path):
    fp = Path(repo) / path
    if not fp.exists():
        return f"(file not found: {path})"
    try:
        s = fp.read_text(errors="replace")
    except Exception as e:
        return f"(unreadable: {e})"
    if len(s) <= FILE_CAP:
        return s
    return s[:FILE_CAP // 2] + "\n...[truncated]...\n" + s[-FILE_CAP // 4:]


def run_agent(model, tok, r, repo, device):
    tree = subprocess.run(["git", "ls-files"], cwd=repo, capture_output=True,
                          text=True).stdout.split()
    msgs = build_context(r, tree)
    prior = ""        # finished rounds (text + which files were inspected)
    last_blocks = ""  # file contents from the most recent round only
    for rnd in range(MAX_ROUNDS):
        if rnd < MAX_ROUNDS - 1:
            prompt = msgs + prior
        else:
            prompt = (msgs + prior + last_blocks +
                      "\nNow give your final answer.\n"
                      "FIX: File(s) that must be changed: ")
        enc = tok(prompt, return_tensors="pt", truncation=True,
                  max_length=PROMPT_TOKEN_CAP).to(device)
        n_tok = enc["input_ids"].shape[1]
        if n_tok >= PROMPT_TOKEN_CAP:
            print(f"    [warn] prompt hit cap {n_tok} tok (truncation!)",
                  flush=True)
        out = model.generate(**enc, max_new_tokens=GEN_READ if rnd < MAX_ROUNDS - 1 else GEN_FIX,
                             do_sample=False, no_repeat_ngram_size=3,
                             repetition_penalty=1.1,
                             pad_token_id=tok.eos_token_id)
        text = tok.decode(out[0, enc["input_ids"].shape[1]:],
                          skip_special_tokens=True)
        if rnd == MAX_ROUNDS - 1:
            return "FIX: File(s) that must be changed: " + text, prior
        reads = existing_files(repo, parse_paths(text), READS_PER_ROUND)
        if reads:
            prior += (f"\n--- round {rnd+1} ---\n" + text +
                      "\n(inspected: " + ", ".join(reads) + ")\n")
            last_blocks = "\n".join(f"==== FILE: {p} ====\n{file_body(repo, p)}"
                                    for p in reads)
        else:
            prior += (f"\n--- round {rnd+1} ---\n" + text +
                      "\n(No valid file paths. Name a file path from the "
                      "repository to inspect, or prepare your FIX.)\n")
            last_blocks = ""
    return "", prior


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", default="base")
    ap.add_argument("--adapter", default="")
    ap.add_argument("--exam", default=str(HERE / "exam_hard_repos.jsonl"))
    ap.add_argument("--repos", default="C:/bugdata/repos")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.bfloat16 if dev == "cuda" else torch.float32
    tok = AutoTokenizer.from_pretrained("Qwen/Qwen3-1.7B-Base")
    model = AutoModelForCausalLM.from_pretrained(
        "Qwen/Qwen3-1.7B-Base", dtype=dtype).to(dev)
    model.config.use_cache = True
    if args.adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, args.adapter)
        print(f"adapter loaded: {args.adapter}", flush=True)
    model.eval()

    rows = [json.loads(l) for l in open(args.exam, encoding="utf-8") if l.strip()]
    print(f"harness arm={args.arm} rows={len(rows)}", flush=True)

    def gold_files(patch):
        return sorted(set(re.findall(r"(?:a|b)/([\w./\\-]+\.\w+)", patch)))

    def pred_files(text):
        return sorted(set(re.findall(r"[\w./\\-]+\.\w+", text)))

    results = []
    n_hit = 0
    t0 = time.perf_counter()
    for k, r in enumerate(rows):
        repo = Path(args.repos) / r["id"]
        if not repo.exists():
            print(f"[{k+1}] MISSING REPO {r['id']}", flush=True)
            continue
        try:
            ans, _ = run_agent(model, tok, r, str(repo), dev)
        except Exception as e:
            ans = f"(agent error: {e})"
        gf, pf = gold_files(r["patch"]), pred_files(ans)
        gset, pset = set(gf), set(pf)
        hit = bool(gset & pset)
        n_hit += hit
        results.append({"id": r["id"], "tier": r.get("tier"), "file_hit": hit,
                        "gold_files": gf[:5], "pred_files": pf[:5], "raw": ans})
        print(f"[{k+1}/{len(rows)}] {r['id'][:40]} hit={hit} "
              f"({(time.perf_counter()-t0)/60:.1f} min)", flush=True)
        out = args.out or f"/workspace/hard_results_{args.arm}.json"
        Path(out).write_text(json.dumps({"arm": args.arm, "rows": results,
                                         "file_hit_rate": n_hit / max(1, len(results))},
                                        indent=1), encoding="utf-8")
    print(f"==== {args.arm} (agentic) ====\nfile_hit_rate: {n_hit}/{len(results)}",
          flush=True)


if __name__ == "__main__":
    main()
