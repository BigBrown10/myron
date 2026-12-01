import json, urllib.request, sys
sys.path.insert(0, r"C:\Users\edogu\myron\code")
from rival_referee import PROMPT, ollama_gen

rows = [json.loads(l) for l in open(r"C:\Users\edogu\myron\exams\exam_bugs_hard.jsonl", encoding="utf-8")]
r = rows[0]
prompt = PROMPT.format(issue=r["problem_statement"][:1200],
                       tests=", ".join((r.get("fail_tests") or [])[:3]),
                       ground=(r.get("grounding") or "")[:4000])
ans = ollama_gen("qwen3.5:4b", prompt, num_predict=220)
print("=== RAW (num_predict=220) ===")
print(repr(ans[:500]))
ans2 = ollama_gen("qwen3.5:4b", prompt, num_predict=400)
print("=== RAW (num_predict=400) ===")
print(repr(ans2[:700]))
