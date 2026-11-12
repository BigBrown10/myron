#!/bin/bash
# parclone.sh - kill the slow sequential sweep, parallel-clone all 150 repos,
# then relaunch big_sweep.sh (its clone step skips existing dirs instantly).
cd /workspace
PY=/venv/main/bin/python

$PY - <<'EOF'
import json
rows = [json.loads(l) for l in open('exam_large.jsonl') if l.strip()]
with open('clone_list.txt', 'w') as f:
    for r in rows:
        f.write(f'{r["id"]}\t{r["repo"]}\n')
print('clone list:', len(rows), flush=True)
EOF

pkill -f 'big_sweep' || true
sleep 1
pkill -f 'clone_repos.py' || true
sleep 2
echo "old sweep killed", $?

cat clone_list.txt | xargs -P 8 -L 1 bash -c \
  'd=/workspace/repos/$0; if [ ! -d "$d/.git" ]; then git clone --depth 1 --quiet "https://github.com/$1.git" "$d"; fi'
echo "CLONES_DONE $(ls /workspace/repos | wc -l)"

nohup bash big_sweep.sh > sweep.log 2>&1 &
echo RELAUNCHED
