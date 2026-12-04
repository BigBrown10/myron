import json, os, sys, subprocess
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import leaf_harness as L

# rc=4 = pytest usage error. Diagnose one: run pytest with real traceback
full = 'agronholm__exceptiongroup.0b4f4937.combine_module__lvq30r88'
repo = os.path.join(L.REPOS, full)
vpy = L.venv_py(full)
print('vpy exists now:', os.path.isfile(vpy))
p = subprocess.run(f'"{vpy}" -m pytest tests --co -q --continue-on-collection-errors',
                   cwd=repo, capture_output=True, text=True, shell=True, timeout=300,
                   encoding='utf-8', errors='replace')
out = (p.stdout or '') + (p.stderr or '')
print('rc:', p.returncode)
print(out[-1300:])
