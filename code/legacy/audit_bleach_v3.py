"""audit_bleach_v3.py — byte-level audit of v3 card application on bleach."""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, 'C:/Users/edogu/myron/code')
from sr_fix import apply_sr, run

BUG = 'mozilla__bleach.73871d76.combine_file__zv61u1df'
repo = 'C:/bugdata/repos/' + BUG
vpy = 'C:/bugdata/venvs/' + re.sub(r'[^A-Za-z0-9_.-]', '_', BUG)[:80] + '/.venv/Scripts/python.exe'
card = json.load(open('C:/Users/edogu/myron/code/cards/' + BUG.replace('/', '_') + '.json'))
pool = json.load(open('C:/Users/edogu/myron/results/pool_validated.json'))
f2p = pool['rows'][BUG]['f2p']

patch = None
for l in open('C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl', encoding='utf-8'):
    row = json.loads(l)
    if row['id'] == BUG:
        patch = row['patch']
        break

run('git checkout -- . && git clean -fd', repo, 60)
gold = os.path.join(repo, '_gold.patch')
open(gold, 'w', encoding='utf-8', newline='').write(patch)
rc, _ = run(f'git apply "{gold}"', repo, 120)
print('inject rc:', rc)

for i, ed in enumerate(card['edits']):
    src = open(os.path.join(repo, ed['path']), encoding='utf-8', errors='replace').read()
    present = ed['find'] in src
    print(f"edit {i} ({os.path.basename(ed['path'])}): find-in-file = {present}")
    if not present:
        # find the first differing line: compare FIND lines against the file
        for j, fl in enumerate(ed['find'].splitlines()):
            if fl and fl not in src:
                print(f"   FIND line {j} NOT in file: {fl!r}")
                # search for near-match
                k = src.find(fl.strip())
                if k >= 0:
                    region = src[k:k+120]
                    print(f"   stripped version found at {k}: {region!r}")
                break
        # try applying anyway to see git-style error
        ok, msg = apply_sr(repo, ed['path'], [(ed['find'], ed['replace'])])
        print(f"   apply anyway: {ok} {msg[:100]}")

# check the file's line endings
raw = open(os.path.join(repo, card['edits'][0]['path']), 'rb').read()
print("file has CRLF:", b'\r\n' in raw, "| LF count:", raw.count(b'\n'))
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, capture_output=True, shell=True)