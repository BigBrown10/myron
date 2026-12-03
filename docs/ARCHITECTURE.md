# MYRON — End-to-End Architecture (Document of Record)

**Status:** v1.0, 1 Dec 2026. This document is canonical. Every component listed
is either RUNNING (verified in sessions through 1 Dec) or PLANNED (explicitly
not built yet — no pretense). Any change to flow, schemas, or contracts must
update this file in the same commit as the code.

**Owner:** Edogu. **Cost thesis:** Myron is a Jev-style cost play — the metric
is cost-per-resolved-bug and the downward trend of that cost over time, not
benchmark maximums.

---

## 1. Mission and the four invariants

Myron fixes real bugs in real Python repos using a tiered cast: free local
"eyes" (small models), a growing memory of lessons, and a paid "teacher"
(fine frontier model) that is summoned only when cheaper tiers fail. Every
teacher solve is distilled into memory so the same problem class never needs
the teacher again.

**Invariants (violating any of these is a bug in the process, not a shortcut):**

1. **Harness > model.** Every capability gap is first treated as a harness gap.
   (Measured: the Leaf harness alone is worth ~29 points of solve rate on
   compact models — the reason Myron exists as a product.)
2. **Proof of brokenness.** A bug "exists" only if, after injection, at least
   one execution-derived F2P test FAILS. A green without a documented red
   first is void. (Earned 30 Nov: three false greens from clean-tree grading.)
3. **Full-loop testing only.** No component is ever tested in isolation
   against the product pool. Every run includes retrieval, tiers, grading,
   card-saving, and teacher escalation. (Standing rule 30 Nov.)
4. **Memory-only learning.** No LoRA, no fine-tuning. Cards are the learning
   substrate. (Standing rule 12 Nov.)

---

## 2. Component inventory (all paths real, all claims measured)

| Component | Path | State | Verified property |
|---|---|---|---|
| Execution validation | `code/pool_validate.py` | RUNNING | SWE-smith discipline: only bugs that break ≥1 passing test enter the pool |
| SR engine | `code/sr_fix.py` | RUNNING | parse/apply FIND/REPLACE with fuzzy whitespace; format models actually emit |
| Referee | `code/rival_referee.py` | RUNNING | 92% file-hit on 40 bugs; disagreement = difficulty signal |
| Leaf harness port | `code/leaf_harness.py` | RUNNING | Read/Write/Edit/Glob/Bash tools, agent loop, nudges, SR-bridge, fence-bridge, bash process-tree kill, retry ladder, token accounting |
| Prod loop / router | `code/prod_loop.py` | RUNNING | stage machine §4; card save incl. state + strategy |
| Venvs | `C:/bugdata/venvs/<slug>/.venv` | RUNNING | outside repos — survives `git clean -fd` (39/40 ready) |
| Gold patches | `C:/bugdata/gold_patches/` | RUNNING | outside repos — injection source of truth |
| Cards | `code/cards/*.json` | RUNNING | schema v3 (§5) |
| Ledgers | `results/*.json` | RUNNING | per-run JSON, checkpointed per bug |

**Known-not-built (PLANNED, honest):** router difficulty scoring is implicit
(fixed stage order); NMAFC lifecycle (decay/supersede) not applied to cards;
needs-repro class (git-apply + synthesized repro) and inject-failed class
(SR-reverse injection) not wired into this loop yet; 26 diverged checkouts
not re-cloned; Ollama watchdog not automated; card dedup/versioning absent;
cross-bug transfer evaluation (the paper claim) not run.

---

## 3. Cast and the measured skill profile

| Actor | Model | Cost | Strength (measured) | Weakness (measured) |
|---|---|---|---|---|
| Eye 1 | qwen3.5:4b (Ollama, tools) | £0 | localization, diagnosis, test running | describe-mode; won't emit edits |
| Eye 2 | gemma2:2b (Ollama, prose) | £0 | emits FIND/REPLACE willingly | paraphrases; exact match fails |
| Referee | deterministic + eyes | £0 | difficulty signal, file targeting | — |
| Teacher | deepseek-v4.1-flash (OpenRouter, billed) | ~$0.005–0.04/bug | solves everything tried (4/4), full-suite verified | bills the pocket; venv mutation risk |
| Fallbacks | nemotron-3.5-lightning/super-vl:free | £0 | make real edits, quit mid-repair | turn discipline |

**Standing endpoint rules:** NVIDIA free endpoint (504-prone — retry ladder
absorbs), OpenRouter billed keys (only with explicit user approval; rotate
3 keys on 429), local Ollama (crashes every few hours — watchdog §8).

