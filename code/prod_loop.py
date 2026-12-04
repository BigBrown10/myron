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
import difflib
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leaf_harness as L
from sr_fix import run, EXAM, REPOS, parse_sr, apply_sr
import myron_grading as G          # proof-of-brokenness + state snapshots
import myron_memory as M           # card v3 store + retrieval + family rules
import myron_teacher as T          # paid tier: agentic teacher + helpers

OUT = os.environ.get(
    "PROD_OUT",
    "C:/Users/edogu/myron/results/prod_loop_results.json")
CARDS_DIR = M.CARDS_DIR
GOLD_DIR = "C:/bugdata/gold_patches"         # OUTSIDE repos: git clean can't eat it
EYES = ["qwen3.5:4b", "gemma2:2b"]          # both eyes, tools eye first
EYE_TIME_CAP = 480                           # few minutes each: 8 min cap
OPENROUTER_URL = L.OPENROUTER_URL


f2p_failure_count = G.f2p_failure_count  # myron_grading


retrieve_cards = M.retrieve_cards  # myron_memory


snap_state = G.snap_state  # myron_grading


save_card = M.save_card  # myron_memory


FAMILY_RULES = M.FAMILY_RULES  # myron_memory
teacher_call = T.teacher_call
teacher_solve = T.teacher_solve
eye_call = T.eye_call
sr_reflect = T.sr_reflect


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
def find_parent_commit(repo: str, patch_path: str,
                       max_walk: int = 300) -> 'str | None':
    """Time travel for stale patches: walk the repo's history newest ->
    oldest until the patch fits (git apply --check). Returns the commit
    sha (checked out) or None. Unlocks the inject-failed class
    (measured: 23/39 bugs whose checkouts diverged from the photo)."""
    log = subprocess.run(
        "git log --format=%H", cwd=repo, capture_output=True, text=True,
        shell=True, timeout=120)
    shas = (log.stdout or "").split()
    # shallow-clone fix (measured: pandas/ross/studio/midea/openmdao all
    # walk-missed because local clones are depth-limited): unshallow once
    if len(shas) < 30:
        subprocess.run("git fetch --unshallow --tags", cwd=repo,
                       capture_output=True, shell=True, timeout=600)
        log = subprocess.run(
            "git log --format=%H", cwd=repo, capture_output=True,
            text=True, shell=True, timeout=120)
        shas = (log.stdout or "").split()[:max_walk]
    shas = shas[:max_walk]
    for sha in shas:
        run(f"git checkout {sha}", repo, 120)
        rc, _ = run(f'git apply --check "{patch_path}"', repo, 120)
        if rc == 0:
            rc2, _ = run(f'git apply "{patch_path}"', repo, 120)
            if rc2 == 0:
                print(f"    parent commit found: {sha[:10]}", flush=True)
                return sha
    return None


