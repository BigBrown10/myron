#!/bin/bash
# train_4b_remote.sh - run ON the vast 3090 box.
# Installs deps, downloads Qwen3-4B-Base, trains LoRA on the curriculum.
# Launched under nohup so it survives ssh disconnects.
set -e
cd /workspace
echo "==== env ===="
nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv
python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"

pip install -q -U transformers peft accelerate safetensors sentencepiece 2>&1 | tail -2

# the trainer sets offline=1 by default (good locally) - remote needs downloads
export HF_HUB_OFFLINE=0
export TRANSFORMERS_OFFLINE=0

echo "==== starting trainer ===="
python night_trainer.py --config night_config_4b.json --device cuda
echo "==== TRAINING EXITED rc=$? ===="
