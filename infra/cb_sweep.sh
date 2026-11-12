#!/bin/bash
# cb_sweep.sh - the 3 closed-book arms on the LARGE exam (fix: EXAM_FILE env).
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export HF_HUB_OFFLINE=0
export TOKENIZERS_PARALLELISM=false
PY=/venv/main/bin/python
cd /workspace
export EXAM_FILE=/workspace/exam_large.jsonl
export EXAM_TAG=large
$PY exam_context_runner_gpu.py base 2>&1 | tail -4
ADAPTER_DIR=/workspace/adapter_v1 $PY exam_context_runner_gpu.py adapter 2>&1 | tail -4
ADAPTER_DIR=/workspace/adapter_v2 $PY exam_context_runner_gpu.py adapter 2>&1 | tail -4
echo "==== CLOSED-BOOK 3 ARMS DONE ===="
