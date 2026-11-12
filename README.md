# Myron

A **1.7B-parameter local model (Qwen3-1.7B-Base + LoRA adapters)** that fixes real GitHub bugs cheaply.
The project is a **cost play**: cost per *resolved* bug, not raw capability. The bet: a committee of
tiny specialized arms, routed by a referee, can beat one big model per dollar.

This repo is a full handoff: code, exams, results, night logs, the complete failure record, and the
honest state of the art as of **2026-11-12**.

**Read `docs/FAILURES.md` too.** It lists every dead end, every wasted run, every wrong number
that was once believed, and the mistakes Claude itself made. It may be the most useful file here.

---

## 1. Where things stand (read this first)

**Honest metric status, in order of strictness:**

| Metric | What it means | Status |
|---|---|---|
| **Test-passing (REAL solving)** | patch applies + failing tests pass | **NOT YET BUILT: this is the top priority.** Old tiny sample: 4.5% docker resolve (1/22) |
| **File localization (current scoreboard)** | names the gold file(s) | all numbers below are THIS, graded leniently (gold file basename appears in answer) |

The localization numbers below are a *proxy*, not solving. The next milestone is an **execution grader**:
checkout the pre-fix repo state, apply the model's patch, run the bug's failing tests.

**Main result (2026-11-12, 150-bug exam `exam_large.jsonl`, contamination-free, lenient grading):**

| Arm | Score | Unique bugs only it gets |
|---|---|---|
| closed-book base | 44.7% (67/150) | 8 |
| closed-book v1 adapter | 50.7% (76/150) | 14 |
| agentic harness base | 33.3% (50/150) | **19** |
| agentic harness v1 | 16.0% (24/150) | 2 |
| **4-arm UNION** | **76.0% (114/150)** | - |

(2 more arms, closed-book v2 and agentic v2, were cut short on the rented 3090; expect the union to
land around 78-80%.)

**Key finding:** the union is far above any single arm. The arms fail on *different* bugs: coverage
diversity, not consensus, is the lever. On the earlier 40-bug exam the same pattern held: base 45%,
4-arm union 72.5%. The agentic harness *loses* alone but adds the most unique bugs.

---

## 2. Architecture

```
                    +--------------------------------------------+
 bug report ------> |  ARMS (same 1.7B base, different LoRAs)    |
 failing tests      |   cb_base | cb_v1 | cb_v2 | agentic_base   |
                    |   agentic_v1 | agentic_v2                  |
                    +-------------------+------------------------+
                                        |  candidate fixes (files + changes)
                                        v
                    +--------------------------------------------+
                    |  REFEREE / ROUTER (next build)             |
                    |  deterministic tiers + mutation audit now; |
                    |  learned router = the "one entity" path    |
                    +--------------------------------------------+
```

- **Closed-book arms** (`code/exam_context_runner*.py`): prompt = issue[:1200] + failing tests +
  grounding excerpts, generate 96 tokens, score file naming. Trained to match this exact template.
- **Agentic harness** (`code/agent_harness.py`): closed-book prompt + full repo file tree + **2 READ
  rounds** (up to 3 real files each, from the actual cloned repo) + prefill-forced final answer
  ("FIX: File(s) that must be changed: "). Component budgets: FILE_CAP 3000, TREE_CAP 150,
  PROMPT_TOKEN_CAP 4000, GEN_READ 120, GEN_FIX 320, no_repeat_ngram_size=3, rep_penalty=1.1.
