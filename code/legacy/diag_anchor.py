"""Diag: where is the SBFL window vs where is the sick function?"""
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

# what lines does the GOLD PATCH touch (the true sick lines)?
patch = e['patch']
gold_lines = []
for m in re.finditer(r'@@ -(\d+),', patch):
    gold_lines.append(int(m.group(1)))
print('gold hunk start lines:', gold_lines[:8])

# what function is line 617 in? (our SBFL anchor landed there)
fp = os.path.join(repo, 'soupsieve/css_parser.py')
src = open(fp, encoding='utf-8').read()
tree = A.parse(src)
for node in A.walk(tree):
    if isinstance(node, (A.FunctionDef,)):
        if node.lineno <= 617 <= node.end_lineno:
            print(f'line 617 is inside function: {node.name} '
                  f'({node.lineno}-{node.end_lineno})')
        if node.lineno <= (gold_lines[0] if gold_lines else 0) <= node.end_lineno:
            print(f'gold line {gold_lines[0]} is inside: {node.name}')
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
