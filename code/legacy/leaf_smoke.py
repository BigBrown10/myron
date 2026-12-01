import sys, json
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import leaf_harness as L

exam = {}
for l in open(L.EXAM, encoding='utf-8'):
    if l.strip():
        row = json.loads(l); exam[row['id']] = row
pool = json.load(open('C:/Users/edogu/myron/results/pool_validated.json'))
todo = [(b, r) for b, r in pool['rows'].items()
        if r.get('verdict') == 'validated' and r.get('f2p') and b in exam]
bug, info = todo[0]
print('SMOKE BUG:', bug)
e = exam[bug]
repo = L.REPOS + '/' + bug
L.run('git checkout -- . && git clean -fd', repo, 60)
gold = repo + '/_gold.patch'
open(gold, 'w', encoding='utf-8', newline='\n').write(e['patch'])
rc, _ = L.run('git apply "' + gold + '"', repo, 120)
print('inject rc:', rc)
vpy = L.venv_py(bug)
import re
pfiles = re.findall(r"\+\+\+ b/(\S+)", e['patch'])
pfiles = [f for f in pfiles if f.endswith('.py')] or pfiles
instr = L.instruction_for(e, info['f2p'], vpy, repo=repo, hint_files=pfiles)
MODEL = sys.argv[1] if len(sys.argv) > 1 else 'nvidia/nemotron-3-ultra-550b-a55b:free'
endpoint = L.OLLAMA_URL if '/' not in MODEL else L.OPENROUTER_URL
key = None if endpoint == L.OLLAMA_URL else L.OR_KEY
print('MODEL:', MODEL, '| endpoint:', endpoint.split('/chat')[0])
r = L.leaf_run(repo, instr, MODEL, endpoint, key, hint_files=pfiles)
print('exit:', r['exit_reason'], 'steps:', r['n_steps'], 'elapsed:', r['elapsed'])
print('final:', r['final_message'][:400])
solved, g = L.grade(bug, info['f2p'])
print('GRADE:', 'GREEN' if solved else 'RED', g)
L.run('git checkout -- . && git clean -fd', repo, 60)
