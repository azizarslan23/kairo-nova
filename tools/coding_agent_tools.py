"""Claude Code-grade surgical repository & coding agent tools for J.A.R.V.I.S."""

from __future__ import annotations

import difflib
import fnmatch
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from config import Settings
from tools.registry import ToolRegistry

_SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".idea",
    ".vscode",
}

_BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp",
    ".exe", ".dll", ".pyd", ".so", ".dylib",
    ".zip", ".rar", ".7z", ".tar", ".gz",
    ".pdf", ".docx", ".xlsx", ".pptx", ".db", ".sqlite", ".sqlite3",
    ".mp3", ".wav", ".ogg", ".mp4", ".mkv", ".avi", ".pyc", ".pyo",
}


def _resolve_root(root_dir: str) -> Path:
    raw = (root_dir or ".").strip()
    return Path(raw).expanduser().resolve()


def build_project_tree(root_dir: str = ".", max_depth: int = 3, max_entries: int = 160) -> dict[str, Any]:
    """Build a compact visual directory tree suitable for LLM repo navigation."""
    root = _resolve_root(root_dir)
    if not root.exists() or not root.is_dir():
        return {"ok": False, "error": f"Klasör bulunamadı: {root}"}

    lines: list[str] = [f"{root.name}/"]
    count = 0
    truncated = False

    def _walk(cur: Path, depth: int, prefix: str) -> None:
        nonlocal count, truncated
        if depth > max_depth or truncated:
            return
        try:
            entries = sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except PermissionError:
            return
        filtered = [e for e in entries if e.name not in _SKIP_DIRS]
        for idx, entry in enumerate(filtered):
            if count >= max_entries:
                truncated = True
                return
            is_last = idx == len(filtered) - 1
            branch = "└── " if is_last else "├── "
            suffix = "/" if entry.is_dir() else ""
            lines.append(f"{prefix}{branch}{entry.name}{suffix}")
            count += 1
            if entry.is_dir() and depth < max_depth:
                ext_prefix = prefix + ("    " if is_last else "│   ")
                _walk(entry, depth + 1, ext_prefix)

    _walk(root, 1, "")
    if truncated:
        lines.append(f"... (toplam {max_entries} öğe sınırına ulaşıldı)")

    return {
        "ok": True,
        "root": str(root),
        "entries": count,
        "truncated": truncated,
        "tree": "\n".join(lines),
    }


def glob_files(pattern: str, root_dir: str = ".", max_results: int = 60) -> dict[str, Any]:
    """Recursively match files by glob pattern while skipping cache/venv directories."""
    root = _resolve_root(root_dir)
    if not root.exists() or not root.is_dir():
        return {"ok": False, "error": f"Klasör bulunamadı: {root}"}

    pat = pattern.strip() or "*"
    matches: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        rel_dir = Path(dirpath).relative_to(root)
        for fname in sorted(filenames):
            rel_path = (rel_dir / fname).as_posix() if str(rel_dir) != "." else fname
            if fnmatch.fnmatch(fname, pat) or fnmatch.fnmatch(rel_path, pat):
                matches.append(rel_path)
                if len(matches) >= max_results:
                    return {"ok": True, "root": str(root), "pattern": pat, "matches": matches, "truncated": True}

    return {"ok": True, "root": str(root), "pattern": pat, "matches": matches, "truncated": False}


def grep_in_files(
    query: str,
    root_dir: str = ".",
    is_regex: bool = False,
    case_insensitive: bool = True,
    file_glob: str = "*",
    max_results: int = 60,
) -> dict[str, Any]:
    """Fast ripgrep-style text search across code files returning file, line, and snippet."""
    root = _resolve_root(root_dir)
    if not root.exists() or not root.is_dir():
        return {"ok": False, "error": f"Klasör bulunamadı: {root}"}
    if not query:
        return {"ok": False, "error": "Arama ifadesi boş olamaz."}

    flags = re.IGNORECASE if case_insensitive else 0
    try:
        matcher = re.compile(query if is_regex else re.escape(query), flags)
    except re.error as exc:
        return {"ok": False, "error": f"Geçersiz regex: {exc}"}

    hits: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.suffix.lower() in _BINARY_EXTS:
                continue
            if file_glob != "*" and not fnmatch.fnmatch(fname, file_glob):
                continue
            try:
                if fpath.stat().st_size > 1_500_000:
                    continue
                text = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = fpath.relative_to(root).as_posix()
            for lineno, line in enumerate(text.splitlines(), start=1):
                if matcher.search(line):
                    hits.append({"file": rel, "line": lineno, "text": line.strip()[:220]})
                    if len(hits) >= max_results:
                        return {"ok": True, "root": str(root), "query": query, "hits": hits, "truncated": True}

    return {"ok": True, "root": str(root), "query": query, "hits": hits, "truncated": False}


