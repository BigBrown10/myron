#!/bin/bash
# boot_v2.sh — one-shot: install deps, then run the night. Idempotent.
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export HF_HUB_OFFLINE=0
PY=/venv/main/bin/python
$PY -c "import transformers, peft" 2>/dev/null || /venv/main/bin/pip install -q transformers peft accelerate
$PY -c "import transformers, peft; print('deps OK', transformers.__version__)" || exit 1
$PY traj_trainer_remote.py --config night_config_traj_v2.json
echo "==== done ===="
