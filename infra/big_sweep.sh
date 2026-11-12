#!/bin/bash
# big_sweep.sh — full 6-arm x 150-bug experiment on the 3090.
# Arms: closed-book base/v1/v2 + agentic base/v1/v2.
# Every run writes its results JSON as soon as it starts; per-row saves.
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export HF_HUB_OFFLINE=0
export TOKENIZERS_PARALLELISM=false
PY=/venv/main/bin/python
cd /workspace

echo "=== [1/4] deps ==="
$PY -c "import transformers, peft" 2>/dev/null || /venv/main/bin/pip install -q transformers peft accelerate

echo "=== [2/4] clone 150 repos ==="
mkdir -p repos
$PY clone_repos.py exam_large.jsonl repos

echo "=== [3/4] closed-book arms (GPU) ==="
$PY exam_context_runner_gpu.py base 2>&1 | tail -4
ADAPTER_DIR=/workspace/adapter_v1 $PY exam_context_runner_gpu.py adapter 2>&1 | tail -4
ADAPTER_DIR=/workspace/adapter_v2 $PY exam_context_runner_gpu.py adapter 2>&1 | tail -4

echo "=== [4/4] agentic arms ==="
$PY agent_harness.py --arm base --exam exam_large.jsonl --repos repos --out large_results_agentic_base.json 2>&1 | tail -4
$PY agent_harness.py --arm v1 --adapter /workspace/adapter_v1 --exam exam_large.jsonl --repos repos --out large_results_agentic_v1.json 2>&1 | tail -4
$PY agent_harness.py --arm v2 --adapter /workspace/adapter_v2 --exam exam_large.jsonl --repos repos --out large_results_agentic_v2.json 2>&1 | tail -4

echo "==== ALL 6 ARMS DONE ===="
