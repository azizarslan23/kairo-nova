"""Claude Code-style 3-pane IDE Workbench tab (File Explorer + Line-Numbered Editor + Live Terminal & Git Diff)."""

from __future__ import annotations

import os
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Callable

import customtkinter as ctk

BG_DARK = "#080d17"
BG_PANEL = "#0e1525"
BG_CARD = "#131c31"
BG_INPUT = "#1a2642"
BG_EDITOR = "#0b1120"
BG_GUTTER = "#090f1d"
ACCENT = "#00d4ff"
TEXT_MAIN = "#e6eef8"
TEXT_MUTED = "#8fa3bf"
SUCCESS = "#22c55e"
DANGER = "#ef4444"
WARNING = "#f59e0b"

_SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules",
    ".pytest_cache", ".mypy_cache", "dist", "build",
}


def _file_icon(path: Path) -> str:
    if path.is_dir():
        return "📁"
    ext = path.suffix.lower()
    return {
        ".py": "🐍",
        ".pyw": "🐍",
        ".js": "🟨",
        ".ts": "🔷",
        ".json": "📋",
        ".md": "📝",
        ".txt": "📄",
        ".html": "🌐",
        ".css": "🎨",
        ".bat": "⚙️",
        ".ps1": "⚙️",
        ".env": "🔐",
        ".pdf": "📕",
        ".png": "🖼️",
        ".jpg": "🖼️",
    }.get(ext, "📄")


