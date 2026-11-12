"""xpu_patch.py - every Iris Xe workaround in one place.

Shared by igpu_probe.py and night_trainer.py. Order of use:

    import xpu_patch
    xpu_patch.apply_env()          # BEFORE any torch.xpu call
    device = torch.device("xpu")
    ... load model on CPU (fp16, eager, low_cpu_mem_usage=True) ...
    model = get_peft_model(model, lora, autocast_adapter_dtype=False)
        # WRAP ON CPU FIRST (see move_to_xpu_flat docstring)
    xpu_patch.move_to_xpu_flat(model, model_name, device)
    xpu_patch.patch_qwen3_xpu(base_model, seq_cap)
    mask = xpu_patch.causal_mask(seq_len, dtype, device)   # pass to model()
"""

from __future__ import annotations

import os
import types


def apply_env() -> None:
    """Must run before the first torch.xpu call.

    SYCL_UR_USE_LEVEL_ZERO_V2 is THE critical one: the default Level Zero v1
    adapter on driver 32.0.101.7092 is broken - ops pass then the device is
    lost. Under the v2 adapter all ops work in fp16 and bf16 (measured
    8 Nov, xpu_ops_smoke2.py: 15/15 OK both dtypes, real gradients flow).
    """
    os.environ.setdefault("OverrideDefaultFP64Settings", "1")
    os.environ.setdefault("IGC_EnableDPEmulation", "1")
    os.environ.setdefault("SYCL_UR_USE_LEVEL_ZERO_V2", "1")


CHUNK_ELEMS = 400 * 2**20  # 0.8 GB in fp16 elements


