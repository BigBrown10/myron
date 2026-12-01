"""audit_card.py — step-by-step oauthlib card application audit."""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, 'C:/Users/edogu/myron/code')
from sr_fix import apply_sr

BUG = 'oauthlib__oauthlib.1fd52536.combine_module__03hv882r'
repo = 'C:/bugdata/repos/' + BUG
vpy = 'C:/bugdata/venvs/' + re.sub(r'[^A-Za-z0-9_.-]', '_', BUG)[:80] + '/.venv/Scripts/python.exe'
card = json.load(open('C:/Users/edogu/myron/code/cards/' + BUG.replace('/', '_') + '.json'))
pool = json.load(open('C:/Users/edogu/myron/results/pool_validated.json'))
f2p = pool['rows'][BUG]['f2p']

# get gold patch
patch = None
for l in open('C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl', encoding='utf-8'):
    row = json.loads(l)
    if row['id'] == BUG:
        patch = row['patch']
        break

# clean + inject
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, capture_output=True, shell=True)
gold = os.path.join(repo, '_gold.patch')
open(gold, 'w', encoding='utf-8').write(patch)
p = subprocess.run(f'git apply "{gold}"', cwd=repo, capture_output=True, text=True, shell=True)
print('inject rc:', p.returncode)

# apply card edits one by one, verifying each
for i, ed in enumerate(card['edits']):
    src = open(os.path.join(repo, ed['path']), encoding='utf-8', errors='replace').read()
    present = ed['find'] in src
    print(f"edit {i} ({ed['path'].split('/')[-1]}): find-in-file = {present}")
    if present:
        ok, msg = apply_sr(repo, ed['path'], [(ed['find'], ed['replace'])])
        print(f"   apply: {ok} {msg[:60]}")
    else:
        # show what the file HAS near the first line
        first = ed['find'].strip().splitlines()[0].strip()[:60]
        j = src.find(first)
        print(f"   first-line found at: {j}")
        if j >= 0:
            print("   file region:", repr(src[j:j+200]))

# grade
argsfile = os.path.join(repo, '_f2p.txt')
open(argsfile, 'w', encoding='utf-8').write('\n'.join(f2p[:60]))
p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=600)
out = (p.stdout or '') + (p.stderr or '')
mp = re.findall(r'(\d+) passed', out)
mf = re.findall(r'(\d+) failed', out)
print(f'FINAL: passed={mp[-1] if mp else 0} failed={mf[-1] if mf else "?"}')
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, capture_output=True, shell=True)