def read_file_lines(path: str, start_line: int = 1, end_line: int = 200) -> dict[str, Any]:
    """Read a specific line range from a text file with 1-indexed line numbers."""
    p = Path(path).expanduser().resolve()
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"Dosya bulunamadı: {p}"}
    if p.suffix.lower() in _BINARY_EXTS:
        return {"ok": False, "error": f"İkili dosya metin olarak okunamaz: {p.name}"}

    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    total = len(lines)
    s = max(1, int(start_line))
    e = min(total, max(s, int(end_line)))
    numbered = [f"{i:4d}: {lines[i - 1]}" for i in range(s, e + 1)]
    return {
        "ok": True,
        "path": str(p),
        "total_lines": total,
        "start_line": s,
        "end_line": e,
        "content": "\n".join(numbered),
    }


def make_unified_diff(path: Path, old_content: str, new_content: str, max_lines: int = 120) -> str:
    """Create a clean unified diff string for review and approval banners."""
    diff_lines = list(
        difflib.unified_diff(
            old_content.splitlines(),
            new_content.splitlines(),
            fromfile=f"a/{path.name}",
            tofile=f"b/{path.name}",
            lineterm="",
        )
    )
    if len(diff_lines) > max_lines:
        return "\n".join(diff_lines[:max_lines]) + f"\n... (+{len(diff_lines) - max_lines} satır daha)"
    return "\n".join(diff_lines)


def edit_file_block(
    path: str,
    old_text: str,
    new_text: str,
    allow_multiple: bool = False,
) -> dict[str, Any]:
    """Surgically replace an exact text block inside a file and return a unified diff."""
    p = Path(path).expanduser().resolve()
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"Dosya bulunamadı: {p}"}
    if not old_text:
        return {"ok": False, "error": "old_text boş olamaz."}

    original = p.read_text(encoding="utf-8", errors="replace")
    occurrences = original.count(old_text)
    if occurrences == 0:
        return {
            "ok": False,
            "error": (
                f"Belirtilen old_text bloğu '{p.name}' içinde bulunamadı. "
                "Önce `read_file_lines` ile ilgili satırları kontrol edip birebir kopyalayın."
            ),
        }
    if occurrences > 1 and not allow_multiple:
        return {
            "ok": False,
            "error": (
                f"old_text bloğu '{p.name}' içinde {occurrences} kez geçiyor. "
                "Daha fazla bağlam satırı ekleyin veya allow_multiple=true gönderin."
            ),
        }

    updated = original.replace(old_text, new_text) if allow_multiple else original.replace(old_text, new_text, 1)
    diff = make_unified_diff(p, original, updated)
    p.write_text(updated, encoding="utf-8")

    return {
        "ok": True,
        "path": str(p),
        "replacements": occurrences if allow_multiple else 1,
        "diff": diff,
    }


