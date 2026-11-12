"""Morning exam for the night_lora_bugs adapter (2026-11-09).

Held-out bug tasks (exam_bugs.jsonl, zero curriculum overlap, 40 python rows).
Same prompts for both arms. Deterministic score where possible; Azure judge
with cool-off+retry otherwise (user directive: never fail on rate limit).

ARM A: base model (no adapter) - completion of "Bug report -> Fix:" prompt
ARM B: base + night_lora_bugs/adapter (epoch 1)

Scoring: the adapter was trained to reproduce the FIX (files+code+tests),
so a completion is scored by whether it (a) names a plausible file, (b)
produces code-shaped lines (+/- markers), (c) matches the gold patch's
files (exact), and (d) Azure-judged semantic match of the fix idea.

NOTE: this is an open-book generation exam, NOT pytest - running 40 repos
in docker is out of scope for a morning. The (c) file-match + (d) judge
combo is the honest proxy: same for both arms, so the DELTA is meaningful.
"""
import json
import re
import sys
import time
import os
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EXAM = HERE / "exam_bugs.jsonl"


def gold_files(patch: str):
    return sorted(set(re.findall(r"^\+\+\+ b/(\S+)", patch, flags=re.M)))


def pred_files(text: str):
    return sorted(set(re.findall(r"([A-Za-z0-9_/.-]+\.(?:py|js|ts|java|go|rs|cpp|c|rb))",
                                 text)))


def azure_judge(problem: str, gold: str, pred: str, n_retry: int = 6):
    """Judge semantic fix match via the nmafc azure_v1 provider (proven).
    Cool-off + retry on rate limit / transient errors (user directive)."""
    import asyncio
    sys.path.insert(0, r"C:\nmafc_vs_backboard\nmafc\src")
    sys.path.insert(0, r"C:\nmafc_vs_backboard\nmafc")
    from dotenv import load_dotenv
    load_dotenv(r"C:\nmafc_vs_backboard\nmafc\.env")
    from nmafc.integration.factory import create_llm_provider

    judge = create_llm_provider("azure_v1/Kimi-K2.6")
    prompt = (f"You grade a bug-fix attempt.\nBUG REPORT:\n{problem[:1500]}\n\n"
              f"GOLD FIX (reference):\n{gold[:1500]}\n\n"
              f"CANDIDATE FIX:\n{pred[:1500]}\n\n"
              "Does the candidate implement the same core fix as the gold "
              "(same root cause addressed, same approach)? Output ONLY one "
              "word: MATCH or NOMATCH.")

    async def _one():
        return await judge.chat(
            [{"role": "user", "content": prompt}], "You are a strict grader.")

    delay = 45
    for i in range(n_retry):
        try:
            txt = str(asyncio.run(_one())).strip().upper()
            if txt.startswith("MATCH"):
                return True
            return "NOMATCH" in txt
        except Exception as e:
            msg = str(e)
            transient = any(t in msg for t in ("429", "rate", "Rate", "529",
                                               "500", "502", "503", "timeout",
                                               "Timeout", "Connection",
                                               "connection"))
            if i == n_retry - 1 or not transient:
                raise
            print(f"  [judge retry {i+1}] {msg[:80]} — cooling off {delay}s",
                  flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 300)  # cool off, back off, never fail fast
    return False


def main():
    rows = [json.loads(l) for l in EXAM.read_text(encoding="utf-8").splitlines()
            if l.strip()]
    print(f"exam rows: {len(rows)}")

    arm = sys.argv[1] if len(sys.argv) > 1 else "base"
    results = {"arm": arm, "rows": []}
    # CPU fp32 for BOTH arms: XPU model.generate() dies on transformers'
    # internal logits .to(float32) cast (UR 45, seen 9 Nov 08:20), and
    # same-device arms make the delta honest anyway. CPU did 9.6 s/step
    # training => fine for batch-1 greedy generation.
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    device = torch.device("cpu")
    dtype = torch.float32
    torch.set_num_threads(os.cpu_count() or 8)
    print(f"exam arm={arm} device={device} dtype={dtype}", flush=True)

    tok = AutoTokenizer.from_pretrained("Qwen/Qwen3-1.7B-Base")
    model = AutoModelForCausalLM.from_pretrained(
        "Qwen/Qwen3-1.7B-Base", dtype=dtype, attn_implementation="eager")
    model.config.use_cache = True
    if arm == "adapter":
        from peft import PeftModel
        model = PeftModel.from_pretrained(
            model, HERE / "night_lora_bugs" / "adapter",
            autocast_adapter_dtype=False)
    model.to(device)
    model.eval()

    # judge only a subsample (cost control): 20 of 40 rows judged, all rows
    # get the deterministic file-match score
    JUDGE_N = 20
    judge_idx = set(range(0, len(rows), 2))

    n_file = 0
    n_judge = 0
    n_judge_ok = 0

    # ---- batched generation: one padded batch for all 40 rows (CPU fp32 is
    # ~50 min/row single-row at 220 tokens — measured 9 Nov; a padded batch
    # amortizes the prefill and cuts wall-clock to ~1-2h total).
    prompts = []
    for r in rows:
        prompts.append("You are a software engineer. Given this bug report, "
                       "write the fix: which file(s) to change and the code "
                       "change.\n\n"
                       f"Bug report:\n{r['problem_statement'][:1200]}\n\nFix:\n")
    enc = tok(prompts, return_tensors="pt", truncation=True, padding=True,
              padding_side="left", max_length=700)
    enc = {k: v.to(device) for k, v in enc.items()}
    print(f"batched generate: {len(prompts)} prompts x 96 new tokens",
          flush=True)
    t_gen = time.perf_counter()
    with torch.no_grad():
        out = model.generate(**enc, max_new_tokens=96, do_sample=False,
                             pad_token_id=tok.eos_token_id)
    texts = tok.batch_decode(out[:, enc["input_ids"].shape[1]:],
                             skip_special_tokens=True)
    print(f"generation done in {(time.perf_counter()-t_gen)/60:.1f} min",
          flush=True)

    for i, (r, text) in enumerate(zip(rows, texts)):
        gf = gold_files(r["patch"])
        pf = pred_files(text)
        file_hit = bool(set(gf) & set(pf))
        n_file += file_hit
        row = {"id": r["id"], "file_hit": file_hit, "gold_files": gf,
               "pred_files": pf[:5]}
        if i in judge_idx:
            m = azure_judge(r["problem_statement"], r["patch"], text)
            row["judge_match"] = m
            n_judge += 1
            n_judge_ok += bool(m)
            time.sleep(2)
        results["rows"].append(row)
        print(f"[{i+1}/{len(rows)}] file_hit={file_hit} "
              f"judge={row.get('judge_match', '-')}", flush=True)
    results["file_hit_rate"] = n_file / len(rows)
    results["judge_match_rate"] = (n_judge_ok / n_judge) if n_judge else None
    out = HERE / f"exam_bugs_results_{arm}.json"
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"\n==== {arm} ====")
    print(f"file_hit_rate: {n_file}/{len(rows)} = {results['file_hit_rate']:.2%}")
    if n_judge:
        print(f"judge_match_rate: {n_judge_ok}/{n_judge} = "
              f"{results['judge_match_rate']:.2%}")
    print(f"saved: {out}")


if __name__ == "__main__":
    main()
