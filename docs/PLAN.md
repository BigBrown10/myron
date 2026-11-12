# Boostar - build contract

**One-liner:** the framework is smart, the model stays dumb. Plug any small
model into a Boostar endpoint; the framework's structure (fan-out, self-judging,
tools, heartbeat memory) makes it compete with frontier models on a niche, at
~1/10 the cost, and it gets better run over run.

**Hard rules (locked):**
1. ONE model. No second model, no frontier fallback, no escalation. Every
   mechanism - drafts, judging, lessons, consolidation - calls the same
   plugged-in model. If a feature needs another model, cut the feature.
2. `.env` only for keys. Never hardcode, never commit.
3. memory.json is rewritten whole, atomically (tmp + replace). Never patched
   in place.
4. Benchmarks are reported honestly: name the model, name k, name the cost
   per question. No cherry-picking.

## The target (locked)

**GAIA validation set (165 questions).**
Win = Boostar+4B beats the open-weights leaderboard entries near its size,
and matches or beats at least one frontier entry. Secondary target:
MATH-500 (we must at least reproduce the published 1.5B-beats-GPT-4o result -
if we can't, the framework is broken).

Precedent: DeepSeek-R1-Distill-1.5B + compute-optimal test-time scaling beats
o1-preview on AIME24; Qwen2.5-1.5B + TTS beats GPT-4o on MATH-500
(arXiv 2502.06703). Mechanism = our fan-out + judge. Our additions:
tools (GAIA needs them) + heartbeat memory (novel, nobody has shown
run-over-run improvement from self-written memory on a public benchmark).

## Milestones

- [x] M0: framework core - fanout + judge + tools + 3-tier decay memory
      (this repo, boostar.py)
- [ ] M1: bare-vs-boostar delta on 20 GAIA questions (the product's proof)
- [ ] M2: compute-optimal selector - adaptive k by question difficulty;
      target: same accuracy, >=3x cheaper than fixed-k
- [ ] M3: heartbeat A/B - fresh memory vs. warm memory over 3 runs;
      target: warm > fresh by a measurable margin (the novel claim)
- [ ] M4: MCP server skin - any coding agent can plug in
- [ ] M5: full 165-question validation run + leaderboard comparison
- [ ] M6: r/LocalLLaMA post + arXiv preprint

## Cost guard

Each GAIA question: k=5 drafts + 1 judge + 1 lesson ≈ 7 calls x ~1k tokens.
165 questions ≈ ~1.2M tokens ≈ a few dollars on a 4B. Before any full run,
quote the exact price from the provider's pricing page and write it here.
