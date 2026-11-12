#!/bin/bash
# run_traj_night_v3.sh - v2 dataset night (loosened caps + multi-file upweight)
# Box side: /workspace must contain traj_sft_v2.jsonl, traj_trainer_remote.py,
# night_config_traj_v2.json. Exports: /workspace/adapter_final
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export HF_HUB_OFFLINE=0
PY=/venv/main/bin/python
$PY -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"
$PY traj_trainer_remote.py --config night_config_traj_v2.json
echo "==== done, adapter in /workspace/adapter_final ===="