def move_to_xpu_flat(model, model_name: str, device, dtype=None) -> None:
    import torch
    if dtype is None:
        dtype = torch.float16  # bf16 callers pass it explicitly
    """Replace .to(xpu): chunked flat fp16 buffers + weight views.

    CALL THIS ONLY AFTER peft wrap: get_peft_model must run while the model
    is still on CPU (peft creates LoRA params on the module's device, and
    dtype casts ON XPU die with UR error 45). This function then moves the
    BASE weights only (requires_grad params are skipped - they are the tiny
    fp32 LoRA tensors, which move individually afterwards with plain .to()).

    Many small .to(xpu) allocs fragment the iGPU's shared-memory map - the
    same 3.2GB that allocates fine as one tensor OOMs at ~2.2GB as 200
    weights. The flat buffer is allocated in 0.8GB CHUNKS so a partial GPU
    (another process holding memory) still fits as many chunks as possible.
    Uses named_parameters (state_dict returns detached copies - rebinding
    .data on those never reaches the model).
    """
    import glob
    import torch
    from safetensors import safe_open

    snap = None
    base_name = model_name.split("/")[-1]
    for c in glob.glob(os.path.expanduser(
            f"~/.cache/huggingface/hub/models--*{base_name}*/snapshots/*")):
        if os.path.exists(os.path.join(c, "config.json")):
            snap = c
            break
    if snap is None:
        raise RuntimeError(f"no local snapshot for {model_name}")

    base_params = {k: p for k, p in model.named_parameters()
                   if not p.requires_grad}
    sizes = {k: p.numel() for k, p in base_params.items()}
    total_numel = sum(sizes.values())
    print(f"[xpu] {len(base_params)} base params, "
          f"{total_numel * 2 / 2**30:.2f} GiB", flush=True)

    # safetensors keys are checkpoint names ("model.layers..."), but after a
    # peft wrap named_parameters carry the "base_model.model." prefix, and
    # wrapped q_proj/v_proj weights gain ".base_layer" before ".weight".
    # Alias so every checkpoint spelling finds its parameter.
    def _alias(k: str):
        p = base_params.get(k)
        if p is not None:
            return p, sizes[k]
        p = base_params.get("base_model.model." + k)
        if p is not None:
            return p, sizes["base_model.model." + k]
        p = base_params.get("base_model.model." + k[:-7] + ".base_layer.weight") \
            if k.endswith(".weight") else None
        if p is not None:
            return p, sizes["base_model.model." + k[:-7] + ".base_layer.weight"]
        return None, 0

    chunks: list[torch.Tensor] = []
    n_full = total_numel // CHUNK_ELEMS
    for _ in range(n_full):
        chunks.append(torch.empty(CHUNK_ELEMS, dtype=dtype, device=device))
    rem = total_numel - n_full * CHUNK_ELEMS
    if rem:
        chunks.append(torch.empty(rem, dtype=dtype, device=device))
    print(f"[xpu] {len(chunks)} flat chunk(s)", flush=True)

    def _flat_slice(start: int, n: int) -> torch.Tensor:
        """View of n elements at global offset start; may span two chunks
        (returns a tiny concatenated copy in that case)."""
        ci = start // CHUNK_ELEMS
        co = start % CHUNK_ELEMS
        if co + n <= CHUNK_ELEMS:
            return chunks[ci][co:co + n]
        first = CHUNK_ELEMS - co
        head = chunks[ci][co:]
        tail = chunks[ci + 1][:n - first]
        return torch.cat((head, tail))

    off = 0
    moved_params: set[int] = set()   # id(param) for every param a ckpt filled
    for f in sorted(glob.glob(os.path.join(snap, "*.safetensors"))):
        with safe_open(f, framework="pt", device="cpu") as sf:
            for k in sf.keys():
                p, n = _alias(k)
                if p is None:
                    continue
                t = sf.get_tensor(k).to(dtype).reshape(-1)
                _flat_slice(off, n).copy_(t)
                p.data = _flat_slice(off, n).view(p.shape)
                moved_params.add(id(p))
                off += n
    missed = [k for k, p in base_params.items() if id(p) not in moved_params]
    if missed:
        # anything the files didn't carry (e.g. tied lm_head) - tiny, safe
        # to move one by one
        for k in missed:
            base_params[k].data = base_params[k].data.to(device)
        print(f"[xpu] flat buffer {(off * 2) / 2**30:.2f} GiB + "
              f"{len(missed)} stray params moved directly", flush=True)
    else:
        print(f"[xpu] {(off * 2) / 2**30:.2f} GiB weights in flat chunks",
              flush=True)

    # lm_head is tied to embed_tokens in Qwen3 - make sure the tie survived
    emb = model.get_input_embeddings().weight
    if model.lm_head.weight.data.device != emb.device:
        model.lm_head.weight = emb

    # tiny fp32 LoRA params: individual device moves are fine (it's dtype
    # casts ON the device that die with UR 45, not copies)
    n_lora = 0
    for n, p in model.named_parameters():
        if p.requires_grad and p.data.device.type != device.type:
            p.data = p.data.to(device)
            n_lora += 1
    if n_lora:
        print(f"[xpu] {n_lora} LoRA params moved (fp32)", flush=True)


