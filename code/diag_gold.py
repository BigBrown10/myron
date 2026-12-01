"""Diff-check: what did the eye write at the discriminating window vs gold?"""
import json, os, sys, subprocess, re, ast as A
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import leaf_harness as L

bug = 'facelessuser__soupsieve.a8080d97.lm_rewrite__6l7btd8y'
exam = {}
for l in open(L.EXAM, encoding='utf-8'):
    if l.strip():
        row = json.loads(l); exam[row['id']] = row
e = exam[bug]
patch = e['patch']
repo = os.path.join(L.REPOS, bug)
gold = 'C:/bugdata/gold_patches/' + re.sub(r'[^A-Za-z0-9_.-]', '_', bug)[:100] + '.patch'

# show gold hunks (what the real fix changes)
print("=== GOLD HUNKS ===")
for m in re.finditer(r'@@[^\n]*\n(.*?)(?=\n@@|\Z)', patch, re.S):
    hunk = m.group(0)
    lines = hunk.splitlines()
    if any(l.startswith(('+', '-')) and 'css_parser' not in l for l in lines):
        changed = [l for l in lines if l.startswith(('+', '-'))
                   and not l.startswith(('+++', '---'))][:14]
        print('\n'.join(changed))
        print('---')
# restore clean tree
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True,
               capture_output=True)
