#!/bin/bash
# run_traj_night.sh - run ON the vast 3090 box.
# Installs deps, downloads Qwen3-1.7B-Base, trains LoRA on the trajectory
# dataset, saves to /workspace/adapter_final. Survives ssh disconnects.
set -e
cd /workspace
echo "==== env ===="
nvidia-smi --query-gpu=name,memory.total --format=csv
/venv/main/bin/python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"

/venv/main/bin/pip install -q -U transformers peft accelerate safetensors sentencepiece 2>&1 | tail -2

export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export HF_HUB_OFFLINE=0
export TRANSFORMERS_OFFLINE=0

echo "==== starting trajectory trainer ===="
/venv/main/bin/python traj_trainer_remote.py --config night_config_traj.json
echo "==== TRAINING EXITED rc=$? ===="
