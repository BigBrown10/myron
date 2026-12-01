import json, sys
sys.path.insert(0, r"C:\Users\edogu\myron\code")
from rival_referee import ollama_gen

exam = {}
for l in open(r"C:\Users\edogu\myron\exams\exam_bugs_hard.jsonl", encoding="utf-8"):
    e = json.loads(l); exam[e["id"]] = e
e = exam["pytest-dev__pytest-xdist-901"]

prompt = ("You are a software repair engine. Output a single unified diff (git format) "
          "that fixes the issue. ONLY the diff, no explanation.\n"
          "STRICT FORMAT RULES: every hunk MUST contain at least one line starting "
          "with '-' or '+'. Minimal context (2-3 lines around changes).\n\n"
          f"ISSUE:\n{e['problem_statement'][:2500]}\n\n"
          f"FAILING TESTS (names): {', '.join((e.get('fail_tests') or [])[:8])}\n\n"
          "RELEVANT CODE (current source near the bug):\n"
          f"{(e['grounding'] or '')[:7000]}\n\n"
          "UNIFIED DIFF:")
for model in ["qwen3.5:4b", "gemma2:2b"]:
    raw = ollama_gen(model, prompt, num_predict=3072)
    print(f"===== {model} ({len(raw)} chars) =====")
    print(raw[:900])
    print("...")
