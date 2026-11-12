"""glm_loop.py - the living-model loop (user's product vision, 2026-11-09).

  1. GLM (Azure, bills Azure only) picks a bug the model has never seen.
  2. myron-4b (local Ollama, $0) attempts the fix.
  3. GLM grades: did the attempt address the root cause?
  4. On FAILURE: GLM writes a "how" lesson (not the answer - the reasoning:
     what the bug was, why the naive fix fails, what the fix does). This is
     the user's explicit requirement: "not a memorization of just the answer
     but the how".
  5. Lesson appended to curriculum/glm_lessons.jsonl with valid_at=1.
     night_trainer picks it up next night. The model grows.

Safety rails (standing rules):
  - Azure ONLY for the GLM calls; OpenRouter never touched.
  - Cool-off + retry on rate limits (never fail the loop on a 429).
  - SWE-bench Verified ids are never pulled into training (exam-only pool).
  - Curriculum files are APPEND-ONLY; stores are never mutated in place.
  - Dedup: bug ids already in ANY curriculum file are skipped.

Usage:
  python glm_loop.py --n 5            # one cycle over 5 new bugs
  python glm_loop.py --n 5 --dry-run # pick bugs, attempt, but no lesson write
"""
import argparse
import asyncio
import json
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CUR_DIR = HERE / "curriculum"
LESSONS = CUR_DIR / "glm_lessons.jsonl"
POOL = Path(r"C:\bugdata\corpus_verified.jsonl")
EXAM_IDS = HERE / "exam_bugs.jsonl"          # never train on exam rows
SEEN = HERE / "glm_loop_seen.json"           # ids already attempted this loop

OLLAMA = "http://localhost:11434"
STUDENT = "myron-4b"


def azure_glm():
    sys.path.insert(0, r"C:\nmafc_vs_backboard\nmafc\src")
    sys.path.insert(0, r"C:\nmafc_vs_backboard\nmafc")
    from dotenv import load_dotenv
    load_dotenv(r"C:\nmafc_vs_backboard\nmafc\.env")
    from nmafc.integration.factory import create_llm_provider
    return create_llm_provider("azure_v1/Kimi-K2.6")


def glm_chat(judge, system, user, n_retry=6):
    """Azure call with cool-off + retry (user directive: never fail on 429)."""
    async def _one():
        return await judge.chat([{"role": "user", "content": user}], system)

    delay = 45
    for i in range(n_retry):
        try:
            return str(asyncio.run(_one())).strip()
        except Exception as e:
            msg = str(e)
            transient = any(t in msg for t in ("429", "rate", "Rate", "529",
                                               "500", "502", "503", "timeout",
                                               "Timeout", "Connection",
                                               "connection"))
            if i == n_retry - 1 or not transient:
                raise
            print(f"  [glm retry {i+1}] {msg[:80]} - cooling off {delay}s",
                  flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 300)


def known_ids():
    ids = set()
    fingerprints = set()
    for p in CUR_DIR.glob("*.jsonl"):
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            ids.add(r.get("id"))
            # lessons without ids: fingerprint the embedded bug report
            # ("Bug report (lang):\n<problem statement>...")
            t = r.get("text") or ""
            m = re.search(r"Bug report \(?:[^)]*\):\n(.{40,120})", t, re.S)
            if m:
                fingerprints.add(re.sub(r"\s+", " ", m.group(1))[:80])
    if EXAM_IDS.exists():
        for line in EXAM_IDS.read_text(encoding="utf-8").splitlines():
            try:
                ids.add(json.loads(line)["id"])
            except (json.JSONDecodeError, KeyError):
                pass
    return {i for i in ids if i}, fingerprints


