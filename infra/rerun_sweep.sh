#!/bin/bash
# rerun_sweep.sh - finish the 4 missing arms (1h window).
# Judge disabled in exam_context_runner_gpu.py; adapter_v2 re-uploaded+verified.
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export HF_HUB_OFFLINE=0
export TOKENIZERS_PARALLELISM=false
PY=/venv/main/bin/python
cd /workspace
export EXAM_FILE=/workspace/exam_large.jsonl
export EXAM_TAG=large

echo "=== cb base ==="
$PY exam_context_runner_gpu.py base 2>&1 | tail -3
echo "=== cb v1 ==="
ADAPTER_DIR=/workspace/adapter_v1 $PY exam_context_runner_gpu.py adapter 2>&1 | tail -3
echo "=== cb v2 ==="
ADAPTER_DIR=/workspace/adapter_v2 $PY exam_context_runner_gpu.py adapter 2>&1 | tail -3
echo "=== agentic v2 ==="
$PY agent_harness.py --arm v2 --adapter /workspace/adapter_v2 --exam exam_large.jsonl --repos repos --out large_results_agentic_v2.json 2>&1 | tail -3
echo "==== RERUN DONE ===="