def git_diff_summary(repo_path: str = ".", max_chars: int = 12000) -> dict[str, Any]:
    """Inspect git status and unified diff inside a repository."""
    root = _resolve_root(repo_path)
    if not (root / ".git").exists():
        return {"ok": False, "error": f"Git deposu bulunamadı: {root}"}

    status_proc = subprocess.run(
        ["git", "status", "-s"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )
    diff_proc = subprocess.run(
        ["git", "diff", "--no-color"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    return {
        "ok": True,
        "repo": str(root),
        "status": status_proc.stdout.strip() or "(temiz — değişiklik yok)",
        "diff": (diff_proc.stdout or "")[:max_chars],
    }


def create_git_checkpoint(repo_path: str = ".", message: str = "jarvis: checkpoint") -> dict[str, Any]:
    """Create a local git commit snapshot before major refactors."""
    root = _resolve_root(repo_path)
    if not (root / ".git").exists():
        return {"ok": False, "error": f"Git deposu bulunamadı: {root}"}

    subprocess.run(["git", "add", "-A"], cwd=root, capture_output=True, text=True, timeout=15)
    proc = subprocess.run(
        ["git", "commit", "-m", message.strip() or "jarvis: checkpoint"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    out = (proc.stdout + "\n" + proc.stderr).strip()
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "output": out[:4000],
    }


def run_tests_or_check(command: str = "python -m pytest -q", cwd: str = ".", timeout: int = 60) -> dict[str, Any]:
    """Run tests, linters, or compile checks inside a project directory."""
    root = _resolve_root(cwd)
    if not root.exists() or not root.is_dir():
        return {"ok": False, "error": f"Çalışma klasörü bulunamadı: {root}"}

    t0 = time.perf_counter()
    shell_args = (
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command]
        if os.name == "nt"
        else ["bash", "-lc", command]
    )
    try:
        proc = subprocess.run(
            shell_args,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(5, min(int(timeout), 300)),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "passed": False, "error": f"Komut {timeout} saniyede tamamlanamadı."}

    elapsed = round(time.perf_counter() - t0, 2)
    combined = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
    return {
        "ok": True,
        "passed": proc.returncode == 0,
        "returncode": proc.returncode,
        "duration_seconds": elapsed,
        "cwd": str(root),
        "output": combined[:10000] or "(çıktı yok)",
    }


def register_coding_agent_tools(registry: ToolRegistry, settings: Settings) -> None:
    """Register Claude Code-grade navigation, search, surgical edit, diff, and test tools."""
    registry.register(
        name="project_tree",
        description="Proje klasörünün ağaç yapısını döndürür (.git, .venv, node_modules hariç).",
        parameters={
            "type": "object",
            "properties": {
                "root_dir": {"type": "string", "default": "."},
                "max_depth": {"type": "integer", "default": 3},
                "max_entries": {"type": "integer", "default": 160},
            },
        },
        handler=build_project_tree,
    )
    registry.register(
        name="glob_files",
        description="Klasör içinde glob deseniyle hızlı dosya arar (ör. '*.py', 'src/**/*.ts').",
        parameters={
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "root_dir": {"type": "string", "default": "."},
                "max_results": {"type": "integer", "default": 60},
            },
            "required": ["pattern"],
        },
        handler=glob_files,
    )
    registry.register(
        name="grep_in_files",
        description="Proje dosyaları içinde metin veya regex arar; dosya yolu, satır numarası ve içeriği döndürür.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "root_dir": {"type": "string", "default": "."},
                "is_regex": {"type": "boolean", "default": False},
                "case_insensitive": {"type": "boolean", "default": True},
                "file_glob": {"type": "string", "default": "*"},
                "max_results": {"type": "integer", "default": 60},
            },
            "required": ["query"],
        },
        handler=grep_in_files,
    )
    registry.register(
        name="read_file_lines",
        description="Bir dosyanın belirtilen satır aralığını satır numaralarıyla okur (büyük dosyalar için idealdir).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer", "default": 1},
                "end_line": {"type": "integer", "default": 200},
            },
            "required": ["path"],
        },
        handler=read_file_lines,
    )
    registry.register(
        name="edit_file_block",
        description="Dosyadaki tam eşleşen bir kod bloğunu cerrahi olarak değiştirir ve unified diff üretir. Tüm dosyayı baştan yazmak yerine bunu kullan.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_text": {"type": "string", "description": "Değiştirilecek mevcut tam metin bloğu"},
                "new_text": {"type": "string", "description": "Yerine yazılacak yeni metin bloğu"},
                "allow_multiple": {"type": "boolean", "default": False},
            },
            "required": ["path", "old_text", "new_text"],
        },
        handler=edit_file_block,
    )
    registry.register(
        name="git_diff_summary",
        description="Git deposundaki değişiklik durumunu (git status) ve birleşik diff çıktısını döndürür.",
        parameters={
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "default": "."},
                "max_chars": {"type": "integer", "default": 12000},
            },
        },
        handler=git_diff_summary,
    )
    registry.register(
        name="create_git_checkpoint",
        description="Büyük değişikliklerden önce git commit noktası oluşturur (onay gerektirir).",
        parameters={
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "default": "."},
                "message": {"type": "string", "default": "jarvis: checkpoint"},
            },
        },
        handler=create_git_checkpoint,
    )
    registry.register(
        name="run_tests_or_check",
        description="Proje klasöründe test, derleme veya linter çalıştırır ve süre + geçti/kaldı sonucunu döndürür.",
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "default": "python -m pytest -q"},
                "cwd": {"type": "string", "default": "."},
                "timeout": {"type": "integer", "default": 60},
            },
        },
        handler=run_tests_or_check,
    )
