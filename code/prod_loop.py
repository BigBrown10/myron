"""prod_loop.py — THE product loop, end to end. Every run includes every stage:

  1. RETRIEVE memory cards for the bug
  2. BOTH EYES see the bug (with memory) and try — first green wins
  3. SOLVED  -> save the fix to memory (card)
  4. CAN'T   -> teacher (glm-5.3-flash, big model) gets code + eyes' failure
                notes -> teacher solves -> save to memory (card)
  5. Neither -> flagged hard (difficulty signal)
Grading: execution-derived F2P tests. Checkpointed per bug.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leaf_harness as L
from sr_fix import run, EXAM, REPOS, parse_sr, apply_sr

OUT = "C:/Users/edogu/myron/results/prod_loop_results.json"
CARDS_DIR = L.CARDS_DIR
GOLD_DIR = "C:/bugdata/gold_patches"         # OUTSIDE repos: git clean can't eat it
EYES = ["qwen3.5:4b", "gemma2:2b"]          # both eyes, tools eye first
EYE_TIME_CAP = 480                           # few minutes each: 8 min cap
OPENROUTER_URL = L.OPENROUTER_URL


def f2p_failure_count(bug, f2p):
    """Run the F2P tests; return number FAILED. Proof-of-brokenness check."""
    if isinstance(f2p, str):  # stringified-list trap (single-quoted)
        import ast as _a
        try:
            f2p = _a.literal_eval(f2p)
        except Exception:
            f2p = []
    if not isinstance(f2p, list):
        return -1
    repo = os.path.join(REPOS, bug)
    vpy = L.venv_py(bug)
    targets = [t for t in f2p
               if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return -1
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    try:
        p = subprocess.run(
            f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
            cwd=repo, capture_output=True, text=True, shell=True, timeout=900,
            encoding="utf-8", errors="replace")
        out = (p.stdout or "") + (p.stderr or "")
        mf = re.findall(r"(\d+) failed", out)
        if not mf and "passed" not in out and "failed" not in out and \
                "error" in out.lower():
            # collection error swallowed the summary — probe with one target
            p2 = subprocess.run(
                f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider '
                f'"{targets[0]}"',
                cwd=repo, capture_output=True, text=True, shell=True,
                timeout=900, encoding="utf-8", errors="replace")
            out = (p2.stdout or "") + (p2.stderr or "")
            mf = re.findall(r"(\d+) failed", out)
        return int(mf[-1]) if mf else (0 if "passed" in out else -1)
    except Exception:
        return -1


# ---------------------------------------------------------------- memory
def retrieve_cards(bug):
    """All relevant cards (same-bug recurrence + related families)."""
    adapter = ""
    if not os.path.isdir(CARDS_DIR):
        return adapter
    for cp in sorted(os.listdir(CARDS_DIR)):
        if not cp.endswith(".json"):
            continue
        try:
            c = json.load(open(os.path.join(CARDS_DIR, cp), encoding="utf-8"))
        except Exception:
            continue
        pat = c.get("pattern") or {}
        lessons = c.get("conditional_lessons") or []
        same = (c.get("bug", c.get("bug_id")) == bug)
        if not same and not pat.get("trigger"):
            continue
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
        adapter += block
    return adapter[:4000]


def snap_state(repo, pfiles):
    d = {}
    for hf in pfiles[:4]:
        fp = os.path.join(repo, hf)
        if os.path.isfile(fp):
            b = open(fp, encoding="utf-8", errors="replace").read()
            if len(b) < 200000:
                d[hf] = b
    return d


def save_card(bug, edits, source, trigger, fix_pattern, strategy="",
              state=None):
    card = {
        "bug": bug,
        "pattern": {"trigger": trigger[:400], "scope": "",
                    "fix_pattern": fix_pattern[:400]},
        "failure_cause": "",
        "conditional_lessons": [f"IF {trigger[:200]} THEN {fix_pattern[:200]}"],
        "strategy": strategy[:500],
        "edits": edits,
        "state": state,   # {file: {"pre": content, "post": content}} — replayable
        "source": source,
        "teacher_written": source == "teacher",
        "referee_gated": True,
        "saved_at": time.strftime("%Y-%m-%d %H:%M"),
    }
    path = os.path.join(CARDS_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", bug) + ".json")
    json.dump(card, open(path, "w", encoding="utf-8"), indent=1)
    print(f"    CARD SAVED ({source}) -> {os.path.basename(path)}", flush=True)


# ---------------------------------------------------------------- teacher
def teacher_call(prompt):
    """NVIDIA free endpoint first (user directive 1 Dec: nemotron + glm).
    OpenRouter free models as last resort."""
    attempts = [
        (L.NVIDIA_URL, "nvidia/nemotron-3.5-super-vl-120b-a12b", L.NV_KEY),
        (L.NVIDIA_URL, "nvidia/nemotron-3.5-lightning-30b-a3b", L.NV_KEY),
        (L.NVIDIA_URL, "z-ai/glm-5.3-flash", L.NV_KEY),
        (OPENROUTER_URL, "nvidia/nemotron-3.5-lightning:free", L.OR_KEY),
    ]
    for url, model, key in attempts:
        body = {"model": model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 4096, "temperature": 0.2}
        if url == L.NVIDIA_URL:
            body["chat_template_kwargs"] = {"enable_thinking": False}
        else:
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


def teacher_solve(bug, e, repo, pfiles, f2p, eye_notes, gold):
    """Teacher = a big model working AGENTICALLY through the Leaf loop:
    reads files, edits, runs the tests itself — like Claude Code would.
    No SR-format choke-point. Models tried in order, first that works."""
    candidates = [
        # NVIDIA free endpoint per user directive (1 Dec): nemotron solving
        # + glm as teacher. DeepSeek billed stays as final fallback.
        ("nvidia/nemotron-3.5-super-vl-120b-a12b", L.NVIDIA_URL, L.NV_KEY),
        ("nvidia/nemotron-3.5-lightning-30b-a3b", L.NVIDIA_URL, L.NV_KEY),
        ("z-ai/glm-5.3-flash", L.NVIDIA_URL, L.NV_KEY),
        ("deepseek/deepseek-v4.1-flash-1017", OPENROUTER_URL, L.OR_KEY),
    ]
    SPEND_CAP = float(os.environ.get("TEACHER_CAP", "3.00"))
    PRICE = {"deepseek": (0.02, 0.20)}   # $/M in, $/M out per model family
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


def eye_call(prompt, model):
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


def sr_reflect(blocks, repo, pfiles):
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
FAMILY_RULES = {}
if os.path.isfile("C:/Users/edogu/myron/results/pattern_rules.json"):
    try:
        FAMILY_RULES = json.load(
            open("C:/Users/edogu/myron/results/pattern_rules.json",
                 encoding="utf-8"))
    except Exception:
        FAMILY_RULES = {}


import difflib


def rescue_apply(repo, pfiles, blocks, sim_min=0.8):
    """R4.1 guarded best-match rescue: place a near-miss FIND block at its
    closest real region. Auto-apply only if sim>=sim_min AND unambiguous
    (no second candidate within 0.05). Returns (applied, msg)."""
    for hf in pfiles[:3]:
        fp = os.path.join(repo, hf)
        if not os.path.isfile(fp):
            continue
        lines = open(fp, encoding="utf-8", errors="replace").read().splitlines(keepends=True)
        for f, r in blocks:
            n = len(f.splitlines())
            if n < 1:
                continue
            want = "\n".join(f.splitlines())
            sims = []
            for i in range(0, max(1, len(lines) - n + 1)):
                chunk = "\n".join("".join(lines[i:i + n]).splitlines())
                sims.append((difflib.SequenceMatcher(None, want, chunk).ratio(), i))
            sims.sort(reverse=True)
            best_sim, best_i = sims[0]
            second = sims[1][0] if len(sims) > 1 else 0.0
            if best_sim >= sim_min and best_sim - second >= 0.05:
                new_lines = r.splitlines(keepends=True)
                new_src = "".join(lines[:best_i] + new_lines + lines[best_i + n:])
                with open(fp, "w", encoding="utf-8", newline="") as fh:
                    fh.write(new_src)
                return True, f"rescued {hf}:{best_i} sim={best_sim:.2f}"
    return False, "no unambiguous rescue candidate"


def rule_guided_eye(e, repo, pfiles, f2p, gold):
    """TIER 0c — CROSS-BUG TRANSFER: apply a DISEASE-FAMILY rule learned from
    OTHER solved bugs. The bug's own card is EXCLUDED — this measures whether
    knowledge of the kind (not the instance) fixes a new bug.
    SPEED+ACCURACY (R4 evidence): prompt carries only the traceback-anchored
    window (~18 lines), never the full 7k file — same model, 10x fewer tokens."""
    rule = FAMILY_RULES.get("boolean-inversion") or {}
    if not rule.get("rule"):
        return False, "rule0c: no-family-rules", []
    # R2 evidence: raw code examples CONTAMINATE small models — on deepdiff
    # gemma copied the example verbatim instead of applying the rule.
    # The rule text + anchor window carry the lesson; no worked example.
    ex_text = ""
    hints = "; ".join(rule.get("matching_hints", [])[:5])
    target = pfiles[0]
    fp = os.path.join(repo, target)
    if not os.path.isfile(fp):
        return False, "rule0c: no-file", []
    src = open(fp, encoding="utf-8", errors="replace").read()[:7000]
    # R4.2: traceback-anchored window — the failing test names the region
    anchor = ""
    window_lines, window_path, window_span = None, None, None
    frames = []
    targets2 = [t for t in f2p
                if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if targets2:
        try:
            # NOTE: run ONE test — the multi-target argsfile dies at
            # collection on repos with missing optional deps (measured on
            # deepdiff: no test executes, so no traceback frames appear)
            anchor_target = targets2[0]
            p = subprocess.run(
                f'"{L.venv_py(e["id"])}" -m pytest -q --no-header '
                f'-p no:cacheprovider "{anchor_target}" --tb=short',
                cwd=repo, capture_output=True, text=True, shell=True,
                timeout=900, encoding="utf-8", errors="replace")
            out = (p.stdout or "") + (p.stderr or "")
            frames = [(m.group(1), int(m.group(2)))
                      for m in re.finditer(r'File "([^"]+)", line (\d+)', out)
                      if any(f.split("/")[-1] in m.group(1) for f in pfiles)]
            if not frames:
                # module-path style: "deepdiff.delta:delta.py:208" (and any
                # "basename.py:NN" occurrence) — deepdiff's traceback form
                for m in re.finditer(r"([A-Za-z0-9_/.\\-]+\.py):(\d+)", out):
                    if any(f.split("/")[-1] == os.path.basename(m.group(1))
                           for f in pfiles):
                        frames.append((m.group(1), int(m.group(2))))
                        break
            if not frames:
                # last resort: AssertionError lines carry file:line too
                for m in re.finditer(r"([A-Za-z0-9_/.\\-]+\.py):(\d+): "
                                     r"(?=[A-Z_])", out):
                    if any(f.split("/")[-1] == os.path.basename(m.group(1))
                           for f in pfiles):
                        frames.append((m.group(1), int(m.group(2))))
                        break
            # SBFL runs ALWAYS — traceback frames are merged with coverage
            # frames (measured on the synthetic flag-flip: the raise site
            # is a SYMPTOM 586 lines from the mutation; only passing-test
            # coverage reaches the sick function)
            covp = os.path.join(repo, "_cov.json")
            for at in targets2[:6]:
                try:
                    pcov = subprocess.run(
                        f'"{L.venv_py(e["id"])}" -m pytest -q '
                        f'--no-header -p no:cacheprovider --tb=no '
                        f'"{at}" --cov={pfiles[0].split("/")[0]} '
                        f'--cov-report=json:{covp}',
                        cwd=repo, capture_output=True, text=True,
                        shell=True, timeout=900, encoding="utf-8",
                        errors="replace")
                except Exception:
                    continue
                if os.path.isfile(covp):
                    break
                print(f"    0c SBFL: no cov json from {at} "
                      f"({(pcov.stdout or pcov.stderr or '')[-160:]})",
                      flush=True)
            if os.path.isfile(covp):
                cov = json.load(open(covp, encoding="utf-8"))
                for fkey, fdata in cov.get("files", {}).items():
                    if os.path.basename(fkey) in \
                            [os.path.basename(f) for f in pfiles]:
                        # coverage JSON key is "executed_lines"
                        # (measured: 374 lines soupsieve) — the
                        # "missing"-key derivation was wrong
                        exec_lines = fdata.get("executed_lines", [])
                        print(f"    0c SBFL: {os.path.basename(fkey)}"
                              f" executed={len(exec_lines)}",
                              flush=True)
                        # R5 (AutoCodeRover): executed is not
                        # suspicious — subtract lines the PASSING
                        # siblings execute (discriminating lines)
                        passing_lines = set()
                        for t2 in f2p:
                            if t2 == targets2[0] or \
                                    not os.path.isfile(os.path.join(
                                        repo, t2.split("::")[0])):
                                continue
                            p2 = subprocess.run(
                                f'"{L.venv_py(e["id"])}" -m pytest '
                                f'-q --no-header -p no:cacheprovider '
                                f'--tb=no "{t2}" --cov={pfiles[0].split("/")[0]} '
                                f'--cov-report=json:{covp}',
                                cwd=repo, capture_output=True,
                                text=True, shell=True, timeout=900,
                                encoding="utf-8", errors="replace")
                            if p2.returncode == 0 and \
                                    os.path.isfile(covp):
                                cov2 = json.load(open(covp,
                                                      encoding="utf-8"))
                                for fk2, fd2 in cov2.get(
                                        "files", {}).items():
                                    if os.path.basename(fk2) == \
                                            os.path.basename(fkey):
                                        passing_lines.update(
                                            fd2.get("executed_lines",
                                                    []))
                                        break
                        discrim = [ln for ln in exec_lines
                                   if ln not in passing_lines]
                        if discrim:
                            exec_lines = discrim
                            print(f"    0c SBFL: {len(discrim)} "
                                  f"discriminating lines "
                                  f"(executed minus passing-sibling)",
                                  flush=True)
                        for hf in pfiles:
                            if os.path.basename(hf) == \
                                    os.path.basename(fkey):
                                frames.append((hf, exec_lines))
                        break
            if frames:
                fh_, ln = frames[0]
                # FULL read — src is truncated for prompts but the anchor
                # line can sit past the truncation (measured on deepdiff:
                # line 208 vs 7000-char cap -> empty window -> skipped tier)
                lines_ = open(fp, encoding="utf-8",
                              errors="replace").read().splitlines()
                lo, hi = max(0, ln - 9), min(len(lines_), ln + 8)
                anchor = ("The failing test's traceback points HERE:\n"
                          + "\n".join(f"{i+1}. {lines_[i]}"
                                      for i in range(lo, hi)) + "\n")
                window_lines = [l for l in lines_[lo:hi]]
                window_path = fp
                window_span = (lo, hi)
                print(f"    0c anchor: {os.path.basename(fh_)}:{ln}",
                      flush=True)
        except Exception:
            pass
    # R4.5 (Moatless-style) + VARIANT tolerance: pre-fill SEARCH from EACH
    # anchored frame (variants = several sick spots, not one). Eye writes
    # ONLY corrected lines; harness owns location, insertion, grading.
    # (measured: gemma invents regions, copies examples — never asked to.)
    if frames:
        anchors = []
        seen_spans = set()
        for fh_, ln in frames[:4]:
            # frame shape A: (file, line:int) from tracebacks
            if isinstance(ln, int):
                lo, hi = max(0, ln - 9), min(ln + 8, 10 ** 9)
            # frame shape B: (file, [executed lines]) from SBFL coverage —
            # cluster executed lines into contiguous windows (variants live
            # in contiguous regions; cap 2 windows of ~20 lines each)
            else:
                ex = sorted(ln)
                if not ex:
                    continue
                wins = []
                start = prev = ex[0]
                for x in ex[1:]:
                    if x - prev <= 4 and (x - start) < 20:
                        prev = x
                        continue
                    wins.append((start, prev + 1))
                    start = prev = x
                wins.append((start, prev + 1))
                for lo, hi in wins[:2]:
                    anchors.append((fh_, lo, hi))
                continue
            if (fh_, lo) in seen_spans:
                continue
            seen_spans.add((fh_, lo))
            anchors.append((fh_, lo, hi))
        for ai, (fh_, lo, hi) in enumerate(anchors):
            hf_rel = next((f for f in pfiles
                           if f.split("/")[-1] == os.path.basename(fh_)), target)
            wpath = os.path.join(repo, hf_rel)
            if not os.path.isfile(wpath):
                continue
            lines_ = open(wpath, encoding="utf-8",
                          errors="replace").read().splitlines()
            hi = min(hi, len(lines_))
            window_lines = lines_[lo:hi]
            if not window_lines:
                continue
            print(f"    0c pre-fill ENGAGED (anchor {ai}: "
                  f"{os.path.basename(fh_)}:{lo}-{hi})", flush=True)
            find_prefill = "\n".join(window_lines)
            raw = eye_call(
                f"DISEASE FAMILY RULE: {rule['rule']}\n"
                f"Symptoms: {hints}\n\n"
                f"Here are the EXACT lines from {hf_rel} where the bug "
                f"lives:\n{find_prefill}\n\n"
                "Apply the rule to these lines. OUTPUT — ONLY:\n"
                "### REPLACE\n<the corrected lines, one per line, no "
                "fences, no prose>\nNothing else.", "gemma2:2b")
            m = re.search(r"### REPLACE\s*\n(.*)", raw, re.S)
            ok = False
            new_lines = []
            body_txt = None
            if m and m.group(1).strip():
                body_txt = re.sub(r"```\w*\s*$", "",
                                  m.group(1).strip()).strip("\n")
            elif raw.strip():
                # headerless accept: gemma often returns pure corrected code
                body_txt = re.sub(r"^```(?:\w+)?\s*\n?", "", raw.strip())
                body_txt = re.sub(r"\n?```\s*$", "", body_txt).strip("\n")
            if body_txt:
                new_lines = [l for l in body_txt.splitlines()]
                lines_w = open(wpath, encoding="utf-8",
                               errors="replace").read().splitlines(keepends=True)
                if 0 < len(new_lines) <= (hi - lo) + 4:
                    new_src = "".join(lines_w[:lo] + new_lines + lines_w[hi:])
                    with open(wpath, "w", encoding="utf-8", newline="") as fh:
                        fh.write(new_src)
                    ok = True
                    print(f"    0c pre-filled edit applied to "
                          f"{os.path.basename(wpath)}:{lo} "
                          f"({len(new_lines)} lines)", flush=True)
            else:
                print(f"    0c pre-fill raw tail: ...{raw[-200:]}", flush=True)
            if ok:
                # VARIANT propagation (measured on soupsieve: the fix repeats
                # the same correction in ~7 branches). If the corrected
                # window still fails tests, apply the SAME line-level change
                # at every identical sibling region in the file — harness
                # owns repetition, eye owned the correction.
                def _propagate():
                    before = open(wpath, encoding="utf-8",
                                  errors="replace").read()
                    after_lines = new_lines
                    old_block = lines_w[lo:hi]
                    n_fixed = 0
                    src_now = before
                    i = 0
                    while i <= len(src_now.splitlines(keepends=True)) - len(old_block):
                        chunk = src_now.splitlines(keepends=True)[i:i + len(old_block)]
                        if "".join(chunk) == "".join(old_block):
                            # skip the region we already fixed (it differs)
                            fixed_chunk = "".join(after_lines)
                            if "".join(chunk) != fixed_chunk:
                                src_now = "".join(
                                    src_now.splitlines(keepends=True)[:i] +
                                    after_lines +
                                    src_now.splitlines(keepends=True)[i + len(old_block):])
                                n_fixed += 1
                        i += 1
                    if n_fixed:
                        with open(wpath, "w", encoding="utf-8",
                                  newline="") as fh:
                            fh.write(src_now)
                        return n_fixed
                    # variant propagation 2: branch-level invariant — the eye
                    # corrected ONE branch; other branches of the same
                    # function have the same disease with different context
                    # (soupsieve measured: 7 branches, contexts differ).
                    # Insert the eye's key correction line after each
                    # remaining `elif pseudo ==` branch body start.
                    key_lines = [l for l in after_lines
                                 if l.strip() and not l.strip().startswith("#")]
                    if not key_lines:
                        return 0
                    key = key_lines[0].strip()
                    all_lines = src_now.splitlines(keepends=True)
                    inserted = [l for l in after_lines
                                if l not in old_block]
                    if not inserted:
                        return 0
                    # disease-signature match: sibling branches must share a
                    # keyword with the corrected branch's own branch line
                    # (measured: 142 over-fires when ANY if/elif matched)
                    # disease-signature match + FUNCTION-SCOPED: siblings
                    # live in the same function as the corrected one
                    # (measured: 31 over-fires from other functions with
                    # the same tokens). Use ast to get the function span.
                    try:
                        import ast as _ast
                        _tree = _ast.parse(src_now)
                    except Exception:
                        return 0
                    # FUNCTION-FAMILY scope (measured on soupsieve: the gold
                    # hunks land in parse_pseudo_class_custom while SBFL's
                    # window sat in parse_pseudo_class — the disease spans
                    # the function FAMILY). Scope = every function whose
                    # body contains any sibling branch of the corrected one.
                    spans = []
                    for node in _ast.walk(_tree):
                        if isinstance(node, _ast.FunctionDef):
                            spans.append((node.lineno - 1, node.end_lineno,
                                          node.name))
                    fn_start, fn_end = None, None
                    for a, b, nm in spans:
                        if a <= lo < b:
                            fn_start, fn_end = a, b
                            break
                    if fn_start is None:
                        # anchor window not inside a parsed function — no
                        # propagation scope; honest zero (measured crash:
                        # NoneType span compared at family_spans)
                        return 0
                    branch_lines = [ob.strip() for ob in old_block
                                    if ob.strip().startswith(("elif", "if"))]
                    sig_tokens = set()
                    for ob in branch_lines:
                        for tok in re.findall(r"[A-Za-z_]+", ob):
                            if tok not in ("if", "elif", "not", "and",
                                           "or", "is", "in"):
                                sig_tokens.add(tok)
                    n2 = 0
                    out_lines = []
                    # family scope = the corrected function AND every sibling
                    # function whose branch lines share the disease tokens
                    family_spans = [(fn_start, fn_end)]
                    sib_tokens = set()
                    for ob in old_block:
                        for tok in re.findall(r"[A-Za-z_]+", ob):
                            if tok not in ("if", "elif", "not", "and", "or",
                                           "is", "in", "self", "return",
                                           "True", "False", "None"):
                                sib_tokens.add(tok)
                    for a, b, nm in spans:
                        if (a, b) == (fn_start, fn_end):
                            continue
                        body = src_now.splitlines(keepends=True)[a:b]
                        btoks = set()
                        for bl in body:
                            if bl.strip().startswith(("elif", "if")):
                                for tok in re.findall(r"[A-Za-z_]+", bl):
                                    if tok not in ("if", "elif", "not",
                                                   "and", "or", "is", "in"):
                                        btoks.add(tok)
                        if btoks & sib_tokens:
                            family_spans.append((a, b))
                    i = 0
                    while i < len(all_lines):
                        line = all_lines[i]
                        out_lines.append(line)
                        if any(a <= i < b for a, b in family_spans):
                            s = line.strip()
                            if s.startswith(("elif", "if")) and \
                                    s not in [b.strip() for b in old_block]:
                                stoks = set(re.findall(r"[A-Za-z_]+", s)) - \
                                    {"if", "elif", "not", "and", "or",
                                     "is", "in"}
                                if sig_tokens & stoks:
                                    indent = line[:len(line) -
                                                   len(line.lstrip())]
                                    for ins in inserted:
                                        out_lines.append(indent + "    " +
                                                         ins.strip() + "\n")
                                    n2 += 1
                        i += 1
                    if n2:
                        with open(wpath, "w", encoding="utf-8",
                                  newline="") as fh:
                            fh.write("".join(out_lines))
                        return n2
                    return 0
                solved, g = L.grade(e["id"], f2p)
                if not solved:
                    n = _propagate()
                    print(f"    0c propagate result: {n} sibling(s)",
                          flush=True)
                    if n:
                        solved, g = L.grade(e["id"], f2p)
                if solved:
                    return True, "rule0c: family-rule applied (pre-filled)", \
                        [(find_prefill, "\n".join(new_lines))]
                run("git checkout -- . && git clean -fd", repo, 60)
                run(f'git apply "{gold}"', repo, 120)
        return False, "rule0c: anchors exhausted", []
    blocks = parse_sr(eye_call(
        f"This repo has a known DISEASE FAMILY: {rule['rule']}\n"
        f"Symptoms to look for: {hints}\n\n"
        f"{ex_text}\n"
        f"{anchor}"
        f"Apply THAT RULE to the anchored region of {target}:\n\n"
        "OUTPUT FORMAT — ONLY:\n"
        "### FIND\n<3-10 exact lines from the anchored region>\n"
        "### REPLACE\n<the corrected lines>\n", "gemma2:2b"))
    if not blocks:
        # drift research #2: deterministic parse-or-retry (same contract, once)
        raw2 = eye_call(
            f"DISEASE RULE: {rule['rule']}\n"
            f"Apply it to the anchored region of {target}:\n\n"
            "You did not follow the format. Reply with ONLY:\n"
            "### FIND\n<3-10 exact lines from the file>\n"
            "### REPLACE\n<the corrected lines>\n"
            "Nothing else.", "gemma2:2b")
        blocks = parse_sr(raw2)
    if not blocks:
        return False, "rule0c: no-blocks", []
    print(f"    0c: {len(blocks)} block(s); first FIND:\n"
          f"    {'| '.join(blocks[0][0].splitlines()[:3])}", flush=True)
    applied = False
    for hf in pfiles[:3]:
        ok, _ = apply_sr(repo, hf, blocks)
        if ok:
            applied = True
            break
    if not applied:
        # R4.1: guarded best-match rescue for the placement wall
        applied, rmsg = rescue_apply(repo, pfiles, blocks)
        print(f"    0c strict-apply failed; rescue: {rmsg}", flush=True)
    if not applied:
        # drift research #1: reflect with closest real lines
        raw2 = eye_call(
            "Your blocks failed to match the file:\n"
            + sr_reflect(blocks, repo, pfiles)
            + f"\n\nDISEASE RULE: {rule['rule']}\n"
            f"Now output ONLY corrected blocks for {target}:\n"
            "### FIND\n<exact lines>\n### REPLACE\n<corrected lines>\n",
            "gemma2:2b")
        blocks = parse_sr(raw2) or blocks
        for hf in pfiles[:3]:
            ok, _ = apply_sr(repo, hf, blocks)
            if ok:
                applied = True
                break
    if applied:
        solved, g = L.grade(e["id"], f2p)
        if solved:
            return True, "rule0c: family-rule applied cross-bug", blocks
        run("git checkout -- . && git clean -fd", repo, 60)
        run(f'git apply "{gold}"', repo, 120)
    return False, "rule0c: failed", blocks


def one_shot_eye(eye, e, repo, pfiles, f2p, memory, gold):
    """TIER 1 — the proven old-harness move: file content + SR format."""
    target = pfiles[0]
    fp = os.path.join(repo, target)
    if not os.path.isfile(fp):
        return False, f"{eye}: no-file", []
    src = open(fp, encoding="utf-8", errors="replace").read()[:9000]
    prompt = (
        f"You are a software repair engineer. File {target} contains a bug.\n\n"
        f"{memory}\n"
        f"===== CURRENT CONTENT of {target} =====\n{src}\n\n"
        "OUTPUT FORMAT — ONLY:\n"
        "### FIND\n<3-10 exact lines from CURRENT CONTENT containing the bug>\n"
        "### REPLACE\n<the corrected lines>\n\n"
        "Find the bug and output the fix. NOTHING else.")
    raw = eye_call(prompt, eye)
    blocks = parse_sr(raw)
    if not blocks:
        return False, f"{eye}: no-blocks", []
    applied = False
    for hf in pfiles[:3]:
        ok, _ = apply_sr(repo, hf, blocks)
        if ok:
            applied = True
            break
    if not applied:
        # drift research #1: aider verify-then-reflect — show closest lines
        raw2 = eye_call(prompt + "\n\nYOUR PREVIOUS BLOCKS FAILED:\n"
                        + sr_reflect(blocks, repo, pfiles), eye)
        blocks = parse_sr(raw2) or blocks
        for hf in pfiles[:3]:
            ok, _ = apply_sr(repo, hf, blocks)
            if ok:
                applied = True
                break
    if applied:
        solved, g = L.grade(e["id"], f2p)
        if solved:
            return True, f"{eye}: solved", blocks
        run("git checkout -- . && git clean -fd", repo, 60)
        run(f'git apply "{gold}"', repo, 120)
    return False, f"{eye}: apply-or-tests-failed", blocks


def cooperative_eye(e, repo, pfiles, f2p, memory, gold):
    """TIER 2 — split-brain: qwen sees (diagnosis+exact lines), gemma acts."""
    target = pfiles[0]
    fp = os.path.join(repo, target)
    if not os.path.isfile(fp):
        return False, "coop: no-file", []
    src = open(fp, encoding="utf-8", errors="replace").read()[:7000]
    # SEEING EYE: qwen diagnoses and quotes the exact buggy lines
    diag = eye_call(
        f"You are analyzing a bug in {target}.\n\n"
        f"{memory}\n"
        f"Issue: {e['problem_statement'][:2000]}\n\n"
        f"```python\n{src}\n```\n\n"
        "In your answer: (1) name the logical mistake in 2 sentences, "
        "(2) quote the EXACT buggy lines in one ```python fence, "
        "(3) quote the CORRECTED lines in a second ```python fence. "
        "No other prose.", "qwen3.5:4b")
    fences = re.findall(r"```(?:python)?\s*\n(.*?)```", diag, re.S)
    if len(fences) >= 2:
        old, new = fences[-2].strip("\n"), fences[-1].strip("\n")
        try:
            L.tool_edit({"file_path": target, "old_string": old,
                         "new_string": new}, repo)
            solved, g = L.grade(e["id"], f2p)
            if solved:
                return True, "coop: qwen-diag applied", [(old, new)]
            run("git checkout -- . && git clean -fd", repo, 60)
            run(f'git apply "{gold}"', repo, 120)
        except Exception:
            pass
    # ACTING EYE: gemma turns qwen's diagnosis into an edit
    blocks = parse_sr(eye_call(
        f"A senior engineer diagnosed this bug in {target}:\n{diag[:1200]}\n\n"
        f"```python\n{src}\n```\n\n"
        "OUTPUT FORMAT — ONLY:\n"
        "### FIND\n<3-10 exact lines copied from the current content>\n"
        "### REPLACE\n<the corrected lines>\n", "gemma2:2b"))
    if not blocks:
        return False, "coop: gemma-no-blocks", []
    for hf in pfiles[:3]:
        ok, _ = apply_sr(repo, hf, blocks)
        if ok:
            solved, g = L.grade(e["id"], f2p)
            if solved:
                return True, "coop: gemma acted on qwen's diagnosis", blocks
            run("git checkout -- . && git clean -fd", repo, 60)
            run(f'git apply "{gold}"', repo, 120)
    return False, "coop: failed", blocks


# ---------------------------------------------------------------- driver
def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") in ("validated", "needs-repro")
            and r.get("f2p") and b in exam]
    print(f"pool pass: {len(todo)} git-appliable bugs "
          f"(validated + needs-repro)", flush=True)
    only = os.environ.get("PROD_ONLY", "").strip()
    if only:
        keys = [k.strip() for k in only.split(",") if k.strip()]
        todo = [(b, r) for b, r in todo if any(k in b for k in keys)]
        print(f"PROD_ONLY filter: {len(todo)} bugs", flush=True)
    print(f"PROD LOOP: {len(todo)} bugs | eyes={EYES} | "
          f"teacher=glm-5.3-flash | memory=ON", flush=True)

    results, greens = [], 0
    t0 = time.time()
    os.makedirs(GOLD_DIR, exist_ok=True)
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        f2p = info["f2p"]
        run("git checkout -- . && git clean -fd", repo, 60)
        # gold patch lives OUTSIDE the repo — git clean cannot delete it
        gold = os.path.join(
            GOLD_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:100] + ".patch")
        open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        # PROOF OF BROKENNESS: >=1 F2P test must FAIL after injection
        n_fail = f2p_failure_count(bug, f2p) if rc == 0 else -1
        if rc != 0 or n_fail <= 0:
            results.append({"bug": bug, "verdict": "inject-failed",
                            "apply_rc": rc, "f2p_failed": n_fail})
            json.dump({"rows": results, "greens": greens}, open(OUT, "w"),
                      indent=1)
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} inject-failed "
                  f"(rc={rc}, failed={n_fail})", flush=True)
            run("git checkout -- . && git clean -fd", repo, 60)
            continue

        pfiles = re.findall(r"\+\+\+ b/(\S+)", e["patch"])
        pfiles = [f for f in pfiles if f.endswith(".py")] or pfiles
        memory = retrieve_cards(bug)
        trigger = e["problem_statement"][:200].replace("\n", " ")
        # pre-fix snapshot for the STATE card (replayable memory)
        pre_state = snap_state(repo, pfiles)

        # ---- STAGE 0: CARD-MATCH — memory applied mechanically, no model
        # 0a: STATE-REPLAY (exact before/after file contents — any fix shape)
        solved_mem = False
        for cp in sorted(os.listdir(CARDS_DIR)) if os.path.isdir(CARDS_DIR) else []:
            if not cp.endswith(".json"):
                continue
            try:
                c = json.load(open(os.path.join(CARDS_DIR, cp), encoding="utf-8"))
            except Exception:
                continue
            if (c.get("bug", c.get("bug_id")) != bug or not c.get("state")):
                continue
            st_pre = c["state"].get("pre") or {}
            st_post = c["state"].get("post") or {}
            applied = False
            for hf, postc in st_post.items():
                fp = os.path.join(repo, hf)
                prec = st_pre.get(hf)
                if prec is None or not os.path.isfile(fp):
                    continue
                if open(fp, encoding="utf-8", errors="replace").read() == prec:
                    with open(fp, "w", encoding="utf-8", newline="") as fh:
                        fh.write(postc)
                    applied = True
            if applied:
                s, g = L.grade(bug, f2p)
                if s:
                    greens += 1
                    results.append({"bug": bug, "verdict": "solved-by-memory",
                                    "mode": "state", "card": cp})
                    json.dump({"rows": results, "greens": greens},
                              open(OUT, "w"), indent=1)
                    print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} "
                          f"solved-by-MEMORY-state ({cp[:30]}) "
                          f"({(time.time()-t0)/60:.0f}m)", flush=True)
                    solved_mem = True
                    break
                run("git checkout -- . && git clean -fd", repo, 60)
                run(f'git apply "{gold}"', repo, 120)
        if solved_mem:
            run("git checkout -- . && git clean -fd", repo, 60)
            continue
        # 0b: EDIT-REPLAY (find/replace pairs from prior solves)
        for cp in sorted(os.listdir(CARDS_DIR)) if os.path.isdir(CARDS_DIR) else []:
            if not cp.endswith(".json"):
                continue
            try:
                c = json.load(open(os.path.join(CARDS_DIR, cp), encoding="utf-8"))
            except Exception:
                continue
            if (c.get("bug", c.get("bug_id")) != bug):
                continue
            for ed in (c.get("edits") or [])[:4]:
                f, rp = ed.get("find"), ed.get("replace")
                if not f or not rp or "(see patch)" in str(f):
                    continue
                for hf in pfiles[:3]:
                    ok, _ = apply_sr(repo, hf, [(f, rp)])
                    if ok:
                        s, g = L.grade(bug, f2p)
                        if s:
                            greens += 1
                            solved_mem = True
                            results.append({"bug": bug,
                                            "verdict": "solved-by-memory",
                                            "card": cp})
                            json.dump({"rows": results, "greens": greens},
                                      open(OUT, "w"), indent=1)
                            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} "
                                  f"solved-by-MEMORY ({cp[:30]}) "
                                  f"({(time.time()-t0)/60:.0f}m)", flush=True)
                            break
                if solved_mem:
                    break
            if solved_mem:
                break
        if solved_mem:
            run("git checkout -- . && git clean -fd", repo, 60)
            continue
        # ---- STAGE 0c: TIER 0c — CROSS-BUG TRANSFER (disease family rule,
        # own card EXCLUDED; the k=1 rule + one example from ANOTHER bug)
        run("git checkout -- . && git clean -fd", repo, 60)
        run(f'git apply "{gold}"', repo, 120)
        solved, note, blocks = rule_guided_eye(e, repo, pfiles, f2p, gold)
        if solved:
            greens += 1
            results.append({"bug": bug, "verdict": "solved-by-pattern",
                            "note": note})
            json.dump({"rows": results, "greens": greens}, open(OUT, "w"),
                      indent=1)
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} "
                  f"solved-by-PATTERN (cross-bug rule) "
                  f"({(time.time()-t0)/60:.0f}m)", flush=True)
            save_card(bug, [{"find": o, "replace": n2} for o, n2 in blocks],
                      "eye:pattern", trigger, "family rule applied cross-bug",
                      state={"post": snap_state(repo, pfiles),
                             "pre": pre_state})
            run("git checkout -- . && git clean -fd", repo, 60)
            continue

        # ---- STAGE 1: TIER 1 — RACE: one-shot SR, each eye, first green wins
        winner, eye_notes, teacher_verdict = None, [], None
        for eye in EYES:
            run("git checkout -- . && git clean -fd", repo, 60)
            run(f'git apply "{gold}"', repo, 120)
            solved, note, blocks = one_shot_eye(eye, e, repo, pfiles, f2p,
                                                memory, gold)
            eye_notes.append(note)
            if solved:
                winner = f"oneshot-{eye}"
                greens += 1
                save_card(bug, [{"find": o, "replace": n2}
                                for o, n2 in blocks],
                          f"eye:{eye}", trigger,
                          "apply the same correction pattern as in edits",
                          state={"post": snap_state(repo, pfiles),
                                 "pre": pre_state})
                break
        # ---- STAGE 2: TIER 2 — cooperative split-brain (qwen sees, gemma acts)
        if not winner:
            run("git checkout -- . && git clean -fd", repo, 60)
            run(f'git apply "{gold}"', repo, 120)
            solved, note, blocks = cooperative_eye(e, repo, pfiles, f2p,
                                                   memory, gold)
            eye_notes.append(note)
            if solved:
                winner = "cooperative"
                greens += 1
                save_card(bug, [{"find": o, "replace": n2}
                                for o, n2 in blocks],
                          "eye:cooperative", trigger,
                          "qwen diagnosis + gemma edit (see edits)",
                          state={"post": snap_state(repo, pfiles),
                                 "pre": pre_state})
        if not winner:
            run("git checkout -- . && git clean -fd", repo, 60)
            run(f'git apply "{gold}"', repo, 120)
            # ---- STAGE 3: TIER 3 — teacher; solved -> memory + strategy
            ok, teacher_verdict, blocks, strategy = teacher_solve(
                bug, e, repo, pfiles, f2p, "\n".join(eye_notes), gold)
            if ok:
                greens += 1
                save_card(bug,
                          [{"find": f, "replace": rp} for f, rp in blocks],
                          "teacher", trigger, "teacher fix pattern (see edits)",
                          strategy=strategy,
                          state={"post": snap_state(repo, pfiles),
                                 "pre": pre_state})
        verdict = (f"solved-by-{winner}" if winner else
                   ("solved-by-teacher" if teacher_verdict and
                    teacher_verdict.startswith("teacher-agent-solved")
                    else (teacher_verdict or "flagged-hard")))
        results.append({"bug": bug, "verdict": verdict, "eye_notes": eye_notes})
        json.dump({"rows": results, "greens": greens}, open(OUT, "w"), indent=1)
        print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} {str(verdict)[:44]:44s} "
              f"({(time.time()-t0)/60:.0f}m)", flush=True)
        run("git checkout -- . && git clean -fd", repo, 60)
    print(f"\n==== PROD LOOP: {greens}/{len(results)} SOLVED ====", flush=True)


def extract_sr_from_patch(patch):
    """Unified diff -> (find, replace) pairs for the memory card."""
    out, cur_old, cur_new = [], [], []
    for line in patch.splitlines():
        if line.startswith(("---", "+++", "diff", "index", "@@")):
            if cur_old or cur_new:
                out.append(("\n".join(cur_old), "\n".join(cur_new)))
                cur_old, cur_new = [], []
            continue
        if line.startswith("-"):
            cur_old.append(line[1:])
        elif line.startswith("+"):
            cur_new.append(line[1:])
    if cur_old or cur_new:
        out.append(("\n".join(cur_old), "\n".join(cur_new)))
    return [(o, n) for o, n in out if o.strip() or n.strip()][:4]


if __name__ == "__main__":
    main()

