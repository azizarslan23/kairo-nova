"""Unit tests for J.A.R.V.I.S. Claude Code-grade coding agent tools."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.coding_agent_tools import (
    build_project_tree,
    edit_file_block,
    glob_files,
    grep_in_files,
    read_file_lines,
    run_tests_or_check,
)


def test_tree_glob_grep_read_and_surgical_edit(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    app = src / "app.py"
    app.write_text(
        "def greet(name: str) -> str:\n"
        "    return f'Hello, {name}'\n\n"
        "def duplicate() -> int:\n"
        "    return 1\n\n"
        "def another() -> int:\n"
        "    return 1\n",
        encoding="utf-8",
    )

    tree = build_project_tree(str(tmp_path))
    assert tree["ok"] is True
    assert "app.py" in tree["tree"]

    found = glob_files("*.py", root_dir=str(tmp_path))
    assert found["ok"] is True
    assert "src/app.py" in found["matches"]

    hits = grep_in_files("greet", root_dir=str(tmp_path))
    assert hits["ok"] is True
    assert len(hits["hits"]) == 1
    assert hits["hits"][0]["line"] == 1

    lines = read_file_lines(str(app), start_line=1, end_line=2)
    assert lines["ok"] is True
    assert "   1: def greet" in lines["content"]

    # Ambiguous edit must be rejected cleanly
    ambig = edit_file_block(str(app), "    return 1", "    return 2")
    assert ambig["ok"] is False
    assert "2 kez" in ambig["error"]

    # Surgical unique edit must succeed and return unified diff
    edited = edit_file_block(str(app), "return f'Hello, {name}'", "return f'Merhaba, {name}'")
    assert edited["ok"] is True
    assert edited["replacements"] == 1
    assert "-    return f'Hello, {name}'" in edited["diff"]
    assert "+    return f'Merhaba, {name}'" in edited["diff"]
    assert "Merhaba" in app.read_text(encoding="utf-8")


def test_run_tests_or_check(tmp_path: Path) -> None:
    script = tmp_path / "ok.py"
    script.write_text("print('PASS_MARKER')\n", encoding="utf-8")
    res = run_tests_or_check(f'python "{script}"', cwd=str(tmp_path), timeout=15)
    assert res["ok"] is True
    assert res["passed"] is True
    assert "PASS_MARKER" in res["output"]
