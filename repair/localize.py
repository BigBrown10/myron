"""Deterministic fault localization: zero model tokens, no oracle.

Inputs are only what a real user has when CI goes red: the buggy checkout, the
issue text, and the ids of the failing tests. Nothing derived from the fix.

Signals (fused with reciprocal-rank fusion, no tuned weights):
  test_import  what the failing test files import            (file level)
  test_path    tests/x/test_foo.py  ->  .../x/foo.py          (file level)
  issue_bm25   BM25 of the issue text over source             (file + unit)
  issue_symbol identifiers quoted in the issue that a unit defines
  test_uses    names the failing test functions actually reference
  test_name    word overlap between test names and unit names

A "unit" is the innermost function/method containing a line, else the class
body, else the module body. Units are what gets shown to the small model.
"""
import ast
import math
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

TEST_PATH = re.compile(r"(^|/)(tests?|testing|test_utils)/|(^|/)test_[^/]*\.py$|_tests?\.py$|(^|/)conftest\.py$")
_SPLIT = re.compile(r"[A-Za-z][a-z0-9]+|[A-Z]+(?![a-z])|\d+")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
STOP = set("the a an and or of to in is it for on with this that be as at by from not are was "
           "if when then but have has had can should would will does do did there which what "
           "self none true false return def class import test tests error using use used "
           "code example expected actual behavior description issue bug fix when".split())
RRF_K = 60
LF = chr(10)


_MEMO = {}


def _subtoks(ident):
    r = _MEMO.get(ident)
    if r is None:
        r = _MEMO[ident] = tuple(t for t in (s.lower() for s in _SPLIT.findall(ident))
                                 if len(t) > 2 and t not in STOP)
    return r


def toks(text):
    """Identifier sub-words: 'has_text_frame' / 'hasTextFrame' -> has, text, frame."""
    out = []
    for ident in _IDENT.findall(text):
        out.extend(_subtoks(ident))
    return out


@dataclass
class Unit:
    file: str
    name: str        # "Class.method", "func", "Class.<body>", "<module>"
    start: int       # 1-based inclusive
    end: int
    text: str = ""

    @property
    def key(self):
        return f"{self.file}::{self.name}"


def load_sources(repo, rev="HEAD", max_bytes=1_000_000):
    """{path: text} for every .py file committed at `rev` (tests included).

    Reads blobs through one `git cat-file --batch` process instead of opening
    thousands of files (per-file opens cost ~25 ms each on Windows).
    """
    ls = subprocess.run(["git", "ls-tree", "-r", "-l", rev], cwd=repo, capture_output=True)
    want = []
    for line in ls.stdout.decode("utf-8", "replace").splitlines():
        if chr(9) not in line:
            continue
        meta, path = line.split(chr(9), 1)
        parts = meta.split()
        if len(parts) < 4 or parts[1] != "blob" or not path.endswith(".py"):
            continue
        size = int(parts[3]) if parts[3].isdigit() else 0
        if size <= max_bytes:
            want.append((parts[2], path))
    out = {}
    if want:
        p = subprocess.run(["git", "cat-file", "--batch"], cwd=repo, capture_output=True,
                           input=(LF.join(sha for sha, _ in want) + LF).encode())
        buf, pos = p.stdout, 0
        for sha, path in want:
            nl = buf.find(LF.encode(), pos)
            if nl < 0:
                break
            head = buf[pos:nl].split()
            if len(head) < 3:               # "<sha> missing"
                pos = nl + 1
                continue
            size = int(head[2])
            out[path] = buf[nl + 1:nl + 1 + size].decode("utf-8", "replace")
            pos = nl + 1 + size + 1
    return out


def read(repo, f):
    try:
        return (Path(repo) / f).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def units_of(file, src):
    """Split a file into non-overlapping units covering every line."""
    lines = src.split("\n")
    n = len(lines)
    owner = ["<module>"] * (n + 2)
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError, RecursionError):
        return [Unit(file, "<module>", 1, max(n, 1), src)]

    def start_of(node):
        s = node.lineno
        for d in getattr(node, "decorator_list", []):
            s = min(s, d.lineno)
        return s

    def walk(node, prefix):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, ast.ClassDef):
                name = f"{prefix}{ch.name}"
                for i in range(start_of(ch), (ch.end_lineno or ch.lineno) + 1):
                    owner[i] = name + ".<body>"
                walk(ch, name + ".")
            elif isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{ch.name}"
                for i in range(start_of(ch), (ch.end_lineno or ch.lineno) + 1):
                    owner[i] = name            # nested defs stay inside their parent
            else:
                walk(ch, prefix)

    walk(tree, "")
    spans = defaultdict(list)
    for i in range(1, n + 1):
        spans[owner[i]].append(i)
    units = []
    for name, idx in spans.items():
        text = "\n".join(lines[i - 1] for i in idx)
        if text.strip():
            units.append(Unit(file, name, idx[0], idx[-1], text))
    return units


def unit_at(units, file, line):
    best = None
    for u in units:
        if u.file == file and u.start <= line <= u.end:
            if best is None or (u.end - u.start) < (best.end - best.start):
                best = u
    return best


