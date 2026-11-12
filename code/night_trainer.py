"""night_trainer.py — the living-model loop (v2).

The user's system: a model that gains knowledge locally, every night.

  gate (NMAFC)  ->  curriculum  ->  tiny LoRA training  ->  morning exam
  picks what is   cut to fit     runs unsupervised,        promotes or
  still true      the budget     checkpoint/resume         reverts the patch

Works on both lanes:
  CPU  — proven: Qwen3-1.7B r=4 q/v, seq 256, batch 1 ~ 9.6 s/step
  XPU  — Iris Xe via torch XPU, needs xpu_patch workarounds (see module)

Usage:
  python night_trainer.py --config night_config.json
  python night_trainer.py --config night_config.json --measure
  python night_trainer.py --config night_config.json --dry-run
  python night_trainer.py --config night_config.json --device cpu   (override)

Design notes
------------
- One passage per line of curriculum JSONL (`{"text": ...}`); lessons are
  packed to `seq`-token blocks with EOS separators, batch 1.
- Checkpoint = peft save_pretrained + opt.pt + resume.json. AdamW state
  saved too, so resume continues the optimizer exactly.
- The governor measures REAL s/step on THIS machine with a probe before
  every run: steps_budget = night_minutes*60 / s_step.
- On XPU the model's weights live in ONE flat fp16 buffer (xpu_patch) —
  small .to(xpu) allocs fragment the shared-memory map and OOM.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import xpu_patch  # sets SYCL_UR_USE_LEVEL_ZERO_V2 etc. when XPU is picked

import torch
from torch.utils.data import DataLoader, Dataset


# ---------------------------------------------------------------- curriculum


class LessonDataset(Dataset):
    """Packs lesson texts into fixed-length token blocks (batch 1 slices)."""

    def __init__(self, lessons_dir: str, tok, seq: int, seed: int = 7):
        texts: list[str] = []
        for p in sorted(Path(lessons_dir).glob("*.jsonl")):
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue  # a broken line never kills the night
                text = rec.get("text") or rec.get("lesson") or ""
                if text.strip():
                    texts.append(text.strip())
        if not texts:
            raise SystemExit(f"no lessons found in {lessons_dir}/*.jsonl")
        rng = random.Random(seed)
        rng.shuffle(texts)
        self.blocks: list[list[int]] = []
        buf: list[int] = []
        sep = tok.eos_token_id
        for t in texts:
            ids = tok(t, add_special_tokens=True)["input_ids"]
            buf.extend(ids + [sep])
            while len(buf) >= seq:
                self.blocks.append(buf[:seq])
                buf = buf[seq:]
        if len(buf) > seq // 2:  # keep a meaningful tail block
            buf = buf + [sep] * (seq - len(buf))
            self.blocks.append(buf)
        self.lessons = len(texts)

    def __len__(self) -> int:
        return len(self.blocks)

    def __getitem__(self, i: int) -> dict:
        ids = torch.tensor(self.blocks[i], dtype=torch.long)
        return {"input_ids": ids, "labels": ids.clone()}


# --------------------------------------------------------------------- model


def load_model(cfg: dict, device, dtype):
    """Load + LoRA-wrap + (XPU) patch. Returns (model, base_model)."""
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from peft import LoraConfig, PeftModel, get_peft_model

    tok = AutoTokenizer.from_pretrained(cfg["model"])
    t0 = time.perf_counter()
    model = AutoModelForCausalLM.from_pretrained(
        cfg["model"], dtype=dtype, attn_implementation="eager",
        low_cpu_mem_usage=(device.type == "xpu"))
    model.config.use_cache = False

    lora_dir = Path(cfg["lora_dir"])
    adapter_path = lora_dir / "adapter"
    # Fresh-nightly strategy: resume.json {"step": 0} (written by the night
    # step of nightly_loop after a PROMOTE/REVERT) means start from the bare
    # base model — do NOT load the old adapter weights.
    fresh_nightly = False
    if (lora_dir / "resume.json").exists():
        try:
            fresh_nightly = json.loads(
                (lora_dir / "resume.json").read_text()).get("step", 0) == 0
        except (json.JSONDecodeError, OSError):
            fresh_nightly = False
    if adapter_path.exists() and not fresh_nightly:
        # autocast_adapter_dtype=False on resume too: saved LoRA weights are
        # bf16, and peft's default load would upcast them to fp32 ON XPU
        # (UR 45). Casting on CPU-first is what autocast=False + a later
        # explicit CPU-side cast achieves; simplest is to keep them bf16 —
        # loss stayed finite with bf16 LoRA params in epoch 1.
        model = PeftModel.from_pretrained(model, adapter_path,
                                          is_trainable=True,
                                          autocast_adapter_dtype=False)
        print(f"resuming adapter from {adapter_path}", flush=True)
    else:
        lora = LoraConfig(r=cfg.get("rank", 4),
                          lora_alpha=cfg.get("rank", 4) * 2,
                          lora_dropout=0.0,
                          target_modules=cfg.get(
                              "target_modules", ["q_proj", "v_proj"]),
                          bias="none", task_type="CAUSAL_LM")
        # autocast_adapter_dtype=False: peft would cast LoRA params to fp32,
        # and that .to() dies on XPU (UR 45)
        model = get_peft_model(model, lora, autocast_adapter_dtype=False)

    if device.type == "xpu":
        # PROVEN ORDER (matches igpu_probe.py, measured 8 Nov):
        # 1. peft wrap already happened above, ON CPU (LoRA params are born
        #    fp32 on the module's device — wrapping after the move would
        #    create them on XPU and any dtype cast ON XPU dies UR 45).
        # 2. move_to_xpu_flat skips requires_grad params (the tiny fp32 LoRA
        #    tensors), chunk-allocates the base weights, and moves the LoRA
        #    params individually — all in one call now.
        # 3. apply RoPE/RMSNorm/attention patches LAST (before first fwd).
        # NOTE: never cast dtype ON XPU (p.data.to(dtype) here) — that is
        # UR 45; LoRA params must already be fp32 from the CPU-side wrap.
        xpu_patch.move_to_xpu_flat(model, cfg["model"], device, dtype=dtype)
        xpu_patch.patch_qwen3_xpu(model.get_base_model(),
                                  cfg.get("seq", 256) + 8)
        print("[xpu] workarounds applied "
              "(rope/rmsnorm/xpu_eager/flat-chunks)", flush=True)
    else:
        model.to(device)
    model.train()
    print(f"model ready in {time.perf_counter() - t0:.1f}s", flush=True)
    return model, tok


def make_mask(device, dtype, seq_len: int):
    if device.type == "xpu":
        return xpu_patch.causal_mask(seq_len, dtype, device)
    return None  # CPU: let transformers build it


# --------------------------------------------------------------------- probe


def measure_s_step(model, device, dtype, seq: int, steps: int = 6) -> float:
    """Real seconds-per-step on THIS machine (the governor's core number)."""
    ids = torch.randint(0, 32000, (1, seq), device=device)
    labels = ids.clone()
    mask = make_mask(device, dtype, seq)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],
                            lr=1e-4)
    times = []
    for _ in range(steps):
        t = time.perf_counter()
        loss = xpu_patch.chunked_ce_loss(model, ids, labels, mask)
        loss.backward()
        opt.step()
        opt.zero_grad(set_to_none=True)
        if device.type == "xpu":
            torch.xpu.synchronize()
        times.append(time.perf_counter() - t)
    return sorted(times)[len(times) // 2]  # median


# ---------------------------------------------------------------------- main


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="night_config.json")
    ap.add_argument("--measure", action="store_true",
                    help="governor only: measure and print the nightly budget")
    ap.add_argument("--dry-run", action="store_true",
                    help="plan the night (lessons that fit), train nothing")
    ap.add_argument("--device", default=None,
                    choices=["cpu", "xpu", "cuda"],
                    help="override config device")
    ap.add_argument("--minutes", type=int, default=None,
                    help="override config night_minutes")
    ap.add_argument("--max-steps", type=int, default=None,
                    help="hard cap on training steps (test runs)")
    args = ap.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    if args.device:
        cfg["device"] = args.device
    if args.minutes:
        cfg["night_minutes"] = args.minutes
    lora_dir = Path(cfg["lora_dir"])
    lora_dir.mkdir(parents=True, exist_ok=True)

    device_name = cfg.get("device", "auto")
    if device_name == "cuda" or (device_name == "auto" and
                                 torch.cuda.is_available()):
        device = torch.device("cuda")
    elif device_name == "xpu" or (device_name == "auto" and
                                  hasattr(torch, "xpu") and
                                  torch.xpu.is_available()):
        xpu_patch.apply_env()
        device = torch.device("xpu")
    else:
        torch.set_num_threads(os.cpu_count() or 8)
        device = torch.device("cpu")
    # bf16 on XPU/CUDA: fp16 NaNs the loss (AdamW overflow, no loss scaling on
    # Iris Xe) — bf16 has fp32's range and all 15 ops passed the bf16 smoke
    # test. CPU stays fp32.
    dtype = torch.float32 if device.type == "cpu" else torch.bfloat16
    print(f"device: {device} dtype: {dtype}", flush=True)

    model, tok = load_model(cfg, device, dtype)

    ds = LessonDataset(cfg["lessons_dir"], tok, cfg.get("seq", 256))
    print(f"curriculum: {ds.lessons} lessons -> {len(ds)} blocks "
          f"of {cfg.get('seq', 256)} tok", flush=True)

    # ---- governor: what fits in the night?
    s_step = cfg.get("seconds_per_step_override")
    if not s_step:
        s_step = measure_s_step(model, device, dtype, cfg.get("seq", 256))
    budget_s = cfg.get("night_minutes", 120) * 60
    steps_budget = int(budget_s / s_step)
    tokens_budget = steps_budget * cfg.get("seq", 256)
    print("\n==== GOVERNOR ====")
    print(f"s/step: {s_step:.2f}  |  night: {cfg.get('night_minutes', 120)} min")
    print(f"steps that fit: {steps_budget:,}  "
          f"({tokens_budget:,} tokens = ~{tokens_budget // 300} lessons of 300 tok)")
    if len(ds) > steps_budget:
        print(f"curriculum bigger than budget: {len(ds)} blocks > "
              f"{steps_budget} steps -> trainer stops at budget (next "
              f"night resumes)")
    if args.measure or args.dry_run:
        if args.dry_run:
            print(f"DRY RUN: would train {min(len(ds), steps_budget)} blocks")
        return

    # ---- train
    dl = DataLoader(ds, batch_size=1, shuffle=False)  # pre-shuffled by seed
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],
                            lr=cfg.get("lr", 1e-4))
    resume_path = lora_dir / "resume.json"
    fresh_nightly = False
    if resume_path.exists():
        try:
            fresh_nightly = json.loads(
                resume_path.read_text()).get("step", 0) == 0
        except (json.JSONDecodeError, OSError):
            fresh_nightly = False
    start_step = 0
    if resume_path.exists() and not fresh_nightly:
        state = json.loads(resume_path.read_text())
        start_step = state.get("step", 0)
        opt.load_state_dict(torch.load(lora_dir / "opt.pt",
                                       map_location=device,
                                       weights_only=True))
        print(f"resuming from step {start_step}", flush=True)
    elif fresh_nightly:
        print("fresh nightly run: starting from bare base model "
              "(old adapter left in place for reference, not loaded)",
              flush=True)

    ckpt_every = cfg.get("checkpoint_every_steps", 200)
    mask = make_mask(device, dtype, cfg.get("seq", 256))
    t_night = time.perf_counter()
    done = 0
    for i, batch in enumerate(dl):
        step = start_step + i
        if step >= steps_budget:
            print("night budget reached", flush=True)
            break
        if args.max_steps and done >= args.max_steps:
            print(f"--max-steps {args.max_steps} reached (test run)", flush=True)
            break
        # overfit guard: a tiny curriculum seen too many times memorizes and
        # forgets. Stop at max_epochs passes over the blocks (default 15).
        max_epochs = cfg.get("max_epochs", 15)
        if max_epochs and step >= len(ds.blocks) * max_epochs:
            print(f"epoch guard: {max_epochs} passes over "
                  f"{len(ds.blocks)} blocks reached — stopping (overfit guard)",
                  flush=True)
            break
        ids = batch["input_ids"].to(device)
        labels = batch["labels"].to(device)
        loss = xpu_patch.chunked_ce_loss(model, ids, labels, mask)
        loss.backward()
        opt.step()
        opt.zero_grad(set_to_none=True)
        done += 1
        if (i + 1) % 20 == 0:
            el = time.perf_counter() - t_night
            print(f"step {step + 1}: loss {loss.item():.3f} "
                  f"({el / 60:.1f} min elapsed)", flush=True)
        if (i + 1) % ckpt_every == 0:
            model.save_pretrained(lora_dir / "adapter")
            torch.save(opt.state_dict(), lora_dir / "opt.pt")
            resume_path.write_text(json.dumps({"step": step + 1}))
            print(f"  checkpoint @ step {step + 1}", flush=True)

    # final save
    model.save_pretrained(lora_dir / "adapter")
    torch.save(opt.state_dict(), lora_dir / "opt.pt")
    (lora_dir / "resume.json").write_text(json.dumps({"step": start_step + done}))
    print(f"\nNIGHT DONE: {done} steps trained "
          f"({time.perf_counter() - t_night:.0f}s). "
          f"Adapter at {lora_dir / 'adapter'}.")
    print("Next: morning exam (night_examiner.py) decides promote or revert.")


if __name__ == "__main__":
    main()
