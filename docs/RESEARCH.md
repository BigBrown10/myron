# MYRON Research Register — evidence for every design decision

Companion to ARCHITECTURE.md. One entry per blocker: what the evidence says,
what we adopted, what we rejected and why. Rule: research before assume
(standing rule, 1 Dec).

---

## R1. Small-model drift (the hands problem) — RESEARCHED 1 Dec

**Measured failure modes:** FM1 paraphrase-not-copy; FM2 essay-instead-of-edit;
FM3 language drift (Chinese turn); FM4 retry loops (12× same failing command).

**Key evidence:** CopyGen (arXiv 2610.28393) — verbatim-copy drift is a
systematic decoding pathology (+35% exact match with copy-constrained decoding,
not implementable on Ollama today); aider's production verify-reflect loop
(+10-20 points on failure-feedback retries; fuzzy-apply DELETED because it
corrupts files); Ollama /v1 drops logit_bias/top_k/min_p (native /api/chat
required); format-vs-tools conflict kills tool calls under constraints
(Ollama #18944); language rules fail in system prompt, work re-injected at
end of context (6/6 test); retry storms unfixable by prompting — harness caps
+ one structured reflection template is the cure (Tonkotsu post-mortem).

**ADOPTED (wired 1 Dec):** R1.1 aider verify-then-reflect (closest real lines
via difflib bounced back on match failure) in the race tier; R1.2 end-of-context
"Reply in English." + CJK tripwire; R1.3 plain-text SR blocks over tool calls
(validates our design); R1.4 byte-identical Bash loop detection (queued in
leaf_harness); R1.5 native /api/chat decoding params: temp 0.2-0.6, min_p
0.05-0.1, repeat_penalty ≤1.05 (queued — needs endpoint switch).
**REJECTED:** GBNF grammar-constrained editing (no API path on Ollama; revisit
if R1.1 plateaus); logit biasing (unsupported); self-consistency k-voting
(brutal CPU latency; keep for hardest cases only).

---

## R2. Cross-bug transfer (the learning claim) — RESEARCHED 1 Dec

**Key evidence:** SWE-Exp (arXiv 2507.23361): generalized experience +6.0
points; RAW-PATCH REPLAY LOSES points — the memorization trap, confirmed.
Memp (arXiv 2508.06433): teacher lessons as abstract scripts transfer to a
14× smaller student (+5%); slot-abstraction at WRITE time is the mechanism.
ACE (arXiv 2510.04618): always-in-context playbook, incremental bullet deltas;
learns from failures. MERIT/ESDA: deterministic failure-type (disease) gate
narrows retrieval before similarity. ReasoningBank: k=1 retrieval beats k>1
(49.7→44.4 with k=4) — retrieval noise is real. EnCus: AST edit-op replay
works cross-project (~16% correct) but needs tree differencing — deferred.
PyBugLab: wrong-comparison ~17%, wrong-boolean ~8% of bugs — our
boolean-inversion family is the largest transferable class.

**ADOPTED:** R2.1 Tier 0c PATTERN-REPLAY — family rule (k=1, disease-gated) +
ONE worked example from a DIFFERENT bug + own card excluded; R2.2 slot
abstraction at card-write time (teacher Memp-izes edits into templates —
queued as a one-prompt teacher job); R2.3 reflector delta-updates on fail
(ACE) — queued. **Expected:** ~20-40% of same-kind-different-bug solved free
vs ~0% bare (no published system measures our exact case — this is our
contribution).
**REJECTED:** k>1 retrieval (hurts); raw-patch replay across bugs (trap);
AST differencing layer (EnCus) — tenth of the cost with slots.

---

## R3. Repro synthesis for the needs-repro class — RESEARCHED 1 Dec

**Context:** 23/39 pool bugs can't git-apply; need synthesized repro tests.
Our current single-shot synthesis: 17% acceptance — consistent with naive
zero-shot (5.8%) and below AutoTDD (23.6%). Published frontier: Issue2Test
32.9%, BLAST 35.4%, Otter patch-conditioned 63.0%, ReProAgent 58-70%.

**The lever:** every top system does (a) DUAL-ARM generation — mutate the
NAMED failing tests toward the issue (LIBRO-style) + fresh synthesis with the
repo's own sibling test files as few-shot (structured signals ≫ issue
narrative, up to 3× per arXiv 2510.05365); (b) BEST-OF-K with gold-patch
oracle — k=6 candidates, keep only fail-buggy/pass-fixed, rank by gold-diff
coverage; (c) failure-type-triaged repair rounds (wrong-reason → traceback +
gold diff + "fail only via the issue's cause"; cap 2-3 rounds).

