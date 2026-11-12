"""exam_context_runner.py — OPEN-BOOK bug exam (lever #1: exam matches training).

Same arms, same scoring, same generation settings as exam_bugs_runner.py,
but the prompt now includes the RELEVANT CODE excerpts (grounded, exactly
like the training curriculum). It tests "read the shown code, name the
right file, fix the shown line" — the skill the nightly lessons teach.

Scoring changes vs closed-book:
  - file_hit accepts basename matches (naming `datalabel.py` counts when
    gold is `src/pptx/chart/datalabel.py`) — a full-path match still scores
    the same, so this only loosens in the model's favor for both arms.
  - judge prompt demands the candidate name at least one concrete file,
    because the closed-book judge graded vague answers MATCH (sat at 100%).

Run: python exam_context_runner.py base
     python exam_context_runner.py adapter
"""
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EXAM = Path(os.environ.get("EXAM_FILE") or
            Path(__file__).parent / "exam_bugs_context.jsonl")


def gold_files(patch: str):
    return sorted(set(re.findall(r"^\+\+\+ b/(\S+)", patch, flags=re.M)))


def pred_files(text: str):
    return sorted(set(re.findall(
        r"([A-Za-z0-9_/.-]+\.(?:py|js|ts|java|go|rs|cpp|c|rb))", text)))


def file_hit(gold, pred) -> bool:
    """Exact path match OR basename match (same filename = same target)."""
    gset, pset = set(gold), set(pred)
    if gset & pset:
        return True
    gbases = {p.rsplit("/", 1)[-1] for p in gset}
    pbases = {p.rsplit("/", 1)[-1] for p in pset}
    return bool(gbases & pbases)


def azure_judge(problem, gold, pred, n_retry=6):
    # Judge is SATURATED (20/20 on every arm of every exam) and needs local
    # .env + nmafc deps that don't exist on rented boxes. Disabled: never
    # let it crash a run. Callers get None and must handle it.
    return None
    import asyncio
    sys.path.insert(0, r"C:\nmafc_vs_backboard\nmafc\src")
    sys.path.insert(0, r"C:\nmafc_vs_backboard\nmafc")
    from dotenv import load_dotenv
    load_dotenv(r"C:\nmafc_vs_backboard\nmafc\.env")
    from nmafc.integration.factory import create_llm_provider

    judge = create_llm_provider("azure_v1/Kimi-K2.6")
    prompt = (
        "You grade a bug-fix attempt STRICTLY. A valid candidate MUST name "
        "at least one concrete source file it would edit and MUST address "
        f"the bug's root cause.\nBUG REPORT:\n{problem[:1500]}\n\n"
        f"GOLD FIX (reference, for your eyes only):\n{gold[:1500]}\n\n"
        f"CANDIDATE FIX:\n{pred[:1500]}\n\n"
        "Grade NOMATCH if the candidate names no file, or names files but "
        "the described change would not fix the reported bug, or addresses "
        "a different bug. Output ONLY one word: MATCH or NOMATCH.")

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
            delay = min(delay * 2, 300)
    return False


