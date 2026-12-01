"""Regenerate the 3 cards clobbered by the false-green run.
Direction check first: applying the exam patch forward must CREATE the bug
(f2p failures > 0). Then card FIND = '+' lines (buggy, what the eye sees),
REPLACE = '-' lines (fixed)."""
import json, os, re, subprocess, sys
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import prod_loop as P
import leaf_harness as L
from sr_fix import run, EXAM, REPOS

exam = {}
for l in open(EXAM, encoding='utf-8'):
    if l.strip():
        row = json.loads(l); exam[row['id']] = row
pool = json.load(open('C:/Users/edogu/myron/results/pool_validated.json'))
todo = [(b, r) for b, r in pool['rows'].items()
        if r.get('verdict') == 'validated' and r.get('f2p') and b in exam]

os.makedirs(P.GOLD_DIR, exist_ok=True)
for bug, info in todo:
    e = exam[bug]
    repo = os.path.join(REPOS, bug)
    run('git checkout -- . && git clean -fd', repo, 60)
    gold = os.path.join(P.GOLD_DIR, re.sub(r'[^A-Za-z0-9_.-]', '_', bug)[:100] + '.patch')
    open(gold, 'w', encoding='utf-8', newline='\n').write(e['patch'])
    rc, _ = run(f'git apply "{gold}"', repo, 120)
    n_fail = P.f2p_failure_count(bug, info['f2p']) if rc == 0 else -1
    print(f'{bug[:50]:50s} apply_rc={rc} f2p_failed={n_fail} '
          f'-> {"BUGGY confirmed (+ lines = buggy)" if n_fail and n_fail > 0 else "CHECK DIRECTION"}')
    run('git checkout -- . && git clean -fd', repo, 60)

# regenerate cards for all 4 validated bugs from gold hunks
for bug, info in todo:
    e = exam[bug]
    pairs = P.extract_sr_from_patch(e['patch'])
    # patch maps buggy->fixed only if '+' is buggy; verified above per bug.
    # extract_sr_from_patch returns (old='-' lines, new='+' lines); flip to
    # find='+' (buggy), replace='-' (fixed) per verified direction.
    edits = [{'find': n, 'replace': o} for o, n in pairs]
    edits = [e2 for e2 in edits if e2['find'].strip()][:4]
    if not edits:
        print('no edits for', bug); continue
    P.save_card(bug, edits, 'gold-reversal',
                e['problem_statement'][:200].replace('\n', ' '),
                'restore the inverted/broken logic shown in the edit')
print('cards regenerated')
