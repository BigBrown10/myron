# Myron

A **tiered, memory-driven bug-repair workshop** that fixes real GitHub bugs at near-zero marginal
cost. Free local models ("eyes") + a growing memory of lessons ("cards") do most of the work; a
frontier-class "teacher" is summoned only for genuinely new bug families — and every teacher solve
is distilled into memory so that bug family never needs paying for again.

The bet is the same **cost play** it always was: cost per *resolved* bug, measured against real
executed tests — and the cost curve goes **down** as memory grows.

This README reflects the state as of **2026-12-01**. The architecture of record is
`docs/ARCHITECTURE.md` (code and doc must agree; the doc wins until fixed). The evidence for every
design decision is `docs/RESEARCH.md`. The complete dead-end record is still `docs/FAILURES.md` —
read it; it may be the most useful file here.

---

## 1. Where things stand (read this first)

**All numbers below are execution-graded:** a bug only "exists" if, after injection, at least one
derived failing test FAILS (proof of brokenness); a bug is only "solved" if those tests then PASS
plus a full-suite regression check. No model self-reports anywhere.

| Result | Evidence | Cost |
|---|---|---|
| **Repeat bugs: solved FREE, instantly** | 4/4 validated pool, `solved-by-MEMORY-state` (results/prod_loop_results.json) | **$0.00** per pass, forever |
| **Cross-bug transfer: proven LIVE** | soupsieve (unseen pool bug) fixed by family knowledge alone — no teacher, no own-card (docs/RESEARCH.md R9) | **$0.00** |
| Teacher tier closes hard bugs | 4/4 validated bugs via agentic DeepSeek/nemotron, full-suite verified | ~$0.005–0.04 per bug |
| Eyes localize | 92% file-hit on 40 bugs; eye disagreement = difficulty signal | free (local GPU) |

Cost trajectory, same 4 bugs: pass 1 = 6.4¢ (teacher solves all) → pass 2 = 3.1¢ (cards written)
→ pass 3+ = **$0.00** (memory replays). That IS the product.

## 2. The architecture (the routed tier ladder)

```
 new bug arrives
      |
      v
 INJECT + VERIFY-BROKEN  (external gold patch, >=1 failing test before anyone works)
      |
 TIER 0a  STATE-REPLAY   same-bug card {pre, post} file snapshots -> mechanical write -> grade
 TIER 0b  EDIT-REPLAY    same-bug card FIND/REPLACE edits -> SR engine -> grade        (free)
 TIER 0c  PATTERN-REPLAY family disease rule (k=1) + traceback/coverage anchors ->
          pre-filled SEARCH, eye writes REPLACE -> grade        <- THE LEARNING CLAIM (free)
 TIER 1  RACE            both local eyes attempt independently, first green wins;
          agreement/disagreement recorded as the difficulty signal       (free)
 TIER 2  COLLABORATE     qwen sees (diagnosis), gemma acts (edit), tests arbitrate      (free)
 TIER 3  TEACHER         agentic big model (nemotron-super / lightning / glm / DeepSeek),
          12-min rounds resuming partial progress, 25-min stage box, $-cap -> grade      (~1 cent)
      |
 FLAG  nobody green -> flagged-hard + eyes' failure notes (the human/next-pass queue)
      |
 every solve -> CARD v3 written to code/cards/ (pattern, strategy, edits, state snapshots)
```

Memory card v3 schema: `pattern` (trigger/fix), `strategy` (the teacher's rules-of-engagement),
`edits` (FIND/REPLACE), `state` ({file: {pre, post}} — replayable outcome, any fix shape),
`source`, `referee_gated`. See ARCHITECTURE.md §5.

## 3. The learning law

- Tiers 0–2 are £0 (local GPU / pure Python). Tier 3 is the only billed tier.
- Every tier-3 solve pushes future work DOWN a tier: the teacher pays once, the album makes it free.
- Cross-bug transfer is real and measured: cards from bug A fixed unseen bug B of the same family
  (soupsieve, 2026-12-01). Family LABEL QUALITY gates the claim — verify fix-shape, not diff-surface.
- Scope boundary (measured): import-time corruption (whole-file/signature mangling) has no
  execution signal for free tiers — it correctly escalates to the teacher.

## 4. How to run

```
# pre-flight (see ARCHITECTURE.md §8): Ollama up? keys in ../rivalnet/.env?
python code/prod_loop.py                     # full pool, every tier, checkpointed ledger
PROD_ONLY=bleach python code/prod_loop.py    # single-bug (resume/skip support)
TEACHER_CAP=3.00 python code/prod_loop.py    # hard spend cap (default $3)
python code/transfer_test.py                 # one-bug cross-family transfer test
```

- Eyes: `qwen3.5:4b` (tools) + `gemma2:2b` (prose→SR bridge), local Ollama.
- Teacher: NVIDIA free endpoint (nemotron-3.5-super-vl-120b, nemotron-3.5-lightning-30b,
  glm-5.3-flash), DeepSeek V4.1-flash (billed, user-approved) as final fallback.
- Grading: execution-derived F2P tests + full-suite regression. Never a model's word.

## 5. File map

- `code/prod_loop.py` — the tiered router, grading discipline, card writing
- `code/leaf_harness.py` — the Leaf agent harness (FrogNano port): Read/Write/Edit/Glob/Bash,
  nudges, SR/fence bridges, bash process-tree kill, SBFL coverage anchoring, guarded rescue ladder
- `code/sr_fix.py`, `code/rival_referee.py` — SR engine; referee
- `code/cards/` — memory (card v3)
- `code/transfer_test.py`, `code/synthetic_variant.py` — the transfer experiments
- `results/` — every run's ledger (checkpointed per bug; raw outputs kept for post-hoc audit)
- `docs/ARCHITECTURE.md` — state machine, schemas, 20+ failure modes with mitigations, runbook
- `docs/RESEARCH.md` — R1–R9: drift cures, transfer mechanisms, placement, repro synthesis,
  router design, evaluation protocol; every ADOPTED and REJECTED call with its evidence
- `docs/FAILURES.md` — every dead end from the first two months. Still the most useful file.
- `exams/` — the exam suites from the localization era (pre-execution-grading; kept for history)
- Legacy (2026-11-12 era): night loop, LoRA arms, XPU patches — kept as-is under `code/` history;
  the no-LoRA rule retired that line (memory-only learning since).

## 6. Rules the project runs on

1. Harness > model — every capability gap is a harness gap first.
2. Proof of brokenness before any green; execution grades, never self-reports.
3. Full-loop testing only — no component ever tested in isolation against the product pool.
4. Memory-only learning — no LoRA, no fine-tuning.
5. Research before assume — every blocker gets evidence first (docs/RESEARCH.md).
6. Stages are additive; card fields additive; doc updates in the same commit as code changes.

---

*Old README (1.7B committee era, 2026-11-12) preserved in git history at `e932718`.*
