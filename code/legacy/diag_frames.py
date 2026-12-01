import json, os, sys, subprocess, re, ast as A
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import leaf_harness as L

bug = 'facelessuser__soupsieve.a8080d97.lm_rewrite__6l7btd8y'
exam = {}
for l in open(L.EXAM, encoding='utf-8'):
    if l.strip():
        row = json.loads(l); exam[row['id']] = row
e = exam[bug]
ft = e['fail_tests']
if isinstance(ft, str):
    ft = A.literal_eval(ft)
repo = os.path.join(L.REPOS, bug)
vpy = L.venv_py(bug)
gold = 'C:/bugdata/gold_patches/' + re.sub(r'[^A-Za-z0-9_.-]', '_', bug)[:100] + '.patch'
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
subprocess.run('git apply "%s"' % gold, cwd=repo, shell=True, capture_output=True)
tf = ft[0]
p = subprocess.run('"%s" -m pytest -q --no-header -p no:cacheprovider "%s" --tb=long'
                   % (vpy, tf), cwd=repo, capture_output=True, text=True,
                   shell=True, timeout=300, encoding='utf-8', errors='replace')
out = (p.stdout or '') + (p.stderr or '')
print('style-1 frames:', re.findall(r'File "([^"]+\.py)", line (\d+)', out)[:6])
print('style-2 frames:', re.findall(r'([A-Za-z0-9_/.\\-]+\.py):(\d+)', out)[:8])
print('mentions css_parser:', 'css_parser' in out)
lines = [l for l in out.splitlines() if 'soupsieve' in l and '.py' in l][:6]
for l in lines:
    print('  line:', l[:120])
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