---

## 4. The prod flow — per-bug state machine (canonical)

```
INJECT        git clean → git apply gold (patch OUTSIDE repo) → rc==0
VERIFY-BROKEN ≥1 F2P test FAILS after injection; else → inject-failed (no tiers run)
SNAP-PRE      snapshot touched file contents (state card "pre")
TIER 0a       STATE-REPLAY: same-bug card state{pre,post}: if file==pre → write post
              → grade → solved-by-memory (FREE, ~0s)
TIER 0b       EDIT-REPLAY: same-bug card edits FIND/REPLACE applied via SR engine
              → grade → solved-by-memory (FREE, ~0s)
TIER 0c       PATTERN-REPLAY (cross-bug transfer, k=1 disease-gated): the FAMILY
              rule (extracted once from all solved bugs, e.g. boolean-inversion
              covers 9 bugs) + ONE worked example from a DIFFERENT bug — own
              card excluded — guides the acting eye's SR edit → grade →
              solved-by-pattern (FREE). Research backing: SWE-Exp +6.0 from
              generalized (not verbatim) experience; Memp procedural memory
              transfers teacher→small models; ACE playbook; honest expectation
              ~20-40% of same-kind-different-bug cases (k>1 retrieval HURTS —
              ReasoningBank 49.7→44.4). THE PAPER CLAIM tier.
TIER 1        RACE (the eye method proper): BOTH eyes attempt the same bug
              independently (qwen then gemma on one GPU — shared track, same
              clock cap; parallel eyes need 2 GPUs/cloud), first green wins.
              AGREEMENT/DISAGREEMENT between eyes is recorded per bug as the
              difficulty signal (0.84 AUC) — the fight is product data even
              when both lose. (FREE, ~30s/eye) [proven for easy bugs]
TIER 2        COLLABORATE (tag team, only if the race failed): qwen sees
              (diagnosis + exact buggy lines in fences) → harness fence-bridge
              applies → gemma acts on qwen's words (SR blocks) → grade
              (FREE, ~2 calls) [new, unproven]
TIER 3        TEACHER: DeepSeek agentic via Leaf loop (Read/Edit/Glob/Bash),
              12-min rounds × 2, resume-from-partial-progress, 5 nudges,
              candidates: DeepSeek → lightning → super-vl, 25-min stage box,
              spend cap (TEACHER_CAP, default $3), spend meter per call
              → grade → solved-by-teacher + CARD(v3)
FLAG          nobody green → flagged-hard + eyes' failure notes into ledger
```

Every solve writes **card v3** (§5). Every grade is F2P + full-suite
regression check. Every run writes one checkpointed ledger row per bug:
`verdict ∈ {solved-by-memory, solved-by-race-<eye>, solved-by-collaboration,
solved-by-teacher, teacher-*, flagged-hard, inject-failed}` plus the
**race record** (per-eye attempt notes + agreement/difficulty signal).

**Compatibility contract:** stages are ADDITIVE. A stage may only be inserted
between existing stages with a new tier number; no stage is ever removed.
Card fields are additive; readers tolerate missing fields. This is how the
flow has survived every upgrade (30 Nov → 1 Dec) without breaking prod ops.

---

## 5. Memory — card schema v3 (canonical)

```json
{
  "bug": "<pool id>",
  "pattern": {"trigger": "...", "scope": "", "fix_pattern": "..."},
  "failure_cause": "wrong-logic | wrong-location | wrong-shape | \"\"",
  "conditional_lessons": ["IF ... THEN ..."],
  "strategy": "<teacher's approach, distilled — the rules of engagement>",
  "edits": [{"find": "...", "replace": "..."}],
  "state": {"pre": {"<file>": "<content>"}, "post": {"<file>": "<content>"}},
  "source": "eye:<model> | eye:cooperative | teacher | gold-reversal",
  "teacher_written": true|false,
  "referee_gated": true,
  "saved_at": "YYYY-MM-DD HH:MM"
}
```

- **state** is the replayable outcome (any fix shape incl. restorations).
  Tier 0a replays it mechanically — this is what makes repeat bugs free.
