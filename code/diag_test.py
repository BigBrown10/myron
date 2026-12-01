import json, os, sys, subprocess, re, ast as A
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import leaf_harness as L

bug = sys.argv[1] if len(sys.argv) > 1 else \
    'facelessuser__soupsieve.a8080d97.lm_rewrite__6l7btd8y'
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
import shutil
os.makedirs('C:/bugdata/gold_patches', exist_ok=True)
open(gold, 'w', encoding='utf-8', newline='\n').write(e['patch'])
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
subprocess.run('git apply "%s"' % gold, cwd=repo, shell=True, capture_output=True)
print('injected')
missing = [t for t in ft if not os.path.isfile(os.path.join(repo, t.split('::')[0]))]
print('targets with missing files:', len(missing))
tf = next((t for t in ft if os.path.isfile(os.path.join(repo, t.split('::')[0]))), None)
print('first runnable target:', tf)
p = subprocess.run('"%s" -m pytest -q --no-header -p no:cacheprovider "%s" --tb=short' % (vpy, tf),
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=300,
                   encoding='utf-8', errors='replace')
out = (p.stdout or '') + (p.stderr or '')
print('RC:', p.returncode)
print(out[-900:])
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