def patch_qwen3_xpu(base_model, seq_cap: int) -> None:
    """RoPE + RMSNorm fixes. Call AFTER LoRA wrap, BEFORE first forward."""
    import torch

    # --- RoPE: upstream does position_ids.float() + matmul on device (UR 45).
    # cos/sin depend only on position_ids -> precompute on CPU once.
    rope = base_model.model.rotary_emb

    def _rope_cpu_forward(x, position_ids):
        cos_cached = getattr(rope, "_cpu_cos", None)
        if cos_cached is None or cos_cached.shape[1] < position_ids.shape[-1]:
            with torch.no_grad():
                inv = rope.inv_freq[None, :, None].float().cpu()  # (1,hd/2,1)
                pos = torch.arange(seq_cap, dtype=torch.float32)[None, None, :]
                freqs = (inv @ pos).transpose(1, 2)               # (1,cap,hd/2)
                emb = torch.cat((freqs, freqs), dim=-1)
                rope._cpu_cos = emb.cos() * rope.attention_scaling
                rope._cpu_sin = emb.sin() * rope.attention_scaling
        sl = slice(0, position_ids.shape[-1])
        cos = rope._cpu_cos[:, sl].to(dtype=x.dtype, device=x.device)
        sin = rope._cpu_sin[:, sl].to(dtype=x.dtype, device=x.device)
        return cos, sin

    rope.forward = _rope_cpu_forward

    # --- RMSNorm: upstream casts to fp32 (UR error 45). Same math, no cast.
    from transformers.models.qwen3.modeling_qwen3 import Qwen3RMSNorm

    def _rmsnorm_no_cast(self, hidden_states):
        variance = hidden_states.pow(2).mean(-1, keepdim=True)
        hidden_states = hidden_states * torch.rsqrt(
            variance + self.variance_epsilon)
        return self.weight * hidden_states

    for layer in base_model.model.layers:
        layer.input_layernorm.forward = types.MethodType(
            _rmsnorm_no_cast, layer.input_layernorm)
        layer.post_attention_layernorm.forward = types.MethodType(
            _rmsnorm_no_cast, layer.post_attention_layernorm)
        if hasattr(layer.self_attn, "q_norm"):
            layer.self_attn.q_norm.forward = types.MethodType(
                _rmsnorm_no_cast, layer.self_attn.q_norm)
            layer.self_attn.k_norm.forward = types.MethodType(
                _rmsnorm_no_cast, layer.self_attn.k_norm)
    base_model.model.norm.forward = types.MethodType(
        _rmsnorm_no_cast, base_model.model.norm)

    # --- Attention: upstream eager does softmax(dtype=fp32).to(q.dtype)
    # (UR 45). Register a cast-free attention and switch to it (patching
    # eager_attention_forward itself does nothing - it's a default arg).
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
    import torch.nn.functional as F

    def _xpu_eager_attn(module, query, key, value, attention_mask,
                        scaling, dropout=0.0, **kwargs):
        key_states = key.repeat_interleave(module.num_key_value_groups, dim=1)
        value_states = value.repeat_interleave(
            module.num_key_value_groups, dim=1)
        attn_weights = torch.matmul(query, key_states.transpose(2, 3)) * scaling
        if attention_mask is not None:
            causal_mask = attention_mask[:, :, :, : key_states.shape[-2]]
            attn_weights = attn_weights + causal_mask
        attn_weights = F.softmax(attn_weights, dim=-1)
        attn_weights = F.dropout(attn_weights, p=dropout,
                                 training=module.training)
        attn_output = torch.matmul(attn_weights, value_states)
        attn_output = attn_output.transpose(1, 2).contiguous()
        return attn_output, None

    ALL_ATTENTION_FUNCTIONS["xpu_eager"] = _xpu_eager_attn
    base_model.config._attn_implementation = "xpu_eager"


def causal_mask(seq_len: int, dtype, device):
    """4D float causal mask built on CPU - transformers returns a 4D mask
    as-is, which skips the eager torch.where(0.0, min) that dies on XPU
    (UR_RESULT_ERROR_UNKNOWN) and the packed-sequence cumsum (UR error 45)."""
    import torch
    min_dtype = torch.finfo(dtype).min
    causal_2d = torch.triu(
        torch.full((seq_len, seq_len), min_dtype, dtype=dtype), diagonal=1)
    return causal_2d[None, None].to(device)


def chunked_ce_loss(model, input_ids, labels, attention_mask, chunk: int = 64):
    """Next-token loss with NO dtype casts (a .float() on XPU kills the
    graph) and small CE chunks. Same function for CPU and XPU."""
    import torch
    out = model(input_ids=input_ids, attention_mask=attention_mask)
    shift_logits = out.logits[:, :-1, :]
    shift_labels = labels[:, 1:]
    flat_logits = shift_logits.reshape(-1, shift_logits.size(-1))
    flat_labels = shift_labels.reshape(-1)
    ce = None
    for s in range(0, flat_labels.numel(), chunk):
        part = torch.nn.functional.cross_entropy(
            flat_logits[s:s + chunk], flat_labels[s:s + chunk],
            reduction="sum")
        ce = part if ce is None else ce + part
    return ce / flat_labels.numel()