- **strategy** is the teachable rule (e.g. "IF whole-file logic-corruption
  THEN restore from git, then re-apply correct logic" — learned from bleach).
- **Retrieval (current):** all cards, same-bug first with reference edit,
  related cards with trigger/lessons/strategy; cap 4000 chars into prompts.
- **PLANNED lifecycle (NMAFC):** decay on untouched cards, supersession when
  a newer card contradicts (event-lifecycle fields valid_at/invalid_at),
  dedup by bug id (one card per bug — latest wins), and cross-bug family
  matching by failure_cause + trigger keywords. THE PAPER CLAIM: cards from
  family A improving solve rate on unseen bug B of the same family.

---

## 6. Grading discipline (the anti-false-green protocol)

1. Injection must produce ≥1 failing F2P test (proof of brokenness) — graded
   before any model sees the bug.
2. Solve = F2P all pass AND full-suite regression clean (P2P guarded).
3. The grader never trusts model self-reports; only pytest exit codes count.
4. Gold patches and venvs live OUTSIDE repos; every pre-tier step re-applies
   from the external path and checks rc.
5. Grade calls are allowed only on trees whose provenance is known (injected
   → verified-broken → tier applied). The 30 Nov false-green incident is the
   reference case for why.

---

## 7. Edge cases and failure modes — each with its mitigation (all earned)

| # | Failure mode | First seen | Mitigation (in code unless noted) |
|---|---|---|---|
| 1 | `git clean -fd` deletes in-repo `_gold.patch` → clean tree graded green | 30 Nov | gold in `C:/bugdata/gold_patches/`; rc checked; §6 protocol |
| 2 | NVIDIA 504/503 storms | 30 Nov | retry ladder 5×, 2^n backoff, then next candidate |
| 3 | OpenRouter 429 free-tier quota | 30 Nov | key rotation across 3 keys; spend meter; fallback to free models |
| 4 | Ollama dies (WinError 10061), every few hours | 30 Nov–1 Dec | restart `ollama serve` (PLANNED: auto-watchdog + health check before runs) |
| 5 | Bash timeout doesn't kill bash children on Windows (570s "120s") | 30 Nov | Popen + `taskkill /F /T /PID` |
| 6 | Thinking models burn tokens/return empty with tools (GLM flash) | 30 Nov | thinking disabled via body params; GLM dropped from teacher candidates |
| 7 | Model path confusion (`/home/user`, `/testbed`) | 30 Nov | repo root + "no Linux paths" in every instruction |
| 8 | Describe-mode quitting without edits (qwen) | 30 Nov | nudges → converter nudge → SR-bridge → fence-bridge (mechanical extraction) |
| 9 | Paraphrase wall (gemma edits don't exact-match) | 30 Nov | SR engine rejects non-matches (never corrupts files) |
| 10 | Teachers quit mid-repair with edits on the tree | 30 Nov | 2 rounds resuming from the SAME tree (partial progress persists); 5 nudges |
| 11 | Teacher mutates venvs (uninstalled cryptography mid-episode) | 1 Dec | PLANNED: venv snapshot/restore per episode or read-only venv for teacher |
| 12 | Unicode decode crashes (cp1252 reader threads) | 30 Nov | `encoding="utf-8", errors="replace"` on every subprocess |
| 13 | Cards whose fixes aren't mechanically replayable | 1 Dec | state cards (Tier 0a) — replay the outcome, not the procedure |
| 14 | Teacher re-solve cost creep on recurrences | 1 Dec | state replay makes recurrences $0; strategy cards reduce repeats on families |
| 15 | Concurrent runs corrupting ledgers/repos | 23 Nov | single-runner rule: one prod_loop process; rm ledger before launch |
| 16 | Injection fails on 23/39 pool (3-tier matching absent) | 21 Nov | PLANNED: needs-repro + inject-failed class handling (validated class runs today) |
| 17 | Run dies mid-pass (session teardown, exit 4) | 1 Dec | per-bug checkpointed ledger; PROD_ONLY env resumes from any subset |

---

## 8. Ops runbook

**Nightly loop (the product):** queue → `python code/prod_loop.py` (single
runner) → ledger `results/prod_loop_results.json` → morning report: verdict
per bug, tier that closed it, teacher spend, cards saved.

**Pre-flight (2 min):** Ollama up? (`Invoke-RestMethod :11434/api/tags`) —
else `Start-Process ollama.exe serve`, wait ~25s. OpenRouter balance OK?
`TEACHER_CAP` set (default $3)? No other prod process running?

**Spend caps:** `TEACHER_CAP` env (hard stop), spend meter prints after every
teacher call, PRICE table in `prod_loop.py`. DeepSeek ~½¢/bug typical;
cap breach falls through to free models (never to user's pocket unannounced).

**Model swap:** eyes via `EYES` list; teacher via `candidates` list; single
bug tests via `PROD_ONLY=<substring>`.

**Restart from crash:** re-run; state cards make re-solves of solved bugs
free; `PROD_ONLY` skips completed bugs.

---

## 9. Cost model (measured 1 Dec)

- Eyes (tiers 1–2): £0 local GPU, minutes per bug.
- Tier 0: £0, seconds, exact for any previously-solved bug.
- Teacher tier 3: $0.006–0.04 per hard bug (DeepSeek V4.1-flash,
  ~30 agentic calls). 4/4 validated pool = $0.064 total.
- The curve the product sells: nightly card growth shifts work DOWN tiers —
  pass 1 pays pennies, pass 2 pays nothing. Measured trajectory to confirm
  with the next pass (first state-card replay test).

---

## 10. Verification gates before any claim

- No claim of "solved" without a ledger row + failing-test-before evidence.
- Paper claims (cross-bug transfer, learning curve) require: holdout family,
  cards from training families, Δsolve-rate measured — NOT YET RUN.
- Any new model must pass the same full-loop protocol (standing rule).
- Architecture changes land as additive tiers + doc update, never silent.

---

## 11. Roadmap (ordered by value, each additive)

0. **HARDENING GATE — before any new feature (execute in a FRESH session, not after a long
   context): the repo is public and audited; quality is now external.**
   - Split `prod_loop.py` (~1000 lines) into: `grading.py` (proof-of-brokenness + F2P grade,
     ONE copy), `memory.py` (card schema v3, retrieval, state snapshots), `teacher.py`
     (agentic teacher + candidates + spend caps), `router.py` (tier order + difficulty),
     `localize.py` (traceback frames + SBFL + discriminating lines). `prod_loop.py` becomes
     the thin driver.
   - Unit tests for every file-mutating piece (these can silently corrupt work):
     `sr_fix.apply_sr`, `rescue_apply` (incl. ambiguity guard), state-replay, `parse_sr`,
     card save/load round-trip. pytest, stdlib only, fixtures from real cards.
   - Type hints on all public functions in the split modules; `python -m mypy code/` clean
     or explicitly waived per line.
   - Dead-code sweep: diag_* scripts move to `tools/`, legacy one-shot-era scripts get a
     `legacy/` marker header or deletion (git history keeps them).
   - Smoke gate: the 4-bug pool pass must stay 4/4 `solved-by-memory` after the refactor.
   - NMAFC wiring (feedback 2026-12-01): test-based card validity (replay vs snapshot,
     demote on failure) + supersession (`invalid_at`) + append-only history + family
     consolidation — built as `memory.py`'s lifecycle layer, replacing time-based decay.

1. **State-card replay proof** — next pass shows $0.00 on solved bugs.
   (Unblocks everything below.)
2. **Full 39-pool prod pass** with the complete ladder, single runner,
   overnight. First true product number.
3. **Ollama watchdog + pre-flight health checks** (kills failure mode #4).
4. **Router difficulty scoring** (replace fixed stage order with
   card-hit + referee flag + family hunk-count) — more power for harder
   problems, less teacher spend on easy ones.
5. **needs-repro + inject-failed classes** — joins the 23/39 excluded bugs.
6. **NMAFC card lifecycle** (decay, supersede, dedup) — the memory framework
   this was always building toward.
7. **Cross-bug transfer eval** — the paper's core experiment.
8. **Teacher venv isolation** (failure mode #11).
9. **Strokeyard** stays separate (pen-agent; not Myron scope).

---

*This document replaces all verbal summaries. If code and doc disagree,
the doc is wrong — fix the doc, then the code, in that order.*

## 12. POOL BUILDER — the supply chain (priority build, 3 Dec)

Decision 2 Dec: the 25 stale-pool bugs are dead infrastructure (refused
identically with and without auto-repair). Stop env archaeology — build
fresh. Two sources:

A. REBUILD the existing 25 (no harvest needed):
   1. full clone / git fetch --unshallow
   2. find parent commit: walk history, git apply --check (built:
      find_parent_commit)
   3. checkout parent commit
   4. FRESH VENV: python -m venv + pip install -e . + pytest + deps from
      imports (env doctor seeded with the package itself)
   5. suite baseline -> must be measurable (passed>0 or clean errors)
   6. inject -> proof of brokenness -> enter the pool
   Each step gated; failures logged with the step name, not silently.

B. HARVEST new bugs to 500 (after A proves the pipeline):
   same steps, fed by fresh GitHub issues + their real fixes
   (SWE-bench-style: issue text + parent commit + gold patch + tests).

RULE: a bug enters the pool ONLY through the builder — no hand-cloned
repos, no stale checkouts, no unverified brokenness. The pool-builder is
the supply chain; every later tier assumes its guarantees.
