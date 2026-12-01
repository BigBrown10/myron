import json, os, sys, subprocess, re, ast as A
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import leaf_harness as L

exam = {}
for l in open(L.EXAM, encoding='utf-8'):
    if l.strip():
        row = json.loads(l); exam[row['id']] = row
bug = 'seperman__deepdiff.ed252022.lm_rewrite__t8ij5nxa'
e = exam[bug]
ft = e['fail_tests']
if isinstance(ft, str):
    ft = A.literal_eval(ft)
repo = os.path.join(L.REPOS, bug)
vpy = L.venv_py(bug)
gold = 'C:/bugdata/gold_patches/' + re.sub(r'[^A-Za-z0-9_.-]', '_', bug)[:100] + '.patch'
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
subprocess.run('git apply "%s"' % gold, cwd=repo, shell=True, capture_output=True)
print('injected')
tf = ft[0]
p = subprocess.run('"%s" -m pytest -q --no-header -p no:cacheprovider "%s"' % (vpy, tf),
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=300,
                   encoding='utf-8', errors='replace')
out = (p.stdout or '') + (p.stderr or '')
print('RC:', p.returncode)
print(out[-900:])
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
