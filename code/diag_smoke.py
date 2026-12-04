"""Diagnose the smoke's 3 failure classes with real outputs:
1. inject-failed (astropy-12907): why does the gold patch not apply?
2. grade-error (astropy-13033): what does the post-inject F2P run say?
"""
import json, os, sys, subprocess
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import leaf_harness as L

exam = {}
for l in open('C:/Users/edogu/myron/exams/swebench_verified.jsonl', encoding='utf-8'):
    if l.strip():
        row = json.loads(l); exam[row['id']] = row

C = 'C:/bugdata/repos'
# --- case 1: 12907 inject
iid = 'astropy__astropy-12907'
wd = os.path.join(C, 'swe_' + iid)
gold = 'C:/bugdata/gold_patches/' + iid.replace('/', '__')[:100] + '.patch'
import re
gold = 'C:/bugdata/gold_patches/' + re.sub(r'[^A-Za-z0-9_.-]', '_', iid)[:100] + '.patch'
print('gold exists:', os.path.isfile(gold))
run = subprocess.run(f'git apply --check "{gold}"', cwd=wd, shell=True,
                     capture_output=True, text=True, timeout=120)
print('apply --check rc:', run.returncode)
print((run.stderr or '')[-500:])

# --- case 2: 13033 post-inject F2P
iid2 = 'astropy__astropy-13033'
wd2 = os.path.join(C, 'swe_' + iid2)
gold2 = 'C:/bugdata/gold_patches/' + re.sub(r'[^A-Za-z0-9_.-]', '_', iid2)[:100] + '.patch'
rc, _ = subprocess.run(f'git apply --check "{gold2}"', cwd=wd2, shell=True,
                       capture_output=True).returncode, None
print('\n13033 patch applies clean:', rc == 0)
vpy = L.venv_py(iid2)
row = json.load(open('C:/Users/edogu/myron/results/swebench_pool.json'))['rows'][iid2]
f2p_raw = row['f2p'][0] if row['f2p'] else ''
# f2p may be a stringified list
import ast as A
try:
    tests = A.literal_eval(f2p_raw) if f2p_raw.startswith('[') else [f2p_raw]
except Exception:
    tests = [f2p_raw]
print('f2p tests:', tests[:2])
tf = [t for t in tests if os.path.isfile(os.path.join(wd2, t.split('::')[0]))]
print('target files exist:', len(tf), '/', len(tests))
if tf:
    af = os.path.join(wd2, '_f2p.txt')
    open(af, 'w').write('\n'.join(tf[:20]))
    p = subprocess.run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{af}',
                       cwd=wd2, capture_output=True, text=True, shell=True,
                       timeout=600, encoding='utf-8', errors='replace')
    out = (p.stdout or '') + (p.stderr or '')
    print('pytest rc:', p.returncode)
    print(out[-700:])
