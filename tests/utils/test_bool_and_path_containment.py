"""Contract tests for canonical boolean parsing (utils.env) and path containment (utils.path_safety)."""

from __future__ import annotations

from pathlib import Path

import pytest

from utils.env import FALSY_STRINGS, TRUTHY_STRINGS, parse_bool, parse_bool_token
from utils.path_safety import is_within


def test_parse_bool_token_and_default_preservation():
    for tok in TRUTHY_STRINGS:
        assert parse_bool_token(f"  {tok.upper()}  ") is True
    for tok in FALSY_STRINGS:
        assert parse_bool_token(f" {tok.upper()} ") is False
    assert parse_bool_token("") is None
    assert parse_bool_token("maybe") is None

    assert parse_bool(None, default=True) is True
    assert parse_bool("maybe", default=True) is True
    assert parse_bool("off", default=True) is False
    assert parse_bool(float("nan"), default=True) is True
    assert parse_bool(0, default=True) is False
    assert parse_bool(2, default=False) is True
    assert parse_bool(["not-a-bool"], default=False) is False
    assert parse_bool({"not": "a-bool"}, default=True) is True


def test_is_within_lexical_and_traversal(tmp_path):
    root = tmp_path / "workspace"
    child = root / "sub" / "file.txt"
    sibling = tmp_path / "workspace2" / "file.txt"
    child.parent.mkdir(parents=True)
    sibling.parent.mkdir(parents=True)
    child.write_text("ok")
    sibling.write_text("nope")

    assert is_within(root, root) is True
    assert is_within(child, root) is True
    assert is_within(sibling, root) is False
    assert is_within(root / ".." / "workspace2" / "file.txt", root) is False
    assert is_within("", root) is False
    assert is_within(root, "") is False


@pytest.mark.platforms("posix")
def test_is_within_posix_root_and_symlink_escape(tmp_path):
    assert is_within(Path("/etc/passwd"), Path("/")) is True
    assert is_within("/etc/passwd", "/") is True

    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    link = root / "escape.txt"
    link.symlink_to(outside)
    assert is_within(link, root, resolve=False) is True
    assert is_within(link, root, resolve=True) is False
