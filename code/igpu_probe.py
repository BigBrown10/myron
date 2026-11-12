"""iGPU (Iris Xe via DirectML) LoRA training probe.

Measures real seconds-per-step for a tiny LoRA (r=4, q/v only) on a Qwen3
model, so the nightly trainer can compute its lesson budget. No dataset
dependency: one fixed short passage, repeated forward/backward/step.

Usage:
  python igpu_probe.py --model Qwen/Qwen3-4B-Base --steps 8 --seq 256
  python igpu_probe.py --model Qwen/Qwen3-1.7B-Base --cpu   (fallback lane)
"""

from __future__ import annotations

import argparse
import os
import time

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import torch


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen3-4B-Base")
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--seq", type=int, default=256)
    ap.add_argument("--rank", type=int, default=4)
    ap.add_argument("--cpu", action="store_true", help="force CPU lane")
    ap.add_argument("--no-grad-ckpt", action="store_true")
    ap.add_argument("--dtype", default=None, choices=["fp16", "bf16", "fp32"],
                    help="override compute dtype (default: bf16 on iGPU, fp32 on CPU)")
    args = ap.parse_args()

    device = None
    if not args.cpu:
        # NOTE: no torch_directml import here — importing it creates a second
        # GPU context that silently eats ~2GB of the shared 6.94GB and makes
        # the 1.7B load OOM at 2.2GB. XPU only.
        if hasattr(torch, "xpu") and torch.xpu.is_available():
            device = torch.device("xpu")
            print("device: torch.xpu (native Intel GPU)", flush=True)
        else:
            print("no XPU -> CPU fallback", flush=True)
    if device is None:
        device = torch.device("cpu")
        torch.set_num_threads(os.cpu_count() or 8)
        print(f"device: CPU ({torch.get_num_threads()} threads)", flush=True)

    from transformers import AutoModelForCausalLM, AutoTokenizer
    from peft import LoraConfig, get_peft_model

    t0 = time.perf_counter()
    if device.type == "xpu":
        dtype = torch.float16 if args.dtype == "fp16" else torch.bfloat16 \
            if args.dtype == "bf16" else torch.bfloat16  # default: bf16
    elif args.dtype == "fp32":
        dtype = torch.float32
    elif args.dtype == "fp16":
        dtype = torch.float16
    else:
        dtype = torch.float32 if device.type == "cpu" else torch.bfloat16
    model = AutoModelForCausalLM.from_pretrained(
        args.model,
        dtype=dtype,
        attn_implementation="eager",  # sdpa/sdpa-paged not reliable off CUDA
        low_cpu_mem_usage=True,  # XPU shared-mem box: no full CPU staging copy
    )
    model.config.use_cache = False
    if not args.no_grad_ckpt:
        model.gradient_checkpointing_enable()
    # XPU OOM workaround: many small .to(xpu) allocs fragment the iGPU's
    # shared-memory map — a lone 3GB tensor allocates fine but the same bytes
    # as 200 weights OOM at ~2.2GB. So: allocate ONE flat fp16 buffer, copy
    # every weight into a slice of it, and hand the model views.
    # LoRA wrap FIRST, while everything is still on CPU: peft creates the
    # adapter params on the module's device, so wrapping after the move
    # would create them on XPU and any later dtype cast would hit UR 45.
    # Wrapped-on-CPU, LoRA params are fp32-on-CPU; the base weights get
    # flat-moved below, and the tiny LoRA params move individually after.
    lora = LoraConfig(
        r=args.rank, lora_alpha=args.rank * 2, lora_dropout=0.0,
        target_modules=["q_proj", "v_proj"], bias="none",
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, lora, autocast_adapter_dtype=False)

    if device.type == "xpu":
        import xpu_patch
        xpu_patch.move_to_xpu_flat(model, args.model, device, dtype=dtype)
    # XPU workaround 2: Qwen3RotaryEmbedding does position_ids.float() and a
    # bf16 matmul on the GPU (UR error 45 on Iris Xe). RoPE cos/sin depend ONLY
    # on position_ids, so precompute them on CPU once and monkey-patch the
    # forward to serve the cached tables. Exact same math as upstream.
    _base = model.get_base_model() if hasattr(model, "get_base_model") else model
    _rope = _base.model.rotary_emb
    _seq_cap = args.seq + 8

    def _rope_cpu_forward(x, position_ids):
        cos_cached = getattr(_rope, "_cpu_cos", None)
        if cos_cached is None or cos_cached.shape[1] < position_ids.shape[-1]:
            with torch.no_grad():
                inv = _rope.inv_freq[None, :, None].float().cpu()    # (1, hd/2, 1)
                pos = torch.arange(_seq_cap, dtype=torch.float32)[None, None, :]
                freqs = (inv @ pos).transpose(1, 2)                  # (1, cap, hd/2)
                emb = torch.cat((freqs, freqs), dim=-1)
                _rope._cpu_cos = emb.cos() * _rope.attention_scaling
                _rope._cpu_sin = emb.sin() * _rope.attention_scaling
        sl = slice(0, position_ids.shape[-1])
        cos = _rope._cpu_cos[:, sl].to(dtype=x.dtype, device=x.device)
        sin = _rope._cpu_sin[:, sl].to(dtype=x.dtype, device=x.device)
        return cos, sin

    _rope.forward = _rope_cpu_forward

    # XPU workaround 4: dtype casts (.to(fp32)) die with UR error 45 on Iris
    # Xe (isolate-confirmed in xpu_ops_smoke.py). Qwen3RMSNorm upcasts to
    # fp32 internally — patch it to compute in the model's own dtype.
    import types
    from transformers.models.qwen3.modeling_qwen3 import Qwen3RMSNorm

    def _rmsnorm_no_cast(self, hidden_states):
        # upstream Qwen3RMSNorm minus the two dtype casts (they die on XPU)
        variance = hidden_states.pow(2).mean(-1, keepdim=True)
        hidden_states = hidden_states * torch.rsqrt(
            variance + self.variance_epsilon)
        return self.weight * hidden_states

    for layer in _base.model.layers:
        ln = layer.input_layernorm
        ln.forward = types.MethodType(_rmsnorm_no_cast, ln)
        layer.post_attention_layernorm.forward = types.MethodType(
            _rmsnorm_no_cast, layer.post_attention_layernorm)
        # Qwen3 attention carries its own q_norm / k_norm RMSNorms
        if hasattr(layer.self_attn, "q_norm"):
            layer.self_attn.q_norm.forward = types.MethodType(
                _rmsnorm_no_cast, layer.self_attn.q_norm)
            layer.self_attn.k_norm.forward = types.MethodType(
                _rmsnorm_no_cast, layer.self_attn.k_norm)
    _base.model.norm.forward = types.MethodType(_rmsnorm_no_cast,
                                                _base.model.norm)

    # XPU workaround 5: eager_attention does softmax(dtype=fp32).to(q.dtype)
    # — another hidden fp32 cast that dies with UR error 45. Register a
    # cast-free attention under its own name and switch the model to it
    # (patching the eager function itself does nothing — it's a default arg).
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
    import torch.nn.functional as _F

    def _xpu_eager_attn(module, query, key, value, attention_mask,
                        scaling, dropout=0.0, **kwargs):
        # upstream qwen3 eager_attention_forward minus the fp32 softmax cast
        key_states = key.repeat_interleave(module.num_key_value_groups, dim=1)
        value_states = value.repeat_interleave(
            module.num_key_value_groups, dim=1)
        attn_weights = torch.matmul(query, key_states.transpose(2, 3)) * scaling
        if attention_mask is not None:
            causal_mask = attention_mask[:, :, :, : key_states.shape[-2]]
            attn_weights = attn_weights + causal_mask
        attn_weights = _F.softmax(attn_weights, dim=-1)   # no dtype= cast
        attn_weights = _F.dropout(attn_weights, p=dropout,
                                  training=module.training)
        attn_output = torch.matmul(attn_weights, value_states)
        attn_output = attn_output.transpose(1, 2).contiguous()
        return attn_output, None

    ALL_ATTENTION_FUNCTIONS["xpu_eager"] = _xpu_eager_attn
    _base.config._attn_implementation = "xpu_eager"

    model.train()
    tok = AutoTokenizer.from_pretrained(args.model)
    print(f"loaded+peft in {time.perf_counter() - t0:.1f}s", flush=True)

    n_train = sum(p.numel() for p in model.parameters() if p.requires_grad)
    print(f"trainable params: {n_train/1e6:.2f}M (r={args.rank}, q/v)",
          flush=True)

    passage = ("Maria moved to Leeds in March after she finished her degree. "
               "She works at the hospital on Tuesdays and Thursdays. "
               "Her brother Alex still lives in Bristol with their dog Milo. "
               ) * 20
    enc = tok(passage, return_tensors="pt",
              truncation=True, max_length=args.seq)
    input_ids = enc["input_ids"].to(device)
    labels = input_ids.clone()
    # XPU workaround 3: eager-mask creation does torch.where(0.0/min on XPU)
    # which dies with UR_RESULT_ERROR_UNKNOWN on Iris Xe, and packed-sequence
    # detection dies with UR error 45. Build the 4D float causal mask on CPU
    # and pass it directly — transformers returns a 4D mask as-is.
    seq_len = input_ids.shape[1]
    min_dtype = torch.finfo(dtype).min
    causal_2d = torch.triu(torch.full((seq_len, seq_len), min_dtype,
                                      dtype=dtype), diagonal=1)
    attention_mask = causal_2d[None, None].to(device)

    opt = torch.optim.AdamW(
        [p for p in model.parameters() if p.requires_grad], lr=1e-4)

    def _loss(input_ids, labels, attention_mask):
        # DirectML workarounds (microsoft/DirectML#387/#727/#740):
        # - ForCausalLMLoss pads int64 labels (aten::constant_pad_nd) which
        #   fails graph compile in backward -> slice-shift instead of pad.
        # - MIXED-DTYPE GRAPHS SILENTLY ZERO GRADIENTS: fp16 leaf -> fp32
        #   intermediate (any .float() cast) loses all gradient through
        #   div/softmax backward on 0.2.5.dev240914 (measured 8 Nov: fp32
        #   softmax grad 0.0, pure-fp16 grad 0.005). So the whole loss must
        #   stay in the model's dtype — NO .float() anywhere.
        # - Chunked CE keeps graphs small enough to compile.
        out = model(input_ids=input_ids, attention_mask=attention_mask)
        shift_logits = out.logits[:, :-1, :]
        shift_labels = labels[:, 1:]
        ce = None
        flat_logits = shift_logits.reshape(-1, shift_logits.size(-1))
        flat_labels = shift_labels.reshape(-1)
        chunk = 64
        for s in range(0, flat_labels.numel(), chunk):
            part = torch.nn.functional.cross_entropy(
                flat_logits[s:s + chunk], flat_labels[s:s + chunk],
                reduction="sum")
            ce = part if ce is None else ce + part
        return ce / flat_labels.numel()

    # warmup: 1 un-timed step compiles/kernels/warms the device
    times = []
    for i in range(args.steps):
        t = time.perf_counter()
        loss = _loss(input_ids, labels, attention_mask)
        loss.backward()
        opt.step()
        opt.zero_grad(set_to_none=True)
        times.append(time.perf_counter() - t)
        print(f"step {i+1}/{args.steps}: {times[-1]:.2f}s "
              f"(loss {loss.item():.3f})", flush=True)

    import statistics as st

    med = st.median(times)
    night_seconds = 8 * 3600
    print("\n==== VERDICT ====")
    print(f"model={args.model} device={device.type} seq={args.seq} "
          f"r={args.rank}")
    print(f"median s/step: {med:.2f}")
    print(f"steps in an 8h night: {int(night_seconds / med):,}")
    print(f"steps in a 2h window: {int(2 * 3600 / med):,}")


if __name__ == "__main__":
    main()