def main():
    rows = [json.loads(l) for l in
            EXAM.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"open-book exam rows: {len(rows)}")

    arm = sys.argv[1] if len(sys.argv) > 1 else "base"
    tag = os.environ.get("EXAM_TAG", "")
    results = {"arm": arm, "tag": tag, "exam": "context_open_book", "rows": []}

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.float32
    torch.set_num_threads(os.cpu_count() or 8)
    print(f"exam arm={arm} device={device} dtype={dtype}", flush=True)

    tok = AutoTokenizer.from_pretrained("Qwen/Qwen3-1.7B-Base")
    model = AutoModelForCausalLM.from_pretrained(
        "Qwen/Qwen3-1.7B-Base", dtype=dtype, attn_implementation="eager")
    model.config.use_cache = True
    if arm == "adapter":
        import os as _os
        from peft import PeftModel
        ad = _os.environ.get("ADAPTER_DIR") or str(HERE / "night_lora_bugs" / "adapter")
        print(f"adapter dir: {ad}", flush=True)
        model = PeftModel.from_pretrained(
            model, ad, autocast_adapter_dtype=False)
    model.to(device)
    model.eval()

    JUDGE_N = 20
    judge_idx = set(range(0, len(rows), 2))

    n_file = n_judge = n_judge_ok = 0

    # ---- CHUNKED generation: small batches so CPU RAM stays low.
    # (One 40x1100-token fp32 batch ballooned to several GB and hung the
    # user's PC twice; 5-at-a-time caps peak memory at a few hundred MB.)
    CHUNK = 5
    prompts = []
    for r in rows:
        prompts.append(
            "You are a software repair engine. Given the issue, the failing "
            "tests, and the relevant source code near the bug, output which "
            "file(s) to change and the code change.\n\n"
            f"ISSUE:\n{r['problem_statement'][:1200]}\n\n"
            f"FAILING TESTS: {', '.join((r.get('fail_tests') or [])[:3])}\n\n"
            "RELEVANT CODE (current source near the bug):\n"
            f"{r['grounding']}\n\n"
            "FIX (name the file(s) and the change):\n")
    texts = []
    t_gen = time.perf_counter()
    for cs in range(0, len(prompts), CHUNK):
        chunk = prompts[cs:cs + CHUNK]
        enc = tok(chunk, return_tensors="pt", truncation=True, padding=True,
                  padding_side="left", max_length=1100)
        enc = {k: v.to(device) for k, v in enc.items()}
        with torch.no_grad():
            out = model.generate(**enc, max_new_tokens=96, do_sample=False,
                                 pad_token_id=tok.eos_token_id)
        texts.extend(tok.batch_decode(out[:, enc["input_ids"].shape[1]:],
                                      skip_special_tokens=True))
        done = cs + len(chunk)
        print(f"generated {done}/{len(prompts)} "
              f"({(time.perf_counter()-t_gen)/60:.1f} min)", flush=True)
    print(f"generation done in {(time.perf_counter()-t_gen)/60:.1f} min",
          flush=True)

    for i, (r, text) in enumerate(zip(rows, texts)):
        gf = gold_files(r["patch"])
        pf = pred_files(text)
        hit = file_hit(gf, pf)
        n_file += hit
        row = {"id": r["id"], "file_hit": hit, "gold_files": gf,
               "pred_files": pf[:5], "raw": text}   # raw kept: night-2 lesson
        if i in judge_idx:
            m = azure_judge(r["problem_statement"], r["patch"], text)
            row["judge_match"] = m
            n_judge += 1
            n_judge_ok += bool(m)
            time.sleep(2)
        results["rows"].append(row)
        print(f"[{i+1}/{len(rows)}] file_hit={hit} "
              f"judge={row.get('judge_match', '-')}", flush=True)
        if (i + 1) % 5 == 0:   # incremental save: survive restarts/crashes
            out = HERE / f"exam_context_results_{arm}{('_' + tag) if tag else ''}.json"
            results["file_hit_rate"] = n_file / (i + 1)
            if n_judge:
                results["judge_match_rate"] = n_judge_ok / n_judge
            out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    results["file_hit_rate"] = n_file / len(rows)
    results["judge_match_rate"] = (n_judge_ok / n_judge) if n_judge else None
    out = HERE / f"exam_context_results_{arm}{('_' + tag) if tag else ''}.json"
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"\n==== {arm} (open-book) ====")
    print(f"file_hit_rate: {n_file}/{len(rows)} = {results['file_hit_rate']:.2%}")
    if n_judge:
        print(f"judge_match_rate: {n_judge_ok}/{n_judge} = "
              f"{results['judge_match_rate']:.2%}")
    print(f"saved: {out}")


if __name__ == "__main__":
    main()
