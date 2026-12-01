"""solve_live.py — solver stage of the honest cycle (bug already injected).

Gives the model the CURRENT (buggy) content of structures.py + headers.py,
asks for SR edits, applies them, runs the repro. PASS = first honest green.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sr_fix import sr_prompt, parse_sr, apply_sr, run
from rival_referee import ollama_gen

repo = "C:/bugdata/repos/pallets__werkzeug-2995"
vpy = "C:/bugdata/venvs/pallets__werkzeug-2995/.venv/Scripts/python.exe"
MODEL = sys.argv[1] if len(sys.argv) > 1 else "qwen3.5:4b"

ISSUE = ("MultiDict converts byte values to int list. Since the type-guard was "
         "loosened to accept any Collection, passing a bytes value (e.g. via "
         "setlist or dict init) iterates the bytes into a list of ints instead "
         "of storing the bytes object as a single value. Fix: only treat "
         "list/tuple/set as multi-value containers; everything else is a "
         "single value. Restore the strict guard in both structures.py and "
         "headers.py wherever 'isinstance(value, cabc.Collection)' appears.")

for target in ["src/werkzeug/datastructures/structures.py",
               "src/werkzeug/datastructures/headers.py"]:
    src = open(os.path.join(repo, target), encoding="utf-8").read()
    prompt = sr_prompt("werkzeug-setlist-bytes", {"problem_statement": ISSUE,
                                                  "fail_tests": "setlist(bytes) repro"},
                       target, src)
    raw = ollama_gen(MODEL, prompt, num_predict=3072, think=False)
    blocks = parse_sr(raw)
    print(f"{target}: {len(blocks)} blocks from {MODEL}")
    if blocks:
        ok, msg = apply_sr(repo, target, blocks)
        print("  edit:", msg[:120])

# grade: repro must pass
rc, out = run(f'"{vpy}" _repro_test.py', repo, 120)
solved = rc == 0 and "repro-pass" in out
print(f"\nVERDICT: {'SOLVED' if solved else 'NOT SOLVED'} | {out.strip()[-100:]}")
# also run the real test file to confirm no regression
rc2, out2 = run(f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider tests/test_datastructures.py',
                repo, 600)
mp = out2.strip().splitlines()[-1] if out2.strip() else "no output"
print("regression suite:", mp[:120])
# restore tree
run("git checkout -- . && git clean -fd", repo, 60)
