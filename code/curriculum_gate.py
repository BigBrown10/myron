"""curriculum_gate.py — the cold/hot memory gate for the nightly curriculum.

The 1.7B student has a small mental desk. Instead of growing the model,
sharpen the books: only still-true, high-value lessons get trained tonight.

HOT  = glm_lessons.jsonl (production failures, freshest knowledge).
       Each hot lesson is included 3x so the night overweights it.
COLD = myron_bugs_night.jsonl (corpus). Scored, dedup'd, top-N kept.
       Score favors: recent-ish (position), concise, python, unique topics.
DECAY = near-duplicate corpus lessons collapse to one representative
       (same repo+function pattern), so the desk isn't wasted on repeats.

Output: curriculum_night/*.jsonl (what night_trainer actually reads).
Run each evening before night training. Never mutates the source files.
"""
import json
import random
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
SRC = HERE / "curriculum"
OUT = HERE / "curriculum_night"

HOT_REPEAT = 3          # hot lessons appear this many times in the mix
COLD_BUDGET = 2_400     # cold lessons kept (fits the night's step budget)
MAX_LESSON_CHARS = 1_800  # longer than this teaches noise to a small model


def fingerprint(text: str) -> str:
    """Rough topic fingerprint: first 60 chars of the bug report line,
    whitespace-collapsed — enough to catch same-lesson rewrites."""
    m = re.search(r"Bug report[^\n]*\n(.{20,120})", text)
    head = m.group(1) if m else text[:80]
    return re.sub(r"\s+", " ", head).strip().lower()[:60]


def cold_score(rec: dict, index: int, total: int) -> float:
    """Higher = keep. Recency (later in file = newer harvest), concision,
    python bonus. Deterministic."""
    text = rec.get("text", "")
    s = 0.0
    s += index / total                      # newer harvest ranks higher
    n = len(text)
    if 150 <= n <= 1_200:                   # sweet spot: idea, not an essay
        s += 0.25
    elif n <= MAX_LESSON_CHARS:
        s += 0.10
    if rec.get("language") == "python":
        s += 0.15
    return s


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*.jsonl"):
        old.unlink()

    # ---- HOT: every GLM lesson, repeated to overweight this cycle's wins
    hot = []
    hot_file = SRC / "glm_lessons.jsonl"
    if hot_file.exists():
        for line in hot_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if len(rec.get("text", "")) <= MAX_LESSON_CHARS:
                hot.append(rec)
    with (OUT / "hot.jsonl").open("w", encoding="utf-8") as f:
        for _ in range(HOT_REPEAT):
            for rec in hot:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ---- COLD: score, dedup, cut to budget
    cold_file = SRC / "myron_bugs_night.jsonl"
    recs = []
    for i, line in enumerate(cold_file.read_text(encoding="utf-8")
                             .splitlines()):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        text = rec.get("text", "")
        if not text.strip() or len(text) > MAX_LESSON_CHARS:
            continue
        recs.append((i, rec))

    total = len(recs)
    # near-dup decay: same fingerprint family keeps only its best-scored one
    fam: dict[str, list[tuple[int, dict, float]]] = {}
    for i, rec in recs:
        fam.setdefault(fingerprint(rec["text"]), []).append(
            (i, rec, cold_score(rec, i, total)))

    kept, dropped_dupes = [], 0
    for members in fam.values():
        best = max(members, key=lambda m: m[2])
        kept.append(best)
        dropped_dupes += len(members) - 1
    kept.sort(key=lambda m: m[2], reverse=True)
    kept = kept[:COLD_BUDGET]
    kept_recs = [k[1] for k in kept]
    rng = random.Random(20261109)
    rng.shuffle(kept_recs)
    with (OUT / "cold.jsonl").open("w", encoding="utf-8") as f:
        for rec in kept_recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    n_hot = len(hot) * HOT_REPEAT
    print(f"hot:  {len(hot)} lessons x{HOT_REPEAT} = {n_hot} rows")
    print(f"cold: {len(recs)} corpus -> {len(fam)} unique families "
          f"({dropped_dupes} near-dupes decayed) -> {len(kept)} kept")
    print(f"total tonight: {n_hot + len(kept)} rows in {OUT}")


if __name__ == "__main__":
    main()
