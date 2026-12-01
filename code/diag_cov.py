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
covp = os.path.join(repo, '_cov.json')
pcov = subprocess.run('"%s" -m pytest -q --no-header -p no:cacheprovider --tb=no "%s" --cov=soupsieve --cov-report=json:%s'
                      % (vpy, ft[0], covp), cwd=repo, capture_output=True, text=True,
                      shell=True, timeout=300, encoding='utf-8', errors='replace')
print('cov rc:', pcov.returncode)
print('cov exists:', os.path.isfile(covp))
out = (pcov.stdout or '') + (pcov.stderr or '')
print(out[-500:])
if os.path.isfile(covp):
    cov = json.load(open(covp, encoding='utf-8'))
    for fkey, fdata in cov.get('files', {}).items():
        if 'css_parser' in fkey:
            print('css_parser executed lines:', len(fdata.get('executed_lines', [])))
            print('first 30 executed:', fdata.get('executed_lines', [])[:30])
            break
    else:
        print('css_parser not in files:', list(cov.get('files', {}).keys())[:5])
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
