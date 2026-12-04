"""myron_teacher.py — the paid tier: agentic teacher + completion helpers.

Extracted verbatim from prod_loop.py (hardening gate phase 2). Candidate
order per user directive 2026-12-01: NVIDIA free endpoint first (nemotron
solving + glm teacher), DeepSeek billed as final fallback. Spend caps and
the 25-min stage box live in teacher_solve.
"""
import json
import os
import re
import subprocess
import sys
import time
import difflib
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leaf_harness as L
import myron_grading as G
from sr_fix import run, REPOS, parse_sr, apply_sr
extract_sr_from_patch = G.extract_sr_from_patch

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# AMD tokenlab free endpoint (verified live 2026-12-01: DeepSeek-V4.1-Flash
# answers, WITH tools) — the free frontier-class agentic teacher.
# NOTE: full chat-completions URL — leaf_run/call_model post to `endpoint`
# directly (a bare base URL 404s — measured).
AMD_URL = (os.environ.get("AMD_BASE_URL",
                          "https://api.tokenlab.amd.com/v1").rstrip('/')
           + "/chat/completions")
AMD_KEY = os.environ.get("AMD_API_KEY", "")
if not AMD_KEY:
    try:
        with open("C:/Users/edogu/rivalnet/.env") as fh:
            for l in fh:
                if l.startswith("AMD_API_KEY"):
                    AMD_KEY = l.split("=", 1)[1].strip()
                    break
    except OSError:
        pass


# doubleword.ai gateway (added 2 Dec, user-provided key in rivalnet/.env):
# same DeepSeek-V4.1-Flash family that solved the 4 validated bugs.
# Verified live 2026-12-02 (content OK at real max_tokens; reasoning_content
# fallback already in teacher_call).
DW_URL = "https://api.doubleword.ai/v1/chat/completions"
DW_KEY = os.environ.get("DOUBLEWORD_API_KEY", "")
if not DW_KEY:
    try:
        with open("C:/Users/edogu/rivalnet/.env") as fh:
            for l in fh:
                if l.startswith("DOUBLEWORD_API_KEY"):
                    DW_KEY = l.split("=", 1)[1].strip()
                    break
    except OSError:
        pass


def teacher_call(prompt: str) -> 'tuple[str, str]':
    """Free/billed teacher chain (user directive): doubleword DeepSeek flash
    first (the 4/4 model), NVIDIA nemotron/glm, AMD DeepSeek, OpenRouter."""
    attempts = [
        (DW_URL, "deepseek-ai/DeepSeek-V4.1-Flash", DW_KEY),
        (L.NVIDIA_URL, "nvidia/nemotron-3.5-super-vl-120b-a12b", L.NV_KEY),
        (L.NVIDIA_URL, "nvidia/nemotron-3.5-lightning-30b-a3b", L.NV_KEY),
        (L.NVIDIA_URL, "z-ai/glm-5.3-flash", L.NV_KEY),
        (AMD_URL, "DeepSeek-V4.1-Flash", AMD_KEY),
        (OPENROUTER_URL, "nvidia/nemotron-3.5-lightning:free", L.OR_KEY),
    ]
    for url, model, key in attempts:
        body = {"model": model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 4096, "temperature": 0.2}
        if url == L.NVIDIA_URL:
            body["chat_template_kwargs"] = {"enable_thinking": False}
        elif url == OPENROUTER_URL:
            # measured: doubleword 400s on the `reasoning` parameter —
            # scope it to OpenRouter only
            body["reasoning"] = {"enabled": False}
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        for attempt in range(3):
            try:
                req = urllib.request.Request(
                    url, data=json.dumps(body).encode(), headers=headers)
                with urllib.request.urlopen(req, timeout=600) as r:
                    resp = json.loads(r.read())
                msg = resp["choices"][0]["message"]
                return (msg.get("content") or msg.get("reasoning_content") or ""
                        ).encode("ascii", "replace").decode(), model
            except Exception as exc:
                print(f"    teacher {model.split('/')[-1]} retry {attempt+1}/3 "
                      f"({str(exc)[:60]})", flush=True)
                time.sleep(2 ** attempt * 3)
    return None, "none"


