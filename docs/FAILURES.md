# FAILURES: the complete honest record

Every failure, waste, dead end, and mistake from the Myron project, as of 2026-11-12.
Written so the next person (or model) does not repeat any of it. Nothing is polished here.
Some of this is Claude's own fault and it says so.

## 1. The grading honesty arc (the biggest problem, still unresolved)

- **Judge saturation.** We built an LLM judge (Azure Kimi-K2.6) to grade bug fixes. It scored
  20/20 on EVERY arm of EVERY exam. It could not discriminate at all. We treated early judge
  green as signal before noticing this. Lesson: an LLM judge that never says no is not a judge.
  It is now a disabled stub in the runners.
- **The logic inversion.** A grader change made 4573 tests pass "green" and we celebrated.
  The change had dropped a `!` and inverted `is_missing_required_ok`; 27 p2p failures were
  being ignored. Honest score at that moment: 0/170. A green suite can be the bug itself.
- **The lenient grader came late.** Closed-book results were 15/40 strict before we built
  `rescore_lenient.py` (gold file basename appears anywhere in the answer). That lifted the
  same outputs to 18/40. We had been grading too strictly and discarding real partial signal.
- **THE BIG ONE (2026-11-12): naming is not solving.** All the celebrated numbers in this
  repo (72.5% on 40 bugs, 76% on 150 bugs) measure "did the model name the right file",
  NOT "does the patch work". We let that number sit next to real solve rates (FrogNano's
  61.5% on SWE-bench Verified, which is test-execution graded) without flagging the gap
  every time. The user paid for 20+ GPU hours partly on this scoreboard before calling it out.
  The execution grader (checkout pre-fix state, apply patch, run failing tests) is still
  unbuilt. It is priority #1.

## 2. Failed training runs and exam attempts

- **Bug-fixer helper v1: 0/100.** Blind prompts (no grounding). The model cannot name code
  it has not seen. Entire run wasted.
- **Bug-fixer helper v2: 0/100** despite grounded prompts. But 5 answers contained real,
  applicable diffs. The wall was hunk placement (where in the file to put the change), not
  idea quality. v3 levers were planned; the box was destroyed before they ran.
- **gen2-clean retrain: negative result.** De-poisoned training data scored 12/110 (k=8),
  zero new union tasks. The earlier 41-task union was a 6-pass union, not one run's skill.
- **Tinker billing 402-blocked** mid-experiment. Lost the run; account blocked.
- **Trajectory SFT exhausted the 1.7B.** Training on agent trajectories (46,705 pairs)
  hit the model's ceiling. The agentic harness loses alone (13/40) but adds the most
  unique bugs (19 on the 150-bug exam). Small models need the harness, not more SFT.
- **Agentic harness v3 smoke was INVALID.** A prompt-truncation bug let file bodies blow
  the prompt past its token cap; transformers truncates the END, chopping the instructions
  and the prefill. v3's numbers were meaningless. Fix: FILE_CAP 3000, TREE_CAP 150,
  grounding[:4000], then v4 was real. `results/failures/hard_results_smoke5_v3.json` is kept.
- **Adapter protocol mismatches:** the model outputs <file> tags instead of READ: lines
  (parser now accepts all forms), degenerate repetition (fixed with no_repeat_ngram_size=3
  and repetition_penalty=1.1), empty FIX answers (fixed with prefill-forced final answer).
- **Adapter_v2 arrived corrupted** on the rented box (scp truncation, md5 mismatch
  fb2384dd vs a73eab10). 20MB chunks also truncated repeatedly. 5MB chunks verified clean
  on first try, every time. If a transfer keeps failing: smaller chunks, not more retries.

## 3. Operational disasters

- **Idle box billing.** The box sat idle for hours while Claude waited on a declined
  upload and did nothing else. The user paid for it and found out later. User's exact
  words included "are you insaneeeeeeeeeeeeeeeeee!!!!!!!!!" and they were right. New rule:
  a rented box either has a running job within 15 minutes or gets flagged for destruction,
  same hour.
- **The OpenRouter leak (~$40).** Benchmarks are supposed to bill Azure only. OpenRouter
  charges hit the user's personal pocket. Root cause: a wrong provider selection. Standing
  rule since: Azure only, cool off and retry on rate limits.
- **Watchdog tailed the wrong log** and reported a dead run as alive.
- **Harness OOMs a 16GB machine** unless run serially. Batch = crash.
- **pkill -f killed its own ssh session** (the pattern matched the ssh command line, exit
  255). Run pkill from inside a script file with `|| true`.
- **pgrep phantom match:** pgrep -f matches its own command line inside ssh; we believed
  an old cloner was still alive when it was dead.
- **big_sweep.sh missing EXAM_FILE env:** all 3 closed-book arms crashed on a default
  path that did not exist on the box. Fixed in cb_sweep.sh with explicit exports.
- **dotenv crash AFTER generation:** the judge import crashed runs after generation but
  before the results file was written (file written only at the end). Lost complete runs.
  Fixed by disabling the judge and (later) incremental saves every 5 rows.
- **Kaggle kernel confusion:** the NMAFC LoCoMo kernel is "new-benchmark-task-ed771",
  not the boostar kernel. Two days of work nearly referenced the wrong notebook.

## 4. Claude's own overclaims and corrections

- Presented the union result as "solving bugs" adjacent, when it measures file naming.
  The user caught it. Do not let a proxy metric inherit the language of the real metric.
- Called the agentic harness results promising on first smoke, then the same harness on
  base (no adapter) LOST to closed-book (13 vs 18). The honest framing appeared only
  after the full sweep: the harness adds diversity, not individual strength.
- Judge 20/20 results were initially reported as a working judge. It was saturation.
- Early "green" grader runs were reported as fixes working. It was the inverted `!`.

## 5. Dead ends (do not retry without new information)

- **ROME/MEMIT for episodic-to-parametric consolidation.** Not the right tool.
- **CPU weight training.** Ruled out (too slow for the consolidation loop).
- **ML judge for grading.** Dead (saturation).
- **Decay gate as retry filter.** Retired; it filtered the wrong thing.
- **NMAFC dual-checkout trap:** two copies of the repo caused provenance confusion;
  pip pointed at the wrong one for days. Verify `import nmafc` origin before trusting runs.
- **Both-arms NMAFC benchmark in one day:** 12h + $10 wall; never schedule both arms in
  a single day.

## 6. What survived all of this (kept, verified)

- The 4-arm union result (76% localization on 150 contamination-free bugs) and the
  diversity finding: arms fail on DIFFERENT bugs; the union is the product.
- v1 adapter > base on every exam so far (best single arm).
- The night loop itself (living loop proven 2026-11-09, positive delta promoted).
- The XPU iGPU training setup (bf16, 1.24 s/step, 23k steps/night, losses finite).
- The operational playbook in README section 5, bought with the disasters above.
