"""Bisect which probe-prefix line burns ~2GB XPU memory before the move."""
import os
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
import torch

STAGE = os.environ.get("STAGE", "0")
print(f"stage {STAGE}", flush=True)

free, total = torch.xpu.mem_get_info()
print(f"start free {free/2**30:.2f}", flush=True)

if STAGE == "1":
    ok = torch.xpu.is_available()
    print("is_available:", ok, flush=True)
    free, _ = torch.xpu.mem_get_info()
    print(f"after is_available: {free/2**30:.2f}", flush=True)

from transformers import AutoModelForCausalLM, AutoTokenizer
tok = AutoTokenizer.from_pretrained("Qwen/Qwen3-1.7B-Base")
free, _ = torch.xpu.mem_get_info()
print(f"after tokenizer: {free/2**30:.2f}", flush=True)

import peft  # noqa: F401
from peft import LoraConfig, get_peft_model
free, _ = torch.xpu.mem_get_info()
print(f"after peft import: {free/2**30:.2f}", flush=True)

model = AutoModelForCausalLM.from_pretrained(
    "Qwen/Qwen3-1.7B-Base", dtype=torch.float16,
    attn_implementation="eager", low_cpu_mem_usage=True)
model.config.use_cache = False
free, _ = torch.xpu.mem_get_info()
print(f"after model load: {free/2**30:.2f}", flush=True)

if STAGE == "2":
    model.gradient_checkpointing_enable()
    free, _ = torch.xpu.mem_get_info()
    print(f"after grad ckpt: {free/2**30:.2f}", flush=True)

import glob
from safetensors import safe_open
snap = None
for c in glob.glob(os.path.expanduser(
        "~/.cache/huggingface/hub/models--Qwen--Qwen3-1.7B-Base/snapshots/*")):
    if os.path.exists(os.path.join(c, "config.json")):
        snap = c
total = 0
for f in sorted(glob.glob(os.path.join(snap, "*.safetensors"))):
    with safe_open(f, framework="pt", device="cpu") as sf:
        for k in sf.keys():
            t = sf.get_tensor(k).to(torch.float16).to("xpu")
            total += t.numel() * 2
            torch.xpu.empty_cache()
free, _ = torch.xpu.mem_get_info()
print(f"MOVED {total/2**30:.2f} GiB; free {free/2**30:.2f}", flush=True)
