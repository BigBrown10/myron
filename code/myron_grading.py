"""myron_grading.py — the grading discipline, ONE copy.

Extracted verbatim from prod_loop.py (hardening gate, ARCHITECTURE.md §11
item 0). Every green in the system flows through f2p_failure_count's
proof-of-brokenness discipline and grade's F2P + full-suite check.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leaf_harness as L  # single source of truth: REPOS + venv_py

REPOS = L.REPOS
venv_py = L.venv_py


def f2p_failure_count(bug: str, f2p: 'list[str] | str') -> int:
    """Run the F2P tests; return number FAILED. Proof-of-brokenness check."""
    if isinstance(f2p, str):  # stringified-list trap (single-quoted)
        import ast as _a
        try:
            f2p = _a.literal_eval(f2p)
        except Exception:
            f2p = []
    if not isinstance(f2p, list):
        return -1
    repo = os.path.join(REPOS, bug)
    vpy = venv_py(bug)
    targets = [t for t in f2p
               if os.path.isfile(os.path.join(repo, t.split("::")[0]))]
    if not targets:
        return -1
    argsfile = os.path.join(repo, "_f2p.txt")
    open(argsfile, "w", encoding="utf-8").write("\n".join(targets[:80]))
    try:
        p = subprocess.run(
            f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider @{argsfile}',
            cwd=repo, capture_output=True, text=True, shell=True, timeout=900,
            encoding="utf-8", errors="replace")
        out = (p.stdout or "") + (p.stderr or "")
        mf = re.findall(r"(\d+) failed", out)
        if not mf and "passed" not in out and "failed" not in out and \
                "error" in out.lower():
            # collection error swallowed the summary — probe with one target
            p2 = subprocess.run(
                f'"{vpy}" -m pytest -q --no-header -p no:cacheprovider '
                f'"{targets[0]}"',
                cwd=repo, capture_output=True, text=True, shell=True,
                timeout=900, encoding="utf-8", errors="replace")
            out = (p2.stdout or "") + (p2.stderr or "")
            mf = re.findall(r"(\d+) failed", out)
        return int(mf[-1]) if mf else (0 if "passed" in out else -1)
    except Exception:
        return -1


def snap_state(repo: str, pfiles: 'list[str]') -> dict:
    """Snapshot the pre-fix (or post-fix) content of touched files."""
    d = {}
    for hf in pfiles[:4]:
        fp = os.path.join(repo, hf)
        if os.path.isfile(fp):
            b = open(fp, encoding="utf-8", errors="replace").read()
            if len(b) < 200000:
                d[hf] = b
    return d


def extract_sr_from_patch(patch: str) -> 'list[tuple[str, str]]':
    """Unified diff -> (find, replace) pairs for the memory card."""
    out, cur_old, cur_new = [], [], []
    for line in patch.splitlines():
        if line.startswith(("---", "+++", "diff", "index", "@@")):
            if cur_old or cur_new:
                out.append(("\n".join(cur_old), "\n".join(cur_new)))
                cur_old, cur_new = [], []
            continue
        if line.startswith("-"):
            cur_old.append(line[1:])
        elif line.startswith("+"):
            cur_new.append(line[1:])
    if cur_old or cur_new:
        out.append(("\n".join(cur_old), "\n".join(cur_new)))
    return [(o, n) for o, n in out if o.strip() or n.strip()][:4]
