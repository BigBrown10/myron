"""Family audit: for each needs-repro bug (git-applies cleanly), inspect the
gold patch's real fix shape — hunk count, +/- lines, and changed conditions —
to find a TRUE variant of a solved family (boolean-inversion / wrong-logic)."""
import json, re

pool = json.load(open('C:/Users/edogu/myron/results/pool_validated.json'))
exam = {}
for _l in open('C:/Users/edogu/myron/exams/exam_bugs_hard.jsonl', encoding='utf-8'):
    if _l.strip():
        _row = json.loads(_l); exam[_row['id']] = _row
cards_families = {
    'bleach': 'boolean-inversion', 'oauthlib': 'boolean-inversion',
    'pygments': 'missing-method', 'sqlfluff': 'wrong-shape-args',
    'cookiecutter': 'wrong-shape-sig',
}
for bug, r in pool['rows'].items():
    if r.get('verdict') != 'needs-repro':
        continue
    e = exam.get(bug)
    if not e:
        continue
    patch = e.get('patch') or ''
    hunks = patch.count('@@ -')
    minus = [l[1:] for l in patch.splitlines() if l.startswith('-')
             and not l.startswith('---')]
    plus = [l[1:] for l in patch.splitlines() if l.startswith('+')
            and not l.startswith('+++')]
    conds = [l.strip() for l in (minus + plus)
             if re.search(r'\bif\b|\bnot\b|==|!=|\band\b|\bor\b', l)]
    files = set(re.findall(r'\+\+\+ b/(\S+)', patch))
    print(f"{bug[:58]:58s} hunks={hunks} -{len(minus)} +{len(plus)} "
          f"files={len(files)}")
    for c in conds[:3]:
        print(f"    | {c[:100]}")
