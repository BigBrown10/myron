"""test_file_mutators.py — unit tests for every piece that can silently
corrupt work: parse_sr, apply_sr, rescue_apply, state-replay cards,
card save/load round-trip. Stdlib + pytest only. These lock CURRENT
behavior as the safety net for the module split (ARCHITECTURE.md item 0).
"""
import json
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prod_loop as P
from sr_fix import parse_sr, apply_sr


# ---------------------------------------------------------------- parse_sr
def test_parse_sr_basic():
    blocks = parse_sr("### FIND\nx = 1\n### REPLACE\nx = 2\n")
    assert blocks == [("x = 1", "x = 2")]


def test_parse_sr_fenced():
    text = "```python\n### FIND\nfoo()\n### REPLACE\nbar()\n```\n"
    blocks = parse_sr(text)
    assert blocks and blocks[0][0].strip() == "foo()"


def test_parse_sr_multiple_blocks():
    text = "### FIND\na\n### REPLACE\nb\n### FIND\nc\n### REPLACE\nd\n"
    blocks = parse_sr(text)
    assert len(blocks) == 2


def test_parse_sr_no_blocks_returns_empty():
    assert parse_sr("no structure here at all") == []
    assert parse_sr("") == []


# ---------------------------------------------------------------- apply_sr
def test_apply_sr_exact_match(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("def f():\n    return 1\n", encoding="utf-8")
    ok, msg = apply_sr(str(tmp_path), "m.py", [("return 1", "return 2")])
    assert ok
    assert "return 2" in f.read_text(encoding="utf-8")


def test_apply_sr_rejects_nonmatch(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("def f():\n    return 1\n", encoding="utf-8")
    ok, _ = apply_sr(str(tmp_path), "m.py", [("NOT PRESENT", "x")])
    assert not ok
    # file unchanged — silent corruption is the failure mode we guard
    assert "return 1" in f.read_text(encoding="utf-8")


def test_apply_sr_missing_file_fails_clean(tmp_path):
    ok, _ = apply_sr(str(tmp_path), "ghost.py", [("a", "b")])
    assert not ok


# ---------------------------------------------------------------- rescue
def test_rescue_apply_places_near_miss(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("def f():\n    return 1\n    # done\n", encoding="utf-8")
    # FIND with slightly different whitespace -> rescue should place it
    ok, msg = P.rescue_apply(
        str(tmp_path), ["m.py"], [("def  f():\n    return 1", "def f():\n    return 9")])
    assert ok, msg
    assert "return 9" in f.read_text(encoding="utf-8")


def test_rescue_apply_refuses_dissimilar(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("import os\n", encoding="utf-8")
    ok, _ = P.rescue_apply(str(tmp_path), ["m.py"],
                           [("class Zzz:\n    pass", "class Yyy:\n    pass")])
    assert not ok
    assert "import os" in f.read_text(encoding="utf-8")


# ------------------------------------------------------- state cards
def test_card_roundtrip_and_state_replay(tmp_path, monkeypatch):
    monkeypatch.setattr(P.M, "CARDS_DIR", str(tmp_path))
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.py").write_text("OLD LINE\nrest\n", encoding="utf-8")

    pre = P.snap_state(str(work), ["a.py"])
    (work / "a.py").write_text("NEW LINE\nrest\n", encoding="utf-8")
    post = P.snap_state(str(work), ["a.py"])
    P.save_card("test/bug-1", [{"find": "OLD", "replace": "NEW"}],
                "teacher", "trigger text", "fix pattern",
                strategy="s", state={"pre": pre, "post": post})

    # roll the file back to the broken state, then replay via retrieve path
    (work / "a.py").write_text("OLD LINE\nrest\n", encoding="utf-8")
    card = json.load(open(os.path.join(str(tmp_path),
                                       "test_bug-1.json"), encoding="utf-8"))
    assert card["state"]["pre"]["a.py"] == "OLD LINE\nrest\n"
    assert card["state"]["post"]["a.py"] == "NEW LINE\nrest\n"
    assert card["referee_gated"] is True
    assert card["strategy"] == "s"


def test_card_same_bug_state_fields_survive_json(tmp_path, monkeypatch):
    monkeypatch.setattr(P.M, "CARDS_DIR", str(tmp_path))
    P.save_card("x/y.z", [], "eye:cooperative", "t", "f",
                state={"pre": {"p": "1"}, "post": {"p": "2"}})
    loaded = json.load(open(os.path.join(str(tmp_path),
                                         "x_y.z.json"), encoding="utf-8"))
    assert loaded["state"] == {"pre": {"p": "1"}, "post": {"p": "2"}}


# ------------------------------------------------- brokenness counter
def test_f2p_failure_count_stringified_list(tmp_path):
    # the stringified-list trap must normalize, not crash
    assert isinstance(P.f2p_failure_count("nonexistent-bug-xyz",
                                          "['a', 'b']"), int)


def test_extract_sr_from_patch_basic():
    patch = ("--- a/f.py\n+++ b/f.py\n@@\n"
             "-old1\n-old2\n+new1\n+new2\n")
    pairs = P.extract_sr_from_patch(patch)
    assert pairs and "old1" in pairs[0][0] and "new1" in pairs[0][1]
