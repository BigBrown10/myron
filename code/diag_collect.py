import json, os, sys, subprocess, re
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import leaf_harness as L

full = 'agronholm__exceptiongroup.0b4f4937.combine_module__lvq30r88'
repo = os.path.join(L.REPOS, full)
vpy = L.venv_py(full)
p = subprocess.run(f'"{vpy}" -m pytest tests --tb=short --continue-on-collection-errors -x',
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=300,
                   encoding='utf-8', errors='replace')
out = (p.stdout or '') + (p.stderr or '')
print(out[-1500:])
