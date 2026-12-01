"""Verify the mutation produces valid-but-wrong syntax, not invalid syntax."""
import json, os, sys, subprocess, re, ast as A
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import leaf_harness as L

bug = 'facelessuser__soupsieve.a8080d97.lm_rewrite__6l7btd8y'
repo = os.path.join(L.REPOS, bug)
fp = os.path.join(repo, 'soupsieve/css_parser.py')

# clean
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
src = open(fp, encoding='utf-8').read()

# the REAL mutation: flip a live condition the tests exercise
mutations = [
    # ':first-child' handling — flip the has_selector negation
    ('if not has_selector:', 'if has_selector:'),
]
applied = None
for old, new in mutations:
    if old in src:
        src2 = src.replace(old, new, 1)
        applied = (old, new)
        break
if not applied:
    print('site not found'); sys.exit(2)
A.parse(src2)  # must still be valid python
print('mutation is syntactically valid:', applied)
with open(fp, 'w', encoding='utf-8', newline='') as fh:
    fh.write(src2)

vpy = L.venv_py(bug)
p = subprocess.run('"%s" -m pytest -q --no-header -p no:cacheprovider tests --tb=no --continue-on-collection-errors' % vpy,
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=900, encoding='utf-8', errors='replace')
out = (p.stdout or '') + (p.stderr or '')
failed = re.findall(r'FAILED (tests/\S+)', out)
print(f'rc={p.returncode}; broken tests: {len(failed)}; errors:', out.count('ERROR') if not failed else 0)
if not failed:
    print(out[-500:])
else:
    print('sample failed:', failed[:3])
subprocess.run('git checkout -- . && git clean -fd', cwd=repo, shell=True, capture_output=True)