- **Adapters** (NOT in this repo, 70MB binaries): produced by nightly SFT/trajectory training.
  They live at `C:\Users\edogu\boostar\night_lora_traj_v2\` (v2, best), `night_lora_traj_adapter` (v1),
  `night_lora_bugs` (night-2 bug adapter). Load with
  `PeftModel.from_pretrained(..., autocast_adapter_dtype=False)`.

## 3. The night loop (self-improvement)

`code/nightly_loop.py` + `code/night_trainer.py`: every night the model trains on new harvested
trajectories, then an exam gates promotion (fresh nightly retrain is coded in: resume at step 0 =
bare base). `glm_loop.py` is the "living loop" variant proven 2026-11-09 (9 lessons learned by a
GLM teacher, promoted on positive delta: 12.5% -> 15%). `sleep_consolidate.py` consolidates lesson
cards (`memory.json`, `sleep_cards.jsonl`, the episodic-to-parametric consolidation experiments).

Training data: `C:\bugdata\traj_sft.jsonl` + `traj_sft_v2.jsonl` (46,705 unique trajectories).
**SWE-bench Verified (500) is the FINAL EXAM ONLY. Never training data.**

## 4. File map

- `code/` - all Python: harness, exam runners, builders, trainers, loop, XPU patches,
  plus `code/swebench_proxy/` (the docker test-execution attempt from the rung-2 era, kept as-is)
- `code/curriculum/`, `code/curriculum_night/` - training curricula (lessons, cold/hot sets)
- `code/memory.json`, `code/sleep_cards.jsonl` - sleep-loop lesson stores
- `exams/` - the exam suites (bugs -> context -> hard -> hard_repos -> large). `exam_large.jsonl` is
  the current 150-bug benchmark: medium/hard/brutal tiers, all training ids excluded, MAX caps
  (problem 8000 / patch 16000) **beyond** the training caps (3500/9000) so it cannot be memorized.
- `results/` - every arm's raw outputs per exam (raw text kept for post-hoc rescoring; this saved
  us twice: the lenient grader and the agentic-grader mismatch were both found by rescoring raws)
- `results/failures/` - the invalid smokes, the 0/100 exams, the saturated-judge-era verdicts,
  and the run logs from the nights things went wrong
- `docs/` - night logs (NIGHT_*.md), PLAN.md, **FAILURES.md** (read it), SFFM_spec.pdf (the merger
  doc: Myron = phases 1-3, NMAFC memory = phases 4-5), traj_launch_steps.md, ckpt_probe notes
- `infra/` - shell scripts for rented-GPU sweeps (vast.ai boxes) and remote training launches

## 5. Hard-won operational lessons (do not re-learn these)

1. **Raw answers must be saved** in every result JSON. Graders change; raws let you rescore for free.
2. **Lenient vs strict grader gap is large** (closed-book 15/40 -> 18/40 on the same outputs). Always
   grade all arms with the IDENTICAL grader. Never mix graders across arms when comparing.
3. The 1.7B truncates long generations (unclosed SEARCH blocks cluster on >20-line regions) and
   "no-diff" answers mean it burned its token budget thinking (1.86x more than successful runs).
   Bump max-tokens and retry with a pointer, do not retry blind.
4. **A green suite can be a logic inversion.** One `!` flip made a broken grader pass 4573 while
   27 p2p failures were ignored. Require clean full-suite runs before believing a fix.
5. **XPU (Intel iGPU) training works**: bf16 only (fp16 = NaN), 1.24 s/step; needs
   `SYCL_UR_USE_LEVEL_ZERO_V2=1` + 7 patches incl. `xpu_eager` attn + peft `.base_layer` key alias
   (`code/xpu_patch.py`). Leaked driver context needs a REBOOT. `torchvision` is broken on this
   machine; `agent_harness.py` monkeypatches `importlib.util.find_spec` to skip it. Never reinstall torch.
6. **Rented boxes (vast.ai)**: python at `/venv/main/bin/python`; the network link truncates big scp
   transfers, so upload in 5MB chunks with per-chunk md5 verification; clone with `--depth 1`
   (HEAD = bugged snapshot); parallel clones via `xargs -P 8`; `pkill -f` can kill your own ssh
   session, so run it from a script file.
7. **Judge LLMs saturate** (20/20 on every arm): they do not discriminate. Deterministic grading or
   test execution only. The azure judge is disabled (returns None) in the runners.
8. **Idle box billing is unacceptable.** Rule: a rented box runs a job within 15 minutes or gets killed.
9. Secrets live only in `.env` / `scripts/secrets.env`: never in code, never in git. `.env` files are
   excluded from this repo on purpose. Benchmarks bill AZURE ONLY; OpenRouter charges the user's
   personal account (a ~$40 leak taught this).

## 6. Known bugs and traps in the current code

- `agent_harness.py`'s built-in `file_hit` requires file extensions; models often write bare stems
  (`dev_commands` not `dev_commands.py`), so use `rescore_lenient.py` on saved raws instead.
- `exam_context_runner*.py` `azure_judge` is intentionally a stub returning None (saturation + box deps).
- `big_sweep.sh` is superseded by `cb_sweep.sh`/`rerun_sweep.sh` (the missing EXAM_FILE env bug is
  kept for history, see FAILURES.md).

## 7. The "one entity" research (verified 2026-11-12, sources checked)

Three levels, cheapest first:

1. **One package (shippable today):** base model + 3 swappable LoRAs + harness + referee in one
   distribution. Referee = deterministic tiers + mutation audit (already specced).
2. **Learned router/referee:** a small model reads the bug and predicts which arm resolves it, then
   you run 1-2 arms instead of all. Literature: MoLoRA (arXiv 2603.15965): Qwen3-1.7B + per-token
   LoRA routing beats Qwen3-8B; hard-routed MoR-LoRA (2606.31413); routing > merging > naive
   ensembling (2603.03535).
3. **Diversity-preserving distillation:** train ONE student on all arms' outputs, explicitly
   preserving inter-arm diversity (naive KD collapses it and loses the unique-bug coverage).
   Single-Multi Evolution Loop (arXiv 2602.05182); MOPD (HF blog).

Related external reference: **FrogNano** (Microsoft, arXiv 2609.07925): a 4B coding agent; the Leaf
harness took it from 8.3% to 37.2% (interface design matters for small models), then RL-only reached
61.5% on SWE-bench Verified (test-execution graded). Our harness design choices mirror that lesson.

## 8. Next steps (priority order)

1. **Execution grader.** Checkout pre-fix repo state (find the fix commit, checkout its parent),
   apply the model patch, run fail_tests. Expect single-digit pass rates initially; that is the
   real number and the only one that counts.
2. **Patch-emission SFT round.** The training data has real patches; the blocker was malformed
   diffs (copy-drift, wrong logic). Target: valid-apply rate first, then pass rate.
3. **Committee -> patch selection.** Run all arms, referee picks the patch to test. The union idea
   finally aimed at the right target.
4. **Router (Level 2)** once at least 3 arms prove unique value on the *execution* metric.
5. **SWE-bench Verified (500)** as final exam. Never train on it.

## 9. Related projects (context, not part of this repo)

- **NMAFC** (`C:\nmafc_vs_backboard`): memory system, benchmarks on Azure. Myron is the cost play,
  NMAFC is the memory play; the SFFM spec merges them (phases 1-3 Myron, 4-5 NMAFC).
- **repmem** (`C:\repmem`): standalone memory bench, 71 tests, repo-is-memory thesis.
- **Boostar** (`C:\Users\edogu\boostar`): the parent folder this project grew up in, the old
  benchmark era (GAIA/GPQA/MATH on gemma-4-26b). Myron files were extracted from there into this repo.
