"""nightly_loop.py - one evening-to-morning cycle of the living model.

Run this (or schedule it) each day. It does, in order:
  1. EVENING: glm_loop cycle - GLM feeds fresh bugs to myron-4b, failures
     become "how" lessons in curriculum/glm_lessons.jsonl (~30-60 min,
     Azure cost ~10 short Kimi calls).
  2. NIGHT: night_trainer - trains Qwen3-1.7B LoRA on ALL curriculum files
     (2,460 corpus lessons + the GLM lessons), XPU bf16, 8h budget with
     checkpoints; overfit guard stops after max_epochs.
  3. MORNING: exam on CPU - base vs adapter on 40 held-out bugs; prints
     the promote/revert verdict.

Usage:
  python nightly_loop.py evening     # step 1 only
  python nightly_loop.py night       # step 2 only
  python nightly_loop.py morning     # step 3 only
  python nightly_loop.py all         # 1 -> 2 -> 3 (for an unattended box)
"""
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent


def run(name: str, cmd: list[str], log: Path) -> int:
    print(f"\n==== {name} ====\n$ {' '.join(cmd)}\nlog: {log}", flush=True)
    with log.open("w", encoding="utf-8") as f:
        p = subprocess.run(cmd, cwd=HERE, stdout=f, stderr=subprocess.STDOUT)
    print(f"{name} exit={p.returncode}", flush=True)
    return p.returncode


def main():
    step = sys.argv[1] if len(sys.argv) > 1 else "all"
    day = time.strftime("%Y-%m-%d")

    if step in ("evening", "all"):
        run("GLM lessons cycle", [sys.executable, "glm_loop.py", "--n", "5"],
            Path(rf"C:\bugdata\glm_loop_{day}.log"))

    if step in ("night", "all"):
        # gate first: cold/hot curriculum selection into curriculum_night/
        # (hot = this cycle's GLM lessons x3, cold = scored corpus top-N,
        # near-dupes decayed - see curriculum_gate.py)
        run("curriculum gate", [sys.executable, "curriculum_gate.py"],
            Path(rf"C:\bugdata\gate_{day}.log"))
        # each night trains a FRESH adapter on ALL curriculum/*.jsonl (the
        # strategy is melt-and-regrow: every night starts from the bare base
        # model + LoRA, regrown from the full curriculum). The previous
        # night's adapter was already judged by the morning exam: PROMOTE'd
        # adapters were archived by the morning flow; a REVERT verdict moves
        # the dir aside here. Either way we clear resume.json so the trainer
        # never resumes - resuming OOMs on the iGPU (known issue, NIGHT doc).
        lora = HERE / "night_lora_bugs"
        verdict = HERE / "exam_verdict.txt"
        if (lora / "resume.json").exists():
            if verdict.exists() and not verdict.read_text(
                    encoding="utf-8").strip().upper().startswith("REVERT"):
                stamp = time.strftime("%Y%m%d_%H%M")
                backup = HERE / f"adapter_promoted_{stamp}"
                (lora / "adapter").rename(backup)
                print(f"PROMOTE: prior adapter backed up to {backup}",
                      flush=True)
            elif verdict.exists():
                stamp = time.strftime("%Y%m%d_%H%M")
                quarantine = HERE / f"quarantine_{stamp}"
                lora.rename(quarantine)
                print(f"REVERT: adapter quarantined to {quarantine}",
                      flush=True)
            resume_file = lora / "resume.json"
            resume_text = resume_file.read_text(encoding="utf-8")
            resume_file.write_text(
                json.dumps({"step": 0, "fresh_nightly": True,
                            "previous": resume_text.strip()}),
                encoding="utf-8")
            print("resume.json reset - tonight trains fresh", flush=True)
        run("night training",
            [sys.executable, "night_trainer.py", "--config", "night_config.json",
             "--device", "xpu"],
            Path(rf"C:\bugdata\night_train_{day}.log"))

    if step in ("morning", "all"):
        # two exams: closed-book (trend continuity) + open-book context exam
        # (lever #1 - tests what lessons teach). Same adapter for both.
        rc_a = run("exam arm A (base)", [sys.executable, "exam_bugs_runner.py",
                                         "base"],
                   Path(rf"C:\bugdata\exam_base_{day}.log"))
        rc_b = run("exam arm B (adapter)",
                   [sys.executable, "exam_bugs_runner.py", "adapter"],
                   Path(rf"C:\bugdata\exam_adapter_{day}.log"))
        rc_c = run("exam arm C (base, open-book)",
                   [sys.executable, "exam_context_runner.py", "base"],
                   Path(rf"C:\bugdata\exam_ctx_base_{day}.log"))
        rc_d = run("exam arm D (adapter, open-book)",
                   [sys.executable, "exam_context_runner.py", "adapter"],
                   Path(rf"C:\bugdata\exam_ctx_adapter_{day}.log"))
        a = HERE / "exam_bugs_results_base.json"
        b = HERE / "exam_bugs_results_adapter.json"
        ca = HERE / "exam_context_results_base.json"
        cb = HERE / "exam_context_results_adapter.json"
        if a.exists() and b.exists():
            ra, rb = json.loads(a.read_text()), json.loads(b.read_text())
            print("\n==== VERDICT ====")
            print(f"file_hit : base {ra['file_hit_rate']:.2%}  "
                  f"adapter {rb['file_hit_rate']:.2%}  "
                  f"delta {rb['file_hit_rate']-ra['file_hit_rate']:+.2%}")
            ja, jb = ra.get("judge_match_rate"), rb.get("judge_match_rate")
            if ja is not None and jb is not None:
                print(f"judge    : base {ja:.2%}  adapter {jb:.2%}  "
                      f"delta {jb-ja:+.2%}")
            # open-book block (informational; verdict stays closed-book
            # until the open-book exam has a few nights of history)
            if ca.exists() and cb.exists():
                rc, rd = json.loads(ca.read_text()), json.loads(cb.read_text())
                print(f"ctx file : base {rc['file_hit_rate']:.2%}  "
                      f"adapter {rd['file_hit_rate']:.2%}  "
                      f"delta {rd['file_hit_rate']-rc['file_hit_rate']:+.2%}")
            better = (rb["file_hit_rate"] >= ra["file_hit_rate"] and
                      (ja is None or jb is None or jb >= ja))
            verdict = "PROMOTE" if better else "REVERT (adapter quarantined)"
            print(verdict)
            (HERE / "exam_verdict.txt").write_text(verdict, encoding="utf-8")


if __name__ == "__main__":
    main()
