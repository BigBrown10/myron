"""Re-grade all proxy tasks with the fixed grade() (no tail pipe).

The old grade() piped pytest through `| tail -15`, so rc was always 0.
Stored 'solved' flags are untrustworthy - re-run pytest per repo and rewrite
the results files. No model calls; the agents' patches are already committed
nowhere - but the trees were cleaned after each run, so re-grading now tests
the ORIGINAL agent state? No: run_task cleaned the tree after grading. So we
can only re-grade tasks whose repo still holds the agent's edits... they do
not. Instead, re-grading uses the tree as-is (post-clean = no agent patch),
so instead we re-grade from the saved grade artifacts only.

Correct approach: for each result, restore nothing - simply report that the
stored flags are void and re-run each task end-to-end? Too expensive.
This script instead just re-grades the tree as it currently stands, which for
cleaned trees tests the BARE repo - that would score ~0/20 and also lie.

So: this script re-runs pytest ONLY for tasks whose repo still has the agent
patch. Which ones? git status. Empty = cleaned = cannot re-grade.
"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import run_proxy

HERE = run_proxy.HERE


def repo_state(repo):
    r = subprocess.run(["git", "status", "--porcelain"], cwd=repo,
                       capture_output=True, text=True)
    return r.stdout.strip()


def main():
    for fn, task_file in [("proxy_results_10.json", "tasks.json"),
                          ("proxy_results_hard.json", "tasks_hard.json")]:
        path = HERE / fn
        if not path.exists():
            continue
        results = json.loads(path.read_text(encoding="utf-8"))
        tasks = json.loads((HERE / task_file).read_text(encoding="utf-8"))
        changed = 0
        for r in results:
            tid = r["instance_id"]
            repo = run_proxy.clone_task(dict(tasks[tid], instance_id=tid))
            state = repo_state(repo)
            if not state:
                # tree was cleaned after the run: the agent patch is gone.
                # Stored flag came from the leaky pipe; mark as unknown rather
                # than silently keeping a wrong "solved".
                r["solved"] = None  # unknown until re-run
                r["grade_tail"] = "(void - graded via leaky tail pipe; needs re-run)"
                changed += 1
                print(f"{tid:32s} VOID (tree clean, patch gone)", flush=True)
                continue
            ok, out = run_proxy.grade(tasks[tid], repo)
            print(f"{tid:32s} old={r.get('solved')} NEW={bool(ok)}", flush=True)
            r["solved"], r["grade_tail"] = bool(ok), out[-400:]
            changed += 1
            subprocess.run(["git", "checkout", "--", "."], cwd=repo,
                           capture_output=True)
            subprocess.run(["git", "clean", "-fdq"], cwd=repo,
                           capture_output=True)
        json.dump(results, open(path, "w"), indent=1)
        print(f"--- {fn}: {changed} entries updated", flush=True)


if __name__ == "__main__":
    main()