def pick_bugs(n: int, seen: set):
    """Deterministic-ish random draw from the verified pool, skipping ids
    already in curriculum / exam / seen (and curriculum text fingerprints)."""
    have, fingerprints = known_ids()
    have = have | seen
    rng = random.Random(20261109)
    picked = []
    with POOL.open(encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("language") != "python" or r.get("id") in have:
                continue
            fp = re.sub(r"\s+", " ", r.get("problem_statement", ""))[:80]
            if fingerprints and fp in fingerprints:
                continue
            ps, patch = r.get("problem_statement", ""), r.get("patch", "")
            if not (100 < len(ps) < 1200 and 200 < len(patch) < 2500):
                continue
            picked.append(r)
    rng.shuffle(picked)
    return picked[:n]


def student_attempt(problem: str) -> str:
    """myron-4b via local Ollama ($0)."""
    import urllib.request
    prompt = ("You are a software engineer. Given this bug report, write "
              "the fix: which file(s) to change and the code change.\n\n"
              f"Bug report:\n{problem[:1200]}\n\nFix:\n")
    body = json.dumps({
        "model": STUDENT,
        "prompt": prompt,
        "stream": False,
        "options": {"num_predict": 300, "temperature": 0.0},
    }).encode()
    req = urllib.request.Request(
        f"{OLLAMA}/api/generate", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read())["response"]


def grade_and_teach(judge, problem: str, patch: str, attempt: str):
    """Returns (ok: bool, lesson_text: str | None). On failure GLM writes
    the HOW, not the answer."""
    grade_prompt = (
        "You grade a bug-fix attempt by a small model.\n"
        f"BUG REPORT:\n{problem[:1200]}\n\n"
        f"REFERENCE FIX:\n{patch[:1200]}\n\n"
        f"ATTEMPT:\n{attempt[:1200]}\n\n"
        "Did the attempt address the same root cause as the reference fix "
        "(same failure mode fixed, same approach or an equally valid one)? "
        "Answer ONLY one word: PASS or FAIL.")
    verdict = glm_chat(judge, "You are a strict grader.", grade_prompt)
    ok = verdict.upper().startswith("PASS")
    if ok:
        return True, None

    lesson_prompt = (
        "A small model failed this bug fix. Write a TEACHING note for it - "
        "the HOW, not the answer. Rules:\n"
        "- Do NOT quote the reference patch's code lines.\n"
        "- Explain: (1) what the bug actually is, in plain language; "
        "(2) why an obvious-looking fix fails here; (3) the strategy the "
        "correct fix follows (which file kind, which mechanism, what to "
        "look for); (4) one generic cue that would let the model recognize "
        "this bug class next time.\n"
        "- Max 150 words.\n"
        f"BUG REPORT:\n{problem[:1200]}\n\n"
        f"REFERENCE FIX (for you only, do not quote):\n{patch[:1200]}\n\n"
        f"FAILED ATTEMPT (what the model wrongly did):\n{attempt[:800]}\n")
    lesson = glm_chat(judge,
                      "You are a patient senior engineer writing notes that "
                      "make a junior actually understand, not copy.",
                      lesson_prompt)
    return False, lesson


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5, help="bugs per cycle")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    seen: set = set()
    if SEEN.exists():
        seen = set(json.loads(SEEN.read_text(encoding="utf-8")))
    bugs = pick_bugs(args.n, seen)
    if not bugs:
        print("no fresh bugs available (pool or filters exhausted)")
        return
    print(f"picked {len(bugs)} fresh bugs", flush=True)

    judge = azure_glm()
    n_pass = n_lesson = 0
    for i, r in enumerate(bugs):
        t0 = time.perf_counter()
        print(f"\n[{i+1}/{len(bugs)}] {r['id']} ({r['repo']})",
              flush=True)
        try:
            attempt = student_attempt(r["problem_statement"])
        except Exception as e:
            print(f"  ollama failed: {str(e)[:120]}", flush=True)
            seen.add(r["id"])
            continue
        print(f"  attempt ({time.perf_counter()-t0:.0f}s): "
              f"{attempt[:100].replace(chr(10), ' ')}...", flush=True)
        try:
            ok, lesson = grade_and_teach(judge, r["problem_statement"],
                                         r["patch"], attempt)
        except Exception as e:
            print(f"  glm failed (kept as seen, no lesson): {str(e)[:120]}",
                  flush=True)
            seen.add(r["id"])
            continue
        if ok:
            n_pass += 1
            print("  PASS", flush=True)
        else:
            n_lesson += 1
            print(f"  FAIL -> lesson ({len(lesson)} chars)", flush=True)
            if not args.dry_run and lesson:
                rec = {"id": r["id"], "source": "glm_loop",
                       "repo": r["repo"], "valid_at": 1,
                       "text": f"Lesson from a failed fix attempt.\nBug "
                               f"report was:\n{r['problem_statement'][:600]}"
                               f"\n\nTeaching note:\n{lesson}"}
                with LESSONS.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        seen.add(r["id"])

    SEEN.write_text(json.dumps(sorted(seen)), encoding="utf-8")
    print(f"\n==== cycle done: {n_pass} PASS, {n_lesson} FAIL -> lessons "
          f"({'dry' if args.dry_run else 'written to ' + str(LESSONS)})",
          flush=True)


if __name__ == "__main__":
    main()
