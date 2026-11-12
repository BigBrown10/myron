"""traj_trainer_remote.py - SFT on verified gold-patch trajectories (3090).

Standard recipe from the research (SWE-ZERO / SWE-Gym / SWE-RL family):
  - prompt = issue + failing tests + code excerpts (EXACT exam template)
  - completion = the real gold patch that passed the repo's tests
  - LOSS ONLY ON THE COMPLETION (labels=-100 on prompt + padding)
  - completion-soft filtering: drop rows whose completion would be truncated

Robustness: bf16 + sdpa on CUDA, dynamic padding sorted-by-length batches,
checkpoint every N steps with resume, no exotic deps (no flash-attn build).

Usage (on the box): python traj_trainer_remote.py --config night_config_traj.json
"""
import argparse
import json
import math
import os
import random
import time
from pathlib import Path

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import torch
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModelForCausalLM, AutoTokenizer
from peft import LoraConfig, get_peft_model

DATA = "/workspace/traj_sft.jsonl"  # override via config "data"
MAX_LEN = 1800           # prompt+completion token cap (drops truncation noise)
WARMUP = 100


class TrajDataset(Dataset):
    def __init__(self, path, tok):
        self.rows = []
        n_drop = 0
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                p_ids = tok(r["prompt"], add_special_tokens=False)["input_ids"]
                c_ids = tok(r["completion"], add_special_tokens=False)["input_ids"]
                c_ids = c_ids + [tok.eos_token_id]
                if len(p_ids) + len(c_ids) > MAX_LEN:
                    n_drop += 1
                    continue
                self.rows.append((p_ids, c_ids))
        # sort by length for tight batches, keep a shuffled copy order
        self.rows.sort(key=lambda rc: len(rc[0]) + len(rc[1]))
        print(f"dataset: {len(self.rows)} rows kept, {n_drop} dropped "
              f"(> {MAX_LEN} tok)", flush=True)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        p, c = self.rows[i]
        ids = p + c
        labels = [-100] * len(p) + c
        return {"input_ids": ids, "labels": labels}


def collate(batch, pad_id):
    maxlen = max(len(b["input_ids"]) for b in batch)
    input_ids, labels, attn = [], [], []
    for b in batch:
        n = len(b["input_ids"])
        pad = maxlen - n
        input_ids.append(b["input_ids"] + [pad_id] * pad)
        labels.append(b["labels"] + [-100] * pad)
        attn.append([1] * n + [0] * pad)
    return {"input_ids": torch.tensor(input_ids),
            "labels": torch.tensor(labels),
            "attention_mask": torch.tensor(attn)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="night_config_traj.json")
    ap.add_argument("--max-steps", type=int, default=None)
    args = ap.parse_args()
    cfg = json.loads(Path(args.config).read_text())
    global DATA, MAX_LEN
    DATA = cfg.get("data", DATA)
    MAX_LEN = cfg.get("max_len", MAX_LEN)

    tok = AutoTokenizer.from_pretrained(cfg["model"])
    model = AutoModelForCausalLM.from_pretrained(
        cfg["model"], dtype=torch.bfloat16, attn_implementation="sdpa")
    model.config.use_cache = False
    lora = LoraConfig(r=cfg.get("rank", 16), lora_alpha=cfg.get("rank", 16) * 2,
                      lora_dropout=0.0,
                      target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                                      "gate_proj", "up_proj", "down_proj"],
                      bias="none", task_type="CAUSAL_LM")
    model = get_peft_model(model, lora)
    # OOM fix (measured twice on the 3090 Ti): logits at 151k vocab dominate
    # memory. Gradient checkpointing drops activation memory to ~0 (fine here:
    # only LoRA trains, base is frozen -> no base gradients).
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model.cuda()
    model.train()
    model.print_trainable_parameters()

    ds = TrajDataset(DATA, tok)
    # token-budget batches: consecutive sorted rows -> tight padding, and
    # the batch SIZE adapts so maxlen*count stays under the GPU budget
    # (Qwen3's 151k vocab makes logits ~9GB per 8x1800 batch -> OOM).
    budget = cfg.get("token_budget", 9000)
    batches = []
    cur = []
    cur_max = 0
    for i, (p, c) in enumerate(ds.rows):
        ln = len(p) + len(c)
        new_max = max(cur_max, ln)
        if cur and new_max * (len(cur) + 1) > budget:
            batches.append(cur)
            cur, cur_max = [i], ln
        else:
            cur.append(i)
            cur_max = new_max
    if cur:
        batches.append(cur)
    accum = cfg.get("grad_accum", 2)  # optimizer steps every `accum` batches

    ckpt_dir = Path("/workspace/ckpt")
    ckpt_dir.mkdir(exist_ok=True)
    resume_path = ckpt_dir / "resume.json"
    start_step = 0
    if resume_path.exists():
        try:
            start_step = json.loads(resume_path.read_text()).get("step", 0)
            if start_step:
                from peft import PeftModel
                model = PeftModel.from_pretrained(
                    AutoModelForCausalLM.from_pretrained(
                        cfg["model"], dtype=torch.bfloat16,
                        attn_implementation="sdpa"),
                    ckpt_dir / "adapter", is_trainable=True)
                model.cuda().train()
                print(f"resumed adapter from step {start_step}", flush=True)
        except Exception as e:
            print(f"resume failed ({e}) - starting fresh", flush=True)
            start_step = 0

    opt = torch.optim.AdamW(
        [p for p in model.parameters() if p.requires_grad],
        lr=cfg.get("lr", 1e-4))

    minutes = cfg.get("night_minutes", 480)
    t0 = time.perf_counter()
    step = start_step
    done_epochs = 0
    budget_s = minutes * 60
    rng = random.Random(7)

    while True:  # epochs
        order = list(range(len(batches)))
        rng.shuffle(order)
        for bi in order:
            step += 1
            if step <= start_step:
                continue  # fast-skip already-trained steps (batch order fixed by seed)
            batch = collate([ds[j] for j in batches[bi]], tok.pad_token_id or tok.eos_token_id)
            batch = {k: v.cuda() for k, v in batch.items()}
            loss = model(**batch).loss / accum
            loss.backward()
            if step % accum == 0:
                opt.step()
                opt.zero_grad(set_to_none=True)
            if step % 50 == 0:
                el = time.perf_counter() - t0
                print(f"step {step} loss {loss.item()*accum:.4f} "
                      f"({el/60:.1f} min elapsed, "
                      f"{el/(step-start_step):.2f} s/step)", flush=True)
            if step % cfg.get("checkpoint_every_steps", 500) == 0:
                model.save_pretrained(ckpt_dir / "adapter")
                resume_path.write_text(json.dumps({"step": step}))
                print(f"  ckpt @ {step}", flush=True)
            if args.max_steps and (step - start_step) >= args.max_steps:
                print("max-steps reached", flush=True)
                break
            if time.perf_counter() - t0 > budget_s:
                print("time budget reached", flush=True)
                break
        done_epochs += 1
        print(f"epoch {done_epochs} complete ({step} steps total)", flush=True)
        if time.perf_counter() - t0 > budget_s:
            break
        if cfg.get("max_epochs") and done_epochs >= cfg["max_epochs"]:
            print("max epochs reached", flush=True)
            break
        if args.max_steps and (step - start_step) >= args.max_steps:
            break

    model.save_pretrained("/workspace/adapter_final")
    resume_path.write_text(json.dumps({"step": step, "done": True}))
    print(f"TRAINING DONE: {step} steps, "
          f"{(time.perf_counter()-t0)/60:.1f} min", flush=True)


if __name__ == "__main__":
    main()