class CodeStudioTab:
    """Self-contained IDE workbench frame embedded inside JarvisDesktopApp."""

    def __init__(
        self,
        parent: Any,
        initial_workspace: Path,
        on_ask_jarvis: Callable[[str], None],
        on_workspace_changed: Callable[[Path], None] | None = None,
    ) -> None:
        self.workspace = initial_workspace.resolve()
        self.on_ask_jarvis = on_ask_jarvis
        self.on_workspace_changed = on_workspace_changed

        self.current_file: Path | None = None
        self._dirty = False
        self._proc: subprocess.Popen[str] | None = None

        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.frame.grid_rowconfigure(1, weight=1)
        self.frame.grid_columnconfigure(0, weight=1)

        self._configure_ttk_theme()
        self._build_toolbar()
        self._build_panes()
        self.refresh_tree()
        self.refresh_diff()

    def _configure_ttk_theme(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Jarvis.Treeview",
            background=BG_PANEL,
            foreground=TEXT_MAIN,
            fieldbackground=BG_PANEL,
            borderwidth=0,
            rowheight=24,
            font=("Segoe UI", 10),
        )
        style.map(
            "Jarvis.Treeview",
            background=[("selected", "#1c345a")],
            foreground=[("selected", ACCENT)],
        )

    def _build_toolbar(self) -> None:
        bar = ctk.CTkFrame(self.frame, fg_color=BG_CARD, corner_radius=10, height=44)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        bar.grid_columnconfigure(2, weight=1)

        ctk.CTkButton(
            bar, text="📂 Proje Seç", width=102, height=30,
            fg_color=BG_INPUT, hover_color="#273a63",
            command=self._choose_workspace,
        ).grid(row=0, column=0, padx=(10, 6), pady=7)

        ctk.CTkButton(
            bar, text="🔄", width=34, height=30,
            fg_color=BG_INPUT, hover_color="#273a63",
            command=self.refresh_tree,
        ).grid(row=0, column=1, padx=(0, 6), pady=7)

        self.ws_label = ctk.CTkLabel(
            bar, text=f"{self.workspace}", anchor="w",
            text_color=TEXT_MUTED, font=ctk.CTkFont(size=12),
        )
        self.ws_label.grid(row=0, column=2, padx=6, sticky="ew")

        ctk.CTkButton(
            bar, text="💾 Kaydet", width=82, height=30,
            fg_color="#0f766e", hover_color="#0d9488",
            command=self.save_current_file,
        ).grid(row=0, column=3, padx=3, pady=7)

        ctk.CTkButton(
            bar, text="▶ Çalıştır", width=84, height=30,
            fg_color="#1d4ed8", hover_color="#2563eb",
            command=self.run_current_file,
        ).grid(row=0, column=4, padx=3, pady=7)

        ctk.CTkButton(
            bar, text="🧪 Test", width=72, height=30,
            fg_color=BG_INPUT, hover_color="#273a63",
            command=lambda: self.run_terminal_command("python -m pytest -q"),
        ).grid(row=0, column=5, padx=3, pady=7)

        ctk.CTkButton(
            bar, text="🤖 Jarvis'e Sor", width=112, height=30,
            fg_color=ACCENT, hover_color="#00b4d8",
            text_color="#04101c", font=ctk.CTkFont(weight="bold"),
            command=self._ask_jarvis_about_code,
        ).grid(row=0, column=6, padx=(4, 10), pady=7)

    def _build_panes(self) -> None:
        # Outer horizontal split: File Explorer | (Editor / Terminal+Diff)
        h_paned = tk.PanedWindow(self.frame, orient="horizontal", bg=BG_DARK, sashwidth=5, sashrelief="flat")
        h_paned.grid(row=1, column=0, sticky="nsew")

        # --- Left Pane: File Explorer ---
        explorer = ctk.CTkFrame(h_paned, fg_color=BG_PANEL, corner_radius=10, width=250)
        explorer.grid_rowconfigure(1, weight=1)
        explorer.grid_columnconfigure(0, weight=1)

        self.filter_entry = ctk.CTkEntry(
            explorer, placeholder_text="🔍 Dosya filtrele...",
            height=30, fg_color=BG_INPUT, border_width=0,
        )
        self.filter_entry.grid(row=0, column=0, padx=8, pady=8, sticky="ew")
        self.filter_entry.bind("<KeyRelease>", lambda _e: self.refresh_tree())

        tree_wrap = tk.Frame(explorer, bg=BG_PANEL)
        tree_wrap.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 8))
        tree_wrap.grid_rowconfigure(0, weight=1)
        tree_wrap.grid_columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(tree_wrap, style="Jarvis.Treeview", show="tree")
        tree_scroll = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        tree_scroll.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self._node_paths: dict[str, Path] = {}

        h_paned.add(explorer, minsize=180, width=240)

        # --- Right Vertical Split: Editor | Terminal & Diff ---
        v_paned = tk.PanedWindow(h_paned, orient="vertical", bg=BG_DARK, sashwidth=5, sashrelief="flat")
        h_paned.add(v_paned, minsize=460)

        # Center: Code Editor
        editor_card = ctk.CTkFrame(v_paned, fg_color=BG_PANEL, corner_radius=10)
        editor_card.grid_rowconfigure(1, weight=1)
        editor_card.grid_columnconfigure(0, weight=1)

        ed_hdr = ctk.CTkFrame(editor_card, fg_color=BG_CARD, corner_radius=0, height=30)
        ed_hdr.grid(row=0, column=0, sticky="ew")
        self.file_label = ctk.CTkLabel(
            ed_hdr, text="Bir dosya açmak için soldan çift tıkla",
            text_color=TEXT_MAIN, font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.file_label.pack(side="left", padx=12, pady=4)
        self.cursor_label = ctk.CTkLabel(
            ed_hdr, text="Ln 1, Col 1",
            text_color=TEXT_MUTED, font=ctk.CTkFont(size=11),
        )
        self.cursor_label.pack(side="right", padx=12, pady=4)

        text_frame = tk.Frame(editor_card, bg=BG_EDITOR)
        text_frame.grid(row=1, column=0, sticky="nsew")
        text_frame.grid_rowconfigure(0, weight=1)
        text_frame.grid_columnconfigure(1, weight=1)

        self.line_gutter = tk.Text(
            text_frame, width=5, padx=6, pady=6,
            bg=BG_GUTTER, fg="#566b8a",
            font=("Consolas", 11), relief="flat", state="disabled",
            takefocus=0, highlightthickness=0,
        )
        self.line_gutter.grid(row=0, column=0, sticky="ns")

        self.editor = tk.Text(
            text_frame, wrap="none", undo=True, padx=8, pady=6,
            bg=BG_EDITOR, fg=TEXT_MAIN, insertbackground=ACCENT,
            selectbackground="#1f3b68",
            font=("Consolas", 11), relief="flat", highlightthickness=0,
            tabs=("4c",),
        )
        self.editor.grid(row=0, column=1, sticky="nsew")

        ed_vscroll = ttk.Scrollbar(text_frame, orient="vertical", command=self._on_editor_yscroll)
        ed_vscroll.grid(row=0, column=2, sticky="ns")
        ed_hscroll = ttk.Scrollbar(text_frame, orient="horizontal", command=self.editor.xview)
        ed_hscroll.grid(row=1, column=1, sticky="ew")
        self.editor.configure(yscrollcommand=lambda *args: (ed_vscroll.set(*args), self.line_gutter.yview_moveto(args[0])))
        self.editor.configure(xscrollcommand=ed_hscroll.set)

        self.editor.bind("<KeyRelease>", self._on_editor_change)
        self.editor.bind("<ButtonRelease-1>", lambda _e: self._update_cursor_status())
        self.editor.bind("<Control-s>", lambda _e: (self.save_current_file(), "break")[1])
        self.editor.bind("<Control-S>", lambda _e: (self.save_current_file(), "break")[1])

        v_paned.add(editor_card, minsize=220, height=380)

        # Bottom: Tabbed Terminal & Git Diff
        bottom_card = ctk.CTkFrame(v_paned, fg_color=BG_PANEL, corner_radius=10)
        bottom_card.grid_rowconfigure(0, weight=1)
        bottom_card.grid_columnconfigure(0, weight=1)

        self.bottom_tabs = ctk.CTkTabview(bottom_card, fg_color=BG_PANEL, segmented_button_fg_color=BG_CARD)
        self.bottom_tabs.grid(row=0, column=0, sticky="nsew", padx=6, pady=4)
        term_tab = self.bottom_tabs.add("💻 Terminal")
        diff_tab = self.bottom_tabs.add("🔀 Git Diff")

        # Terminal Tab
        term_tab.grid_rowconfigure(0, weight=1)
        term_tab.grid_columnconfigure(0, weight=1)
        self.term_output = tk.Text(
            term_tab, bg="#050911", fg="#cbd5e1",
            font=("Consolas", 10), relief="flat", padx=8, pady=6,
            state="disabled", highlightthickness=0,
        )
        self.term_output.tag_configure("cmd", foreground=ACCENT)
        self.term_output.tag_configure("err", foreground="#fca5a5")
        self.term_output.tag_configure("ok", foreground=SUCCESS)
        self.term_output.grid(row=0, column=0, sticky="nsew", padx=2, pady=(2, 6))

        term_bar = ctk.CTkFrame(term_tab, fg_color="transparent")
        term_bar.grid(row=1, column=0, sticky="ew")
        term_bar.grid_columnconfigure(0, weight=1)
        self.term_entry = ctk.CTkEntry(
            term_bar, placeholder_text="PowerShell / Python / pytest komutu çalıştır...",
            height=32, fg_color=BG_INPUT, border_width=0, font=ctk.CTkFont(family="Consolas", size=12),
        )
        self.term_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.term_entry.bind("<Return>", lambda _e: self._on_term_enter())
        ctk.CTkButton(term_bar, text="▶", width=42, height=32, fg_color=ACCENT, text_color="#04101c", command=self._on_term_enter).grid(row=0, column=1, padx=2)
        ctk.CTkButton(term_bar, text="⏹", width=42, height=32, fg_color="#3f1d28", hover_color=DANGER, command=self._stop_terminal).grid(row=0, column=2, padx=2)
        ctk.CTkButton(term_bar, text="🧹", width=42, height=32, fg_color=BG_INPUT, command=self._clear_terminal).grid(row=0, column=3, padx=(2, 0))

        # Diff Tab
        diff_tab.grid_rowconfigure(1, weight=1)
        diff_tab.grid_columnconfigure(0, weight=1)
        diff_bar = ctk.CTkFrame(diff_tab, fg_color="transparent")
        diff_bar.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.diff_status = ctk.CTkLabel(diff_bar, text="Git durumu kontrol ediliyor...", text_color=TEXT_MUTED, font=ctk.CTkFont(size=12))
        self.diff_status.pack(side="left", padx=4)
        ctk.CTkButton(diff_bar, text="📸 Checkpoint Al", width=120, height=26, fg_color="#0f766e", command=self._take_checkpoint).pack(side="right", padx=4)
        ctk.CTkButton(diff_bar, text="🔄 Yenile", width=80, height=26, fg_color=BG_INPUT, command=self.refresh_diff).pack(side="right", padx=4)

        self.diff_view = tk.Text(
            diff_tab, bg="#050911", fg=TEXT_MAIN,
            font=("Consolas", 10), relief="flat", padx=8, pady=6,
            state="disabled", highlightthickness=0,
        )
        self.diff_view.tag_configure("add", foreground="#4ade80", background="#0b2416")
        self.diff_view.tag_configure("del", foreground="#f87171", background="#2a1014")
        self.diff_view.tag_configure("hunk", foreground=ACCENT)
        self.diff_view.tag_configure("meta", foreground=TEXT_MUTED)
        self.diff_view.grid(row=1, column=0, sticky="nsew")

        v_paned.add(bottom_card, minsize=160, height=220)

    def _on_editor_yscroll(self, *args: str) -> None:
        self.editor.yview(*args)
        self.line_gutter.yview(*args)

    def _choose_workspace(self) -> None:
        selected = filedialog.askdirectory(initialdir=str(self.workspace), title="Proje Klasörü Seç")
        if selected:
            self.workspace = Path(selected).resolve()
            self.ws_label.configure(text=str(self.workspace))
            self.refresh_tree()
            self.refresh_diff()
            if self.on_workspace_changed:
                self.on_workspace_changed(self.workspace)

    def refresh_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._node_paths.clear()
        query = self.filter_entry.get().strip().lower() if hasattr(self, "filter_entry") else ""

        def _populate(parent_id: str, directory: Path, depth: int) -> None:
            if depth > 4:
                return
            try:
                entries = sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            except PermissionError:
                return
            for entry in entries:
                if entry.name in _SKIP_DIRS:
                    continue
                if entry.is_file() and query and query not in entry.name.lower():
                    continue
                node = self.tree.insert(
                    parent_id, "end",
                    text=f" {_file_icon(entry)}  {entry.name}",
                    open=(depth == 0 or bool(query)),
                )
                self._node_paths[node] = entry
                if entry.is_dir():
                    _populate(node, entry, depth + 1)

        _populate("", self.workspace, 0)

    def _on_tree_double_click(self, _event: Any = None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        target = self._node_paths.get(sel[0])
        if target and target.is_file():
            self.open_file(target)

    def open_file(self, path: Path) -> None:
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            self._append_terminal(f"Dosya açılamadı ({path.name}): {exc}\n", "err")
            return
        self.current_file = path.resolve()
        self._dirty = False
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", content)
        self._update_file_header()
        self._update_line_numbers()
        self._update_cursor_status()

    def _update_file_header(self) -> None:
        if not self.current_file:
            self.file_label.configure(text="Bir dosya açmak için soldan çift tıkla")
            return
        dot = " ●" if self._dirty else ""
        try:
            rel = self.current_file.relative_to(self.workspace).as_posix()
        except ValueError:
            rel = self.current_file.name
        self.file_label.configure(text=f"{_file_icon(self.current_file)}  {rel}{dot}")

    def _update_line_numbers(self) -> None:
        line_count = int(self.editor.index("end-1c").split(".")[0])
        nums = "\n".join(str(i) for i in range(1, max(1, line_count) + 1))
        self.line_gutter.configure(state="normal")
        self.line_gutter.delete("1.0", "end")
        self.line_gutter.insert("1.0", nums)
        self.line_gutter.configure(state="disabled")

    def _update_cursor_status(self) -> None:
        idx = self.editor.index("insert")
        line, col = idx.split(".")
        self.cursor_label.configure(text=f"Ln {line}, Col {int(col) + 1}")

    def _on_editor_change(self, _event: Any = None) -> None:
        if self.current_file and not self._dirty:
            self._dirty = True
            self._update_file_header()
        self._update_line_numbers()
        self._update_cursor_status()

    def save_current_file(self) -> None:
        if not self.current_file:
            return
        content = self.editor.get("1.0", "end-1c")
        self.current_file.write_text(content, encoding="utf-8")
        self._dirty = False
        self._update_file_header()
        self._append_terminal(f"💾 Kaydedildi: {self.current_file.name}\n", "ok")
        self.refresh_diff()

    def run_current_file(self) -> None:
        if not self.current_file:
            self._append_terminal("Çalıştırılacak açık dosya yok.\n", "err")
            return
        if self._dirty:
            self.save_current_file()
        if self.current_file.suffix.lower() in {".py", ".pyw"}:
            self.run_terminal_command(f'python "{self.current_file}"')
        else:
            self._append_terminal(f"Bu dosya türü doğrudan Python ile çalıştırılamıyor: {self.current_file.name}\n", "err")

    def _ask_jarvis_about_code(self) -> None:
        try:
            selected = self.editor.get("sel.first", "sel.last").strip()
        except tk.TclError:
            selected = ""
        if self.current_file:
            file_ctx = f"Aktif proje: {self.workspace}\nAçık dosya: {self.current_file}"
        else:
            file_ctx = f"Aktif proje: {self.workspace}"
        if selected:
            prompt = f"{file_ctx}\n\nSeçili kodu incele, varsa hataları veya iyileştirmeleri öner:\n```\n{selected[:3000]}\n```"
        else:
            prompt = f"{file_ctx}\n\nBu dosya/proje hakkında yardımcı olmaya hazırsan yapısını kısaca analiz et (`project_tree` / `read_file_lines`)."
        self.on_ask_jarvis(prompt)

    def _on_term_enter(self) -> None:
        cmd = self.term_entry.get().strip()
        if not cmd:
            return
        self.term_entry.delete(0, "end")
        self.run_terminal_command(cmd)

    def _append_terminal(self, text: str, tag: str | None = None) -> None:
        def _write() -> None:
            self.term_output.configure(state="normal")
            if tag:
                self.term_output.insert("end", text, tag)
            else:
                self.term_output.insert("end", text)
            self.term_output.see("end")
            self.term_output.configure(state="disabled")

        self.frame.after(0, _write)

    def _clear_terminal(self) -> None:
        self.term_output.configure(state="normal")
        self.term_output.delete("1.0", "end")
        self.term_output.configure(state="disabled")

    def _stop_terminal(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            self._append_terminal("\n⏹ Süreç durduruldu.\n", "err")

    def run_terminal_command(self, cmd: str) -> None:
        self.bottom_tabs.set("💻 Terminal")
        self._append_terminal(f"\n> {cmd}\n", "cmd")

        def _worker() -> None:
            try:
                args = (
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd]
                    if os.name == "nt"
                    else ["bash", "-lc", cmd]
                )
                self._proc = subprocess.Popen(
                    args, cwd=self.workspace,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace",
                )
                out, err = self._proc.communicate(timeout=120)
                if out:
                    self._append_terminal(out)
                if err:
                    self._append_terminal(err, "err")
                rc = self._proc.returncode
                self._append_terminal(f"[çıkış kodu: {rc}]\n", "ok" if rc == 0 else "err")
                self.frame.after(0, self.refresh_diff)
            except subprocess.TimeoutExpired:
                self._stop_terminal()
                self._append_terminal("Komut 120 sn zaman aşımına uğradı.\n", "err")
            except Exception as exc:
                self._append_terminal(f"Terminal hatası: {exc}\n", "err")

        threading.Thread(target=_worker, daemon=True).start()

    def refresh_diff(self) -> None:
        if not (self.workspace / ".git").exists():
            self.diff_status.configure(text="Bu klasör bir Git deposu değil.")
            self.diff_view.configure(state="normal")
            self.diff_view.delete("1.0", "end")
            self.diff_view.insert("1.0", "Git diff görüntülemek için bir Git deposu açın.")
            self.diff_view.configure(state="disabled")
            return
        try:
            st = subprocess.run(
                ["git", "status", "-s"], cwd=self.workspace,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8,
            ).stdout.strip()
            df = subprocess.run(
                ["git", "diff", "--no-color"], cwd=self.workspace,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=12,
            ).stdout
            count = len(st.splitlines()) if st else 0
            self.diff_status.configure(text=f"Değişen dosya: {count}" if count else "Çalışma dizini temiz ✓")

            self.diff_view.configure(state="normal")
            self.diff_view.delete("1.0", "end")
            if not df.strip():
                self.diff_view.insert("1.0", st or "Kaydedilmemiş fark bulunmuyor.", "meta")
            else:
                for line in df.splitlines():
                    tag = "meta"
                    if line.startswith("+++") or line.startswith("---"):
                        tag = "meta"
                    elif line.startswith("+"):
                        tag = "add"
                    elif line.startswith("-"):
                        tag = "del"
                    elif line.startswith("@@"):
                        tag = "hunk"
                    self.diff_view.insert("end", line + "\n", tag)
            self.diff_view.configure(state="disabled")
        except Exception as exc:
            self.diff_status.configure(text=f"Git hatası: {exc}")

    def _take_checkpoint(self) -> None:
        self.on_ask_jarvis(
            f"create_git_checkpoint aracını '{self.workspace}' için 'jarvis: studio checkpoint' mesajıyla çalıştır."
        )