def main():
    exam = {}
    for l in open(EXAM, encoding="utf-8"):
        if l.strip():
            row = json.loads(l)
            exam[row["id"]] = row
    pool = json.load(open("C:/Users/edogu/myron/results/pool_validated.json"))
    todo = [(b, r) for b, r in pool["rows"].items()
            if r.get("verdict") in ("validated", "needs-repro",
                                    "inject-failed")
            and b in exam
            and (r.get("f2p") or r.get("verdict") == "needs-repro"
                 or r.get("verdict") == "inject-failed")]
    print(f"pool pass: {len(todo)} git-appliable bugs "
          f"(validated + needs-repro)", flush=True)
    only = os.environ.get("PROD_ONLY", "").strip()
    if only:
        keys = [k.strip() for k in only.split(",") if k.strip()]
        todo = [(b, r) for b, r in todo if any(k in b for k in keys)]
        print(f"PROD_ONLY filter: {len(todo)} bugs", flush=True)
    skip = os.environ.get("SKIP_BUGS", "").strip()
    if skip:
        skips = [k.strip() for k in skip.split(",") if k.strip()]
        before = len(todo)
        todo = [(b, r) for b, r in todo
                if not any(k in b for k in skips)]
        print(f"SKIP_BUGS: {before - len(todo)} bugs skipped", flush=True)
    print(f"PROD LOOP: {len(todo)} bugs | eyes={EYES} | "
          f"teacher=glm-5.3-flash | memory=ON", flush=True)

    # RESUME: load the existing ledger — finished bugs are skipped, not
    # re-run (checkpoints survive restarts, measured after the PC reboot
    # killed a 4-hour pass mid-pool)
    results, greens = [], 0
    done = set()
    if os.path.isfile(OUT):
        try:
            prev = json.load(open(OUT, encoding="utf-8"))
            results = prev.get("rows", [])
            greens = prev.get("greens", 0)
            for r in results:
                v = r.get("verdict", "")
                if v.startswith(("solved-by", "teacher-agent-failed",
                                 "inject-failed", "flagged-hard")):
                    done.add(r["bug"])
            print(f"RESUME: {len(done)} finished verdicts loaded from ledger",
                  flush=True)
        except Exception:
            results, greens = [], 0
    todo = [(b, r) for b, r in todo if b not in done]
    print(f"PROD LOOP: {len(todo)} bugs to run "
          f"({len(done)} already checkpointed) | eyes={EYES} | "
          f"teacher=doubleword-DeepSeek first | memory=ON", flush=True)
    t0 = time.time()
    os.makedirs(GOLD_DIR, exist_ok=True)
    real_grade = L.grade  # restore after per-bug suite-grader shims
    for k, (bug, info) in enumerate(todo):
        e = exam[bug]
        repo = os.path.join(REPOS, bug)
        f2p = info.get("f2p") or []
        suite_mode = info.get("verdict") == "needs-repro" or not f2p
        sg = None
        # CLEAN FIRST — a baseline measured on a dirty tree poisons every
        # comparison (measured: soupsieve inherited an injected tree from a
        # killed run -> 313->313 false "not broken")
        run("git checkout -- . && git clean -fd", repo, 60)
        if suite_mode:
            # needs-repro class: baseline-comparison grading (R3-lite).
            # The clean-suite baseline is measured BEFORE injection.
            # DEAD-VENV FIX (env doctor): baseline=0 passed on a suite with
            # errors = broken env, not a broken repo — repair first, then
            # measure (measured: sqlfluff x4, conan, cookiecutter, fsspec)
            sg = G.SuiteGrader(repo, L.venv_py(bug))
            _, base_pass, base_err = G.suite_outcome(repo, L.venv_py(bug))
            if base_pass == 0 and base_err > 0:
                ok, installed = G.env_doctor(repo, L.venv_py(bug))
                if installed:
                    print(f"    env doctor installed: {installed}", flush=True)
            sg.baseline()
            L.grade = lambda b, f: (sg.solved(), {"suite": True})
        # gold patch lives OUTSIDE the repo — git clean cannot delete it
        gold = os.path.join(
            GOLD_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", bug)[:100] + ".patch")
        open(gold, "w", encoding="utf-8", newline="\n").write(e["patch"])
        rc, _ = run(f'git apply "{gold}"', repo, 120)
        if rc != 0 and info.get("verdict") == "inject-failed":
            # time travel: find the commit the photo was taken at
            run("git checkout -- . && git clean -fd", repo, 60)
            sha = find_parent_commit(repo, gold)
            if sha:
                rc, _ = run(f'git apply "{gold}"', repo, 120)
                if rc == 0 and suite_mode:
                    # the code changed under the venv — re-baseline
                    sg.baseline()
            else:
                print(f"    no parent commit fits within walk", flush=True)
        # PROOF OF BROKENNESS: F2P fail count OR suite-baseline drop
        # (ONE suite run — two calls double the cost for no information)
        n_fail, broke = None, False
        if rc == 0:
            if suite_mode:
                n_fail = sg.broken()[1]
                broke = sg.broken_ok
            else:
                n_fail = f2p_failure_count(bug, f2p)
                broke = n_fail > 0
        if rc != 0 or not broke:
            results.append({"bug": bug, "verdict": "inject-failed",
                            "apply_rc": rc, "f2p_failed": n_fail})
            json.dump({"rows": results, "greens": greens}, open(OUT, "w"),
                      indent=1)
            print(f"[{k+1}/{len(todo)}] {bug[:44]:44s} inject-failed "
                  f"(rc={rc}, brokenness={n_fail})", flush=True)
            L.grade = real_grade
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
        L.grade = real_grade  # restore F2P grader (per-bug shim lifetime)
        run("git checkout -- . && git clean -fd", repo, 60)
    L.grade = real_grade
    print(f"\n==== PROD LOOP: {greens}/{len(results)} SOLVED ====", flush=True)


extract_sr_from_patch = G.extract_sr_from_patch  # myron_grading
if __name__ == "__main__":
    main()