def teacher_solve(bug: str, e: dict, repo: str, pfiles: 'list[str]',
                  f2p: 'list[str]', eye_notes: str, gold: str
                  ) -> 'tuple[bool, str, list, str]':
    """Teacher = a big model working AGENTICALLY through the Leaf loop:
    reads files, edits, runs the tests itself — like Claude Code would.
    No SR-format choke-point. Models tried in order, first that works."""
    candidates = [
        # agentic teacher line (user directive 3 Dec): DOUBLEWORD FIRST —
        # dw: DeepSeek V4.1-Flash + GLM-5.3-Flash (the user's own inference
        # provider, verified through the 4141 proxy same day)
        ("deepseek-ai/DeepSeek-V4.1-Flash", DW_URL, DW_KEY),
        ("zai-org/GLM-5.3-Flash", DW_URL, DW_KEY),
        ("DeepSeek-V4.1-Flash", AMD_URL, AMD_KEY),
        ("nvidia/nemotron-3.5-super-vl-120b-a12b", L.NVIDIA_URL, L.NV_KEY),
        ("nvidia/nemotron-3.5-lightning-30b-a3b", L.NVIDIA_URL, L.NV_KEY),
        ("deepseek/deepseek-v4.1-flash-1017", OPENROUTER_URL, L.OR_KEY),
    ]
    SPEND_CAP = float(os.environ.get("TEACHER_CAP", "3.00"))
    # spend = BILLED endpoints only; doubleword pricing unknown at write
    # time — add its per-M rates here if/when it bills.
    PRICE = {"deepseek": (0.02, 0.20)}
    spend = 0.0
    stage_deadline = time.monotonic() + 1500   # hard 25-min box for ALL teacher work
    targets = [t for t in f2p
               if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    vpy = L.venv_py(bug)
    tb = ""
    if targets:
        argsfile = os.path.join(repo, "_f2p.txt")
        open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
        p = subprocess.run(
            f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider '
            f'@{argsfile} --tb=short',
            cwd=repo, capture_output=True, text=True, shell=True, timeout=900,
            encoding="utf-8", errors="replace")
        tb = ((p.stdout or "") + (p.stderr or ""))[-1000:]

    instruction = (
        f"Repository root: {repo} — bash starts there (Windows, Git Bash; "
        "do NOT cd to /home/user or /testbed).\n"
        f"Issue:\n{e['problem_statement'][:4000]}\n\n"
        f"These tests currently FAIL and must pass:\n"
        + "\n".join((f2p or [])[:20]) + "\n\n"
        f"Current test output:\n{tb}\n\n"
        f"Small-model attempts already failed — do it properly:\n"
        f"{eye_notes[:500]}\n\n"
        f"Run tests with: {vpy} -m pytest <test-file> -q\n"
        "Read the relevant code, make the minimal focused edit, run the "
        "tests until they pass.")

    prev_cap = L.MAX_TOTAL_TIME_SEC
    L.MAX_TOTAL_TIME_SEC = 700    # 12 min per round; 2 rounds fit the 25-min box
    for model, url, key in candidates:
        if time.monotonic() > stage_deadline:
            print("    teacher stage time-box hit — flagging bug", flush=True)
            break
        run("git checkout -- . && git clean -fd", repo, 60)
        run(f'git apply "{gold}"', repo, 120)
        for rnd in (1, 2):
            if spend >= SPEND_CAP:
                print(f"    SPEND CAP ${SPEND_CAP:.2f} hit — skipping to free",
                      flush=True)
                break
            try:
                r = L.leaf_run(repo, instruction, model, url, key,
                               log_prefix=(f"[teacher|{model.split('/')[-1][:12]}"
                                           f"|r{rnd}] "),
                               hint_files=pfiles, max_nudges=5)
            except Exception as exc:
                print(f"    teacher {model} crashed: {str(exc)[:100]}", flush=True)
                break
            pin, pout = r.get("prompt_tokens", 0), r.get("completion_tokens", 0)
            # ONLY billed endpoints count spend — AMD/NVIDIA are free
            # (measured: the "deepseek" substring matched AMD's free
            # DeepSeek and inflated the ledger)
            if url == OPENROUTER_URL:
                for fam, (pi, po) in PRICE.items():
                    if fam in model:
                        spend += pin / 1e6 * pi + pout / 1e6 * po
            print(f"    teacher spend so far: ${spend:.4f}", flush=True)
            solved, g = L.grade(bug, f2p)
            if solved:
                L.MAX_TOTAL_TIME_SEC = prev_cap
                patch = L.get_patch(repo)
                blocks = [(o, n) for o, n in extract_sr_from_patch(patch)]
                return True, f"teacher-agent-solved ({model})", blocks, \
                    r.get("final_message", "")
            if rnd == 1:
                print(f"    teacher {model} round1 exit={r['exit_reason']} "
                      f"steps={r['n_steps']} — resuming from partial progress",
                      flush=True)
                # round 2 resumes on the SAME tree: partial edits persist
                continue
        print(f"    teacher {model} failed both rounds — next candidate",
              flush=True)
    L.MAX_TOTAL_TIME_SEC = prev_cap
    return False, "teacher-agent-failed", [], ""


def eye_call(prompt: str, model: str) -> str:
    """Plain text completion against local Ollama (no tools, 2 retries).
    Drift guards: end-of-context language rule + CJK tripwire (research #4)."""
    body = {"model": model,
            "messages": [{"role": "user",
                          "content": prompt + "\n\nReply in English."}],
            "max_tokens": 2500, "temperature": 0.2}
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                L.OLLAMA_URL, data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=600) as r:
                resp = json.loads(r.read())
            msg = resp["choices"][0]["message"]
            out = (msg.get("content") or ""
                   ).encode("ascii", "replace").decode()
            if re.search(r"[一-鿿぀-ヿ가-힯]", out):
                print(f"    eye {model}: CJK drift detected, retrying",
                      flush=True)
                continue
            return out
        except Exception as exc:
            print(f"    eye {model} retry {attempt+1}/3 ({str(exc)[:60]})",
                  flush=True)
            time.sleep(2 ** attempt * 2)
    return ""


def sr_reflect(blocks: 'list[tuple[str, str]]', repo: str,
               pfiles: 'list[str]') -> str:
    """Drift research #1 (aider loop): on match failure, return the closest
    real lines per block so the model can correct its copy."""
    import difflib
    report = []
    for f, _r in blocks[:2]:
        best, best_score = "", 0.0
        for hf in pfiles[:3]:
            fp = os.path.join(repo, hf)
            if not os.path.isfile(fp):
                continue
            src = open(fp, encoding="utf-8", errors="replace").read()
            lines = src.splitlines()
            window = f.splitlines()
            for i in range(0, max(1, len(lines) - len(window) + 1)):
                chunk = "\n".join(lines[i:i + len(window)])
                sc = difflib.SequenceMatcher(None, f, chunk).ratio()
                if sc > best_score:
                    best_score, best = sc, chunk
        report.append(f"Your FIND block did not match. Closest real lines "
                      f"(similarity {best_score:.2f}):\n{best}\n"
                      "Copy the file's lines EXACTLY, including whitespace.")
    return "\n\n".join(report)


# family disease rules — extracted once from all solved bugs (pattern_rules.json)