**ADOPTED (design):** the exact 5-stage pipeline above; realistic target
35-50% acceptance (our pool is a harder tail than SWE-bench), cost
~$0.05-0.30/bug at DeepSeek rates. Not yet wired — needs the needs-repro
class in prod_loop first.

---

## R7. Transfer test findings (deepdiff at-bat) — MEASURED 1 Dec

Five runs on seperman__deepdiff burned down every wall in order, each fix
evidence-backed:
1. eye returned no blocks → parse-or-retry fixed (R1 #2)
2. blocks paraphrased → strict SR + rescue ladder (R4.1; first rescue hit
   sim=0.90 mechanically placed a fallback edit)
3. eye copied the worked example VERBATIM from another bug → raw examples
   removed (R2 raw-patch trap confirmed LIVE)
4. eye invented regions ("allowed_values" exists nowhere) → R4.5 pre-filled
   SEARCH: model writes REPLACE only, location owned by harness
5. traceback anchors missed twice → two frame styles + full-file read
   (7k-char truncation made the 208-line anchor window EMPTY — silent
   skip; add to failure table)
6. headerless answers (code without ### REPLACE) → accept raw body

**FINAL RED on deepdiff is CORRECT:** the injected bug is wholesale __init__
corruption (~100 lines) mislabeled as boolean-inversion by pattern_rules.
Rule-guided 17-line windows cannot fix signature corruption — correct
escalation to teacher. LESSON: family LABEL QUALITY gates transfer claims;
verify family by fix-shape, not diff-surface before running tier 0c.

## R8. Hunk placement — RESCUE LADDER PROVEN LIVE
rescue_apply placed a fallback edit at sim=0.90 unambiguous (deepdiff:200).
Same mechanism (R4.1) ready for all tiers.

## R9. CROSS-BUG TRANSFER — PROVEN LIVE 1 Dec

**soupsieve (real pool bug): GREEN by family knowledge alone.** No teacher,
no own-card. The chain, every link measured:
SBFL coverage (374 executed) → discriminating-line subtraction (65) →
pre-filled SEARCH windows → eye corrects content only → multi-anchor
iteration (anchor 0 insufficient, anchor 1 sufficient) → F2P grade green.
Components proven en route: two traceback frame styles parse; coverage JSON
"executed_lines" key; function-FAMILY scoping (disease spans sibling
functions — parse_pseudo_class* family); propagator correctly refuses
when no identical siblings (honest zeros).
deepdiff correctly escalated: mislabeled corruption is NOT a variant —
label quality gates claims (R7).

**THE PAPER CLAIM HAS ITS FIRST LIVE PROOF:**
"memory cards from bug A fix unseen bug B of the same family, free."

## R4. Hunk placement — RESEARCHED 1 Dec

**Key evidence:** the published decomposition (NES 75.6% placement vs 27.7%
content; CoEdPilot 87% line precision vs 41.8% content; "composition gap"
study) says: SUPPLY the location deterministically, let the model own content
— our exact inverted profile. SWE-agent's ACI paper: line-anchored edits +
linter gate win ablations; Agentless: traceback-anchored ±10-line windows
with sticky function scroll; 2026 granularity study: function-level beats
line-level and file-level. Aider DISABLED its fuzzy fallback because strong
models omit lines — the calculus FLIPS at our 0% apply rate.
**ADOPTED (queued):** R4.1 guarded best-match rescue ladder on SR rejection —
SequenceMatcher ±10% window, auto-apply if sim ≥0.8 and unambiguous
(no competitor within 0.05), else near-miss report into reflect loop;
R4.2 traceback-anchored numbered windows into prompts (free — referee
already runs failing tests); R4.3 python `ast` enclosing-function windows
(no tree-sitter needed for Python).

## R5. Difficulty router — RESEARCHED 1 Dec

**Key evidence:** quality of the difficulty SIGNAL is the whole game, not
router math (cascade-routing ICML 2025); ESEM 2026: difficulty predictable
from static features at AUC 0.863 — top SHAP features are PATCH HUNK
STATISTICS (count, fragmentation), not prompt text (AUC 0.59); prompt-only
routing has a proven Bayes error floor (SWE-Router ICML 2026 — +12-15pp from
trajectory conditioning instead); RouterBench 400K-pair study: greedy
empirical-mean / LinUCB ≈ deep RL — no heavy machinery needed; calibration
of thresholds matters more than architecture (Gatekeeper, E-valuator).
**ADOPTED (queued):** R5.1 family-posterior Beta router with per-tier
outcome log (JSONL, additive); day-one = fixed order (guaranteed
non-regression), helps after ~5-10 outcomes/family; R5.2 calibrated
referee-flag gates after ~2 weeks of logs. **REJECTED:** LLM difficulty
judge as a router (log its guess as a feature only); heavy RL routing;
trajectory-conditioned escalation until logs exist.

## R6. Transfer evaluation protocol — RESEARCHED 1 Dec

**Key evidence:** ReasoningBank self-retrieval contamination (GitHub issue
#17 — leave-one-task-out guard is the fix) AND an independent null
replication at n=30×3 — reviewers will demand the guard; LessLeak-Bench:
~9-11% of SWE-bench is pretraining-duplicated — MinHash screen the pool;
AgentKB: retrieved experience must be ADAPTED not replayed (no-refine drop
61.2→55.2); Memp: abstract scripts transfer held-out, raw trajectories
transfer only similar tasks; ExpeL +7 cross-task precedent; power analysis
(arXiv 2611.21515): at n≈39 the minimum resolvable gap is ~18-20pp — report
paired McNemar + Newcombe CIs + pre-registered effect floor, ≥3 seeds.
**ADOPTED (the paper protocol):** two orthogonal holdouts — (1) cross-family
bank as control slice, (2) within-family leave-one-instance-out as the CLAIM
slice; A0-A4/B0-B2 ablation table (teacher-matched budget, distractor bank,
exact-replay arm reported separately, never averaged); canary provenance
audit; patch-similarity stratification (learning-without-replay visible only
below the similarity threshold); MuBench-style mutation-operator families as
the disease taxonomy precedent. This protocol is what the LOIO runs must
follow — no ad-hoc ablations.

## R10. Model composition (qwen+gemma "as one") — RESEARCHED 2 Dec

**Verdict: cross-family weight composition is NOT buildable** (Qwen3.5-4B
hidden ~2560/36L/~151k vocab vs Gemma2-2B 2304/26L/~256k + soft-capping —
fails every axis; mergekit issue #361/#640 confirm cross-family fails in
practice). Self-MoA (arXiv 2502.00674) adds: mixing DIFFERENT models'
outputs underperforms self-ensembling the best one by 6.6% — evidence
AGAINST qwen+gemma output blending. The router (our race tiers) remains
strictly better than every buildable cross-family alternative.

**BUILDABLE, no training — same-family Qwen3.5-4B pair (stock + myron-4b):**
1. mergekit-moe Qwen3MoE: stock = base (attention + 1 expert), myron-4b
   MLPs = 2nd expert, `hidden` gate -> GGUF -> Ollama (1-2 days, pin
   llama.cpp). Preserves both specialties in ONE artifact.
2. TIES/DARE/soup merge: 1 hour, one file, but dilutes specialty.
**REJECTED:** BTX/Drop-Upcycling (20-80B-token routing finetune = training);
franken depth-stacks cross-family (research-only); token surgeon solves
tokenizer mismatch only. Tri-Meru: unverifiable, treat as noise.

Bottom line: router > every buildable composition for quality-per-token;
the MoE artifact is the only route to "one model" with specialty preserved.

## R11. Baked-in retrieval (embedder inside the model) — RESEARCHED 3 Dec

**Question:** can the card-embedder/retriever be baked INTO the model
(NMAFC-in-weights) instead of living beside it in the harness?

**Landscape (live-searched 3 Dec):** RETRO (ICML'22) — retrieval inside the
forward pass via chunked cross-attention, frozen BERT retriever; Atlas
(JMLR'23) — jointly-trained retriever, index refresh ~30% overhead; the
lineage's SOTA is 48B (InstructRetro 2310.07713) — NO sub-4B replication
published. 2025-26 successors: joint retriever+LM fine-tuning (2510.01600),
retrieval-head training via Gumbel-TopK on Mistral-7B (+17 EM LOFT,
2501.08248), Memory-R1 (2508.19828, RL-trained ADD/UPDATE/DELETE at 3-14B),
Re3 (2509.01306, learnable query-aware soft-gating over semantic+temporal).
**Lifecycle twist:** deterministic supersession now published (MemStrata
2606.26511 bi-temporal ledger; Fortunate Recall 2609.10413 — beats
Mem0/MemoryOS on LifecycleBench; TEM 2610.21900 versioned records), but
retrieval that LEARNS lifecycle semantics jointly with the LM is NOT FOUND
as one system — the seam is open. Notably supports our design: cosine
similarity alone is near-chance at staleness detection (0.59 AUROC,
MemStrata) — deterministic gates (ours) over learned rankers (Re3).

**iGPU feasibility:** Intel iGPU LoRA ceiling measured externally at 1.5B
BF16 (7B OOMs before forward); our Iris Xe already runs 4B BF16 (23k
steps/night Nov 8) — above the published ceiling. BERT-class trainable
retriever (~22-110M) is a negligible param add; constraint is engineering
(in-batch negatives, Atlas-style index refresh).

**VERDICT TREE (ranked by expected value):**
1. ADOPTED-NEXT: external store + trainable lifecycle-gated ranker
   (Re3-style soft-gate over semantic+recency; supersession stays
   DETERMINISTIC per MemStrata). Days of work; completes the 3 Dec
   retrieval-v2 (heuristic gates -> learned gates); NMAFC gate-as-router
   claim carries the novelty. Low risk.
2. QUEUED: LoRA-train myron-4b on retrieval-decision traces (Memory-R1
   variant: learn WHEN/WHICH card at 4B). Weeks; moderate novelty; low-med
   risk. Needs the trajectory corpus (harvest first).
3. RESEARCH-RISK: mid-forward-pass retrieval head on 4B (2501.08248
   Gumbel-TopK recipe). First sub-7B instance if it works = headline, but
   high risk + iGPU memory pressure. Only after 1-2 prove the corpus.
4. REJECTED: full RETRO at 4B — no published path, months of training,
   architecture surgery. Do not attempt.

**Bottom line:** "bake the embedder in" splits three ways: gates can be
learned (option 1, next), the card-selection DECISION can be trained into
weights (option 2, queued), retrieval-in-attention can be built (option 3,
high-risk paper 3). The unchanged truth: the STORE stays external — cards
grow nightly without retraining, which is the whole cost thesis.
