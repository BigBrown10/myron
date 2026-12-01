"""rival_referee.py — the eye-method referee inside Myron's existing harness.

Runs TWO eyes over the same exam rows:
  eye1 = Qwen3-1.7B-Base  (via Ollama, tag myron-1.7b-base)
  eye2 = myron-4b         (via Ollama, already pulled)
Each eye answers the closed-book context prompt (same as exam_context_runner),
the harness parses pred files per eye, and the referee computes:

  agree    -> ship consensus files
  disagree -> FLAG the bug (escalation queue: teacher harvest / nightly SFT)

This is the plain-disagreement flag (the CIFAR rivalry dynamics were a clean
negative — dropped). The 0.84 replay showed disagreement predicts union-miss.

Usage:
  python rival_referee.py --exam ../exams/exam_bugs_hard.jsonl --out referee_results.json
Requires: ollama serve, models pulled (myron-1.7b-base, myron-4b).
"""
import argparse
import json
import re
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
OLLAMA = "http://localhost:11434"
EYES = ["qwen3.5:4b", "gemma2:2b"]  # both STOCK — finetune benched (never beat base on any exam)

PROMPT = ("You are a software repair engine. Given the issue, the failing "
          "tests, and the relevant source code near the bug, output which "
          "file(s) to change and the code change.\n\n"
          "ISSUE:\n{issue}\n\n"
          "FAILING TESTS: {tests}\n\n"
          "RELEVANT CODE (current source near the bug):\n{ground}\n\n"
          "FIX (name the file(s) and the change):")


def ollama_gen(model, prompt, num_predict=1024, think=False, temp=0.2):
    """Chat endpoint so thinking can be disabled for Qwen3-family models.

    think=False -> Ollama 'think': False (supported for qwen3 line); falls
    back gracefully for models that ignore it (gemma just answers anyway).
    """
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": think,
        "options": {"temperature": temp, "num_predict": num_predict},
    }).encode()
    req = urllib.request.Request(OLLAMA + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                d = json.loads(r.read())
            msg = d.get("message") or {}
            resp = msg.get("content") or ""
            if not resp.strip():
                resp = msg.get("thinking") or ""
            return resp
        except Exception as e:
            if attempt == 1:
                return f"__ERROR__ {e}"
            time.sleep(4)
    return "__ERROR__"


PATH_RE = re.compile(r"(?:[\w.-]+/)+[\w.-]+\.\w+")  # real paths only: dir/.../file.ext


def pred_files(text):
    return sorted(set(PATH_RE.findall(text or "")))


def jaccard(a, b):
    a, b = set(a), set(b)
    if not a and not b:
        return 0.0   # no info from either eye -> flag (not agreement)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def gold_files(patch):
    return sorted(set(re.findall(r"(?:a|b)/([\w./\\-]+\.\w+)", patch or "")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exam", default=str(HERE / ".." / "exams" / "exam_bugs_hard.jsonl"))
    ap.add_argument("--out", default=str(HERE / ".." / "results" / "rival_referee_results.json"))
    ap.add_argument("--limit", type=int, default=0, help="only first N rows (smoke)")
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.exam, encoding="utf-8") if l.strip()]
    if args.limit:
        rows = rows[:args.limit]
    print(f"referee rows={len(rows)} eyes={EYES}", flush=True)

    results, n_flag, n_hit_consensus = [], 0, 0
    t0 = time.time()
    for k, r in enumerate(rows):
        prompt = PROMPT.format(issue=r["problem_statement"][:1200],
                               tests=", ".join((r.get("fail_tests") or [])[:3]),
                               ground=(r.get("grounding") or "")[:4000])
        preds, raws = {}, {}
        for eye in EYES:
            ans = ollama_gen(eye, prompt)
            raws[eye] = ans
            preds[eye] = pred_files(ans)
        g = set(gold_files(r["patch"]))

        # referee: consensus vs flag
        inter = set(preds[EYES[0]]) & set(preds[EYES[1]])
        sim = jaccard(preds[EYES[0]], preds[EYES[1]])
        if inter:
            ship = sorted(inter)          # both eyes saw the same files
            flagged = False
        else:
            ship = sorted(set(preds[EYES[0]]) | set(preds[EYES[1]]))
            flagged = True                # eyes disagree -> escalation queue
        n_flag += flagged
        hit = bool(g & set(ship))
        n_hit_consensus += hit

        results.append({"id": r["id"], "tier": r.get("tier"), "flagged": flagged,
                        "eye_sim": round(sim, 3), "eye_preds": preds,
                        "shipped": ship[:6], "file_hit": hit,
                        "gold_files": list(g)[:5], "raw": raws})
        print(f"[{k+1}/{len(rows)}] {r['id'][:44]:44s} {'FLAG' if flagged else 'AGREE'} "
              f"hit={hit} ({(time.time()-t0)/60:.1f} min)", flush=True)
        Path(args.out).write_text(json.dumps({
            "eyes": EYES, "rows": results,
            "flag_rate": n_flag / max(1, len(results)),
            "shipped_file_hit": n_hit_consensus / max(1, len(results))},
            indent=1), encoding="utf-8")

    print(f"\n==== RIVAL REFEREE ====")
    print(f"flag rate: {n_flag}/{len(rows)}  (these go to the harvest queue)")
    print(f"shipped-consensus file_hit: {n_hit_consensus}/{len(rows)}")
    print(f"saved -> {args.out}")


if __name__ == "__main__":
    main()