class BM25:
    def __init__(self, docs, k1=1.2, b=0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = (sum(self.len) / len(docs)) if docs else 1.0
        df = Counter()
        for c in self.tf:
            df.update(c.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query):
        q = Counter(query)
        out = []
        for c, ln in zip(self.tf, self.len):
            s = 0.0
            for t in q:
                f = c.get(t)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (
                        f + self.k1 * (1 - self.b + self.b * ln / (self.avg or 1)))
            out.append(s)
        return out


def rrf(rankings, keys):
    """rankings: list of {key: score}. Keys scoring 0 in a ranking get nothing from it."""
    total = defaultdict(float)
    for sc in rankings:
        ordered = sorted((k for k in keys if sc.get(k, 0) > 0), key=lambda k: -sc[k])
        for rank, k in enumerate(ordered):
            total[k] += 1.0 / (RRF_K + rank + 1)
    return total


def _module_index(files):
    """dotted module suffix -> file, e.g. 'pptx.chart.datalabel' and 'chart.datalabel'."""
    idx = defaultdict(list)
    for f in files:
        parts = f[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        for i in range(len(parts)):
            idx[".".join(parts[i:])].append(f)
    return idx


def _test_facts(allsrc, test_ids):
    """What the failing tests import and which names their bodies reference."""
    imports, uses, names = [], Counter(), []
    by_file = defaultdict(list)
    for t in test_ids:
        parts = t.split("::")
        by_file[parts[0]].append([re.sub(r"\[.*$", "", p) for p in parts[1:]])
    for tf, paths in by_file.items():
        src = allsrc.get(tf, "")
        if not src:
            continue
        try:
            tree = ast.parse(src)
        except (SyntaxError, ValueError, RecursionError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.append(node.module)
                imports += [f"{node.module}.{a.name}" for a in node.names]
        wanted = {p[-1] for p in paths if p} | {q for p in paths for q in p[:-1]}
        names += [p[-1] for p in paths if p]
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                    and node.name in wanted:
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Name):
                        uses[sub.id] += 1
                    elif isinstance(sub, ast.Attribute):
                        uses[sub.attr] += 1
    return imports, uses, names


def localize(repo, issue, test_ids, signals=None, rev="HEAD"):
    """-> (ranked file list, ranked Unit list). `signals` restricts which signals are used."""
    on = (lambda s: signals is None or s in signals)
    allsrc = load_sources(repo, rev)
    src = {f: t for f, t in allsrc.items() if not TEST_PATH.search(f)}
    files = sorted(src)
    imports, uses, test_names = _test_facts(allsrc, test_ids)
    issue_t = toks(issue)

    # ---- file level
    f_rank = []
    if on("test_import"):
        idx = _module_index(files)
        sc = Counter()
        for m in imports:
            for f in idx.get(m, []):
                sc[f] += 1 + m.count(".")           # more specific import = stronger
        f_rank.append(sc)
    if on("test_path"):
        sc = Counter()
        for tf in {t.split("::")[0] for t in test_ids}:
            stem = re.sub(r"^test_|_tests?$", "", Path(tf).stem)
            tdirs = [p for p in Path(tf).parts[:-1] if p not in ("tests", "test", "testing")]
            for f in files:
                if Path(f).stem == stem:
                    sc[f] += 2 + len(set(tdirs) & set(Path(f).parts[:-1]))
                elif stem and len(stem) > 3 and stem in Path(f).stem:
                    sc[f] += 1
        f_rank.append(sc)
    if on("issue_bm25"):
        bm = BM25([toks(f.replace("/", " ")) * 3 + toks(src[f]) for f in files])
        f_rank.append(dict(zip(files, bm.scores(issue_t))))
    if on("issue_symbol"):
        sc = Counter()
        for path in re.findall(r"[\w./-]+\.py", issue):
            for f in files:
                if f.endswith(path.lstrip("./")):
                    sc[f] += 5
        f_rank.append(sc)
    f_score = rrf(f_rank, files)

    # ---- unit level (only inside the 15 best files: keeps it fast and focused)
    top_files = sorted(files, key=lambda f: -f_score.get(f, 0))[:15]
    units = [u for f in top_files for u in units_of(f, src[f])]
    keys = [u.key for u in units]
    u_rank = [{u.key: f_score.get(u.file, 0) for u in units}]
    if on("issue_bm25") and units:
        bm = BM25([toks(u.name) * 3 + toks(u.text) for u in units])
        u_rank.append(dict(zip(keys, bm.scores(issue_t))))
    if on("issue_symbol"):
        quoted = set(re.findall(r"`([^`\n]{2,80})`", issue))
        idents = Counter(i for q in quoted for i in _IDENT.findall(q))
        idents.update(i for i in _IDENT.findall(issue) if "_" in i or re.search(r"[a-z][A-Z]", i))
        sc = {}
        for u in units:
            leaf = u.name.split(".")[-1]
            cls = u.name.split(".")[0]
            s = 3 * idents.get(leaf, 0) + idents.get(cls, 0)
            if s:
                sc[u.key] = s
        u_rank.append(sc)
    if on("test_uses"):
        sc = {}
        for u in units:
            parts = [p for p in u.name.split(".") if not p.startswith("<")]
            s = sum(uses.get(p, 0) for p in parts)
            if s:
                sc[u.key] = s
        u_rank.append(sc)
    if on("test_name"):
        tn = Counter(t for n in test_names for t in toks(n))
        sc = {}
        for u in units:
            ut = set(toks(u.name))
            s = sum(tn[t] for t in ut)
            if s and ut:
                sc[u.key] = s / math.sqrt(len(ut))
        u_rank.append(sc)
    u_score = rrf(u_rank, keys)
    ranked_units = sorted(units, key=lambda u: -u_score.get(u.key, 0))
    ranked_files = sorted(files, key=lambda f: -f_score.get(f, 0))
    return ranked_files, ranked_units


def pack(units, budget_chars):
    """Greedy context: best units first until the character budget is spent."""
    out, used = [], 0
    for u in units:
        cost = len(u.text) + 80
        if used + cost > budget_chars:
            if not out:                      # one oversized unit: still show its head
                out.append(u)
            continue
        out.append(u)
        used += cost
    return out
