"""Tkinter 桌面界面：只读扫描、候选列表、显式确认后移到 Windows 回收站。"""

from __future__ import annotations

import argparse
import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from . import __version__
from .deletion import (
    DeletePlan,
    DeleteRejected,
    DeletionOutcome,
    DeletionResult,
    OutcomeStatus,
    build_delete_plan,
    move_to_recycle_bin,
)
from .models import BackupCandidate, ScanIssue, ScanResult
from .recycle_bin import RecycleBackend, WindowsRecycleBin
from .rules import (
    BackupRules,
    RuleError,
    default_config_path,
    load_rules,
    rules_from_fields,
    save_rules,
)
from .safety import RootRejected, normalize_scan_root
from .scanner import BackupScanner
from .state import (
    StateError,
    load_scan_roots,
    save_scan_roots,
    state_path_for_config,
)
from .ui_theme import COLORS, RoundedCard, apply_theme, font
from .view import (
    DEFAULT_SORT_LABEL,
    KIND_FILTER_LABELS,
    KIND_FILTER_VALUES_BY_LABEL,
    SORT_BY_LABEL,
    SORT_OPTIONS,
    SelectionState,
    SortOption,
    filter_candidates,
    format_candidate_size,
    format_local_time,
    format_modpack,
    format_selection_summary,
    format_size,
    sort_candidates,
)

POLL_INTERVAL_MS = 45
UNCHECKED_GLYPH = "☐"
CHECKED_GLYPH = "☑"


def _compact_path(path: str, max_chars: int = 64) -> str:
    if len(path) <= max_chars:
        return path
    keep = max_chars - 1
    head = max(1, keep // 2)
    tail = max(1, keep - head)
    return path[:head].rstrip("\\/") + "…" + path[-tail:].lstrip("\\/")


ISSUE_LABELS = {
    "permission_denied": "权限不足",
    "not_found": "路径消失",
    "skipped_link": "已跳过链接/联接",
    "access_error": "访问错误",
    "protected_path": "受保护路径",
    "root_not_found": "根目录不存在",
    "root_not_directory": "根目录不是文件夹",
    "root_reparse": "链接/联接路径",
    "root_unreadable": "根目录无法读取",
    "root_invalid": "根目录无效",
    "scan_error": "扫描错误",
}


class RuleEditorDialog(tk.Toplevel):
    """编辑候选规则的模态窗口；按“目录”和“归档”分页。"""

    def __init__(
        self,
        parent: tk.Misc,
        rules: BackupRules,
        on_save: Callable[[BackupRules], bool],
    ) -> None:
        super().__init__(parent)
        self.title("识别规则设置")
        self.transient(parent)
        self.resizable(True, True)
        self.configure(bg=COLORS["page"])
        self.geometry("920x700")
        self.minsize(800, 620)
        self.on_save = on_save
        self._build(parent, rules)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _event: self.destroy())
        self.grab_set()
        self.patterns_text.focus_set()

    def _build(self, parent: tk.Misc, rules: BackupRules) -> None:
        frame = tk.Frame(self, bg=COLORS["page"], padx=22, pady=18)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        intro = (
            "规则只产生“候选备份”，不读取归档内容，也不保证可安全删除。\n"
            "默认按已知备份位置、备份词或日期命名匹配，不再把所有 ZIP/7z 都列出。"
        )
        tk.Label(
            frame,
            text=intro,
            justify="left",
            wraplength=840,
            bg=COLORS["page"],
            fg=COLORS["text_secondary"],
            font=font(10),
        ).grid(
            row=0, column=0, sticky="w", pady=(0, 10)
        )
        self.notebook = ttk.Notebook(frame)
        self.notebook.grid(row=1, column=0, sticky="nsew")

        dir_tab = ttk.Frame(self.notebook, padding=(16, 14))
        archive_tab = ttk.Frame(self.notebook, padding=(16, 14))
        self.notebook.add(dir_tab, text="文件夹与备份目录")
        self.notebook.add(archive_tab, text="归档与识别方式")
        dir_tab.columnconfigure(0, weight=1)
        dir_tab.rowconfigure(1, weight=1)
        archive_tab.columnconfigure(0, weight=1)
        archive_tab.rowconfigure(3, weight=1)

        ttk.Label(
            dir_tab,
            text="单个文件夹备份的名称 / 通配符（每行一个；命中后整个文件夹作为一项，不再进入内部找归档）",
        ).grid(row=0, column=0, sticky="w", pady=(0, 4))
        patterns_wrap = ttk.Frame(dir_tab)
        patterns_wrap.grid(row=1, column=0, sticky="nsew")
        patterns_wrap.columnconfigure(0, weight=1)
        patterns_wrap.rowconfigure(0, weight=1)
        self.patterns_text = tk.Text(
            patterns_wrap,
            wrap="none",
            height=9,
            width=76,
            relief="flat",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
            bg=COLORS["surface_alt"],
            fg=COLORS["text"],
            padx=8,
            pady=6,
            undo=True,
        )
        scroll = ttk.Scrollbar(patterns_wrap, orient="vertical", command=self.patterns_text.yview)
        self.patterns_text.configure(yscrollcommand=scroll.set)
        self.patterns_text.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.patterns_text.insert("1.0", "\n".join(rules.folder_patterns))

        ttk.Label(
            dir_tab,
            text="已知备份存储目录名（逗号或空白分隔；它们是容器，内部具体备份会单独列出）",
        ).grid(row=2, column=0, sticky="w", pady=(10, 3))
        self.backup_container_names_var = tk.StringVar(
            value=", ".join(rules.backup_container_names)
        )
        ttk.Entry(dir_tab, textvariable=self.backup_container_names_var).grid(
            row=3, column=0, sticky="ew"
        )
        ttk.Label(
            dir_tab,
            text=(
                "默认容器：backups、backup（FTB / Advanced / Textile 等）、simplebackups、bkups、备份。"
                "\nSimple Backups 时间戳备份链按整组列出；Bkups 只查看 Manual / Auto / Exit。"
            ),
            foreground=COLORS["text_secondary"],
            justify="left",
            wraplength=820,
        ).grid(row=4, column=0, sticky="w", pady=(3, 8))
        ttk.Label(
            dir_tab,
            text="排除的目录名（逗号或空白分隔；这些目录整棵跳过，不按文件名/位置找候选）",
        ).grid(row=5, column=0, sticky="w", pady=(0, 3))
        self.excluded_dirs_var = tk.StringVar(
            value=", ".join(rules.excluded_directory_names)
        )
        ttk.Entry(dir_tab, textvariable=self.excluded_dirs_var).grid(
            row=6, column=0, sticky="ew"
        )
        self.excluded_hint_label = ttk.Label(
            dir_tab,
            text=(
                "默认跳过 mods、resourcepacks、shaderpacks、datapacks、libraries、assets、\n"
                "screenshots、logs、crash-reports、.git、cache、.cache。\n"
                "versions 不排除：版本隔离实例里的备份仍会被识别。"
            ),
            foreground=COLORS["text_secondary"],
            wraplength=820,
            justify="left",
        )
        self.excluded_hint_label.grid(row=7, column=0, sticky="w", pady=(3, 0))

        ttk.Label(
            archive_tab,
            text="归档扩展名（空格、逗号或分号分隔；.zip、.tar.zst 等可省略前导点）",
        ).grid(row=0, column=0, sticky="w", pady=(0, 3))
        self.extensions_var = tk.StringVar(value=" ".join(rules.archive_extensions))
        ttk.Entry(archive_tab, textvariable=self.extensions_var).grid(
            row=1, column=0, sticky="ew", pady=(0, 9)
        )
        ttk.Label(
            archive_tab,
            text="归档文件名的备份词 / 通配符（每行一个；仅用于不在已知备份目录内的归档）",
        ).grid(row=2, column=0, sticky="w", pady=(0, 4))
        archive_wrap = ttk.Frame(archive_tab)
        archive_wrap.grid(row=3, column=0, sticky="nsew")
        archive_wrap.columnconfigure(0, weight=1)
        archive_wrap.rowconfigure(0, weight=1)
        self.archive_patterns_text = tk.Text(
            archive_wrap,
            wrap="none",
            height=5,
            width=76,
            relief="flat",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
            bg=COLORS["surface_alt"],
            fg=COLORS["text"],
            padx=8,
            pady=6,
            undo=True,
        )
        archive_scroll = ttk.Scrollbar(
            archive_wrap, orient="vertical", command=self.archive_patterns_text.yview
        )
        self.archive_patterns_text.configure(yscrollcommand=archive_scroll.set)
        self.archive_patterns_text.grid(row=0, column=0, sticky="nsew")
        archive_scroll.grid(row=0, column=1, sticky="ns")
        self.archive_patterns_text.insert("1.0", "\n".join(rules.archive_name_patterns))
        ttk.Label(
            archive_tab,
            text=(
                "已知备份目录（backups、backup、simplebackups、bkups、备份）内的归档按位置入选；"
                "\n目录外还可用备份词，或含日期的名称（如 2025-05-06、World_2025.05.06_17-01-02）。"
            ),
            foreground=COLORS["text_secondary"],
            justify="left",
            wraplength=820,
        ).grid(row=4, column=0, sticky="w", pady=(4, 8))
        self.include_all_var = tk.BooleanVar(value=rules.include_all_archives)
        ttk.Checkbutton(
            archive_tab,
            text="列出所有已配置扩展名的归档（旧行为，容易把普通压缩包当成备份；默认关闭）",
            variable=self.include_all_var,
        ).grid(row=5, column=0, sticky="w")

        buttons = tk.Frame(frame, bg=COLORS["page"])
        buttons.grid(row=2, column=0, sticky="e", pady=(14, 0))
        ttk.Button(
            buttons, text="取消", style="Secondary.TButton", command=self.destroy
        ).grid(row=0, column=0, padx=(0, 8))
        ttk.Button(
            buttons, text="保存并应用", style="Primary.TButton", command=self._save
        ).grid(row=0, column=1)
        self.update_idletasks()
        try:
            x = parent.winfo_rootx() + max(25, (parent.winfo_width() - 920) // 2)
            y = parent.winfo_rooty() + max(25, (parent.winfo_height() - 700) // 2)
            self.geometry(f"920x700+{x}+{y}")
        except tk.TclError:
            pass

    def _save(self) -> None:
        try:
            new_rules = rules_from_fields(
                self.patterns_text.get("1.0", "end-1c"),
                self.extensions_var.get(),
                archive_name_patterns_text=self.archive_patterns_text.get("1.0", "end-1c"),
                backup_container_names_text=self.backup_container_names_var.get(),
                excluded_directory_names_text=self.excluded_dirs_var.get(),
                include_all_archives=self.include_all_var.get(),
            )
            if self.on_save(new_rules):
                self.destroy()
        except RuleError as exc:
            messagebox.showerror("规则不合法", str(exc), parent=self)


class DeleteConfirmationDialog(tk.Toplevel):
    """显式确认窗口：列出数量、总大小和每项完整路径；默认焦点在取消。"""

    def __init__(
        self,
        parent: tk.Misc,
        plan: DeletePlan,
        on_confirm: Callable[[DeletePlan], bool],
    ) -> None:
        super().__init__(parent)
        self.title("确认移到回收站")
        self.transient(parent)
        self.resizable(True, True)
        self.configure(bg=COLORS["page"])
        self._dialog_height = min(620, max(460, 380 + min(plan.count, 8) * 30))
        self.geometry(f"900x{self._dialog_height}")
        self.minsize(740, 460)
        self.plan = plan
        self.on_confirm = on_confirm
        self._done = False
        self._build(parent)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _event: self._cancel())
        self.update_idletasks()
        try:
            x = parent.winfo_rootx() + max(25, (parent.winfo_width() - 900) // 2)
            y = parent.winfo_rooty() + max(
                25, (parent.winfo_height() - self._dialog_height) // 2
            )
            self.geometry(f"900x{self._dialog_height}+{x}+{y}")
        except tk.TclError:
            pass
        self.grab_set()
        self.cancel_button.focus_set()

    def _build(self, parent: tk.Misc) -> None:
        frame = tk.Frame(self, bg=COLORS["page"], padx=22, pady=18)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        header = RoundedCard(
            frame,
            outer_bg=COLORS["page"],
            surface=COLORS["warning_bg"],
            border=COLORS["warning_border"],
            radius=16,
            padding=(16, 12),
        )
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.body.columnconfigure(0, weight=1)
        self.header_label = tk.Label(
            header.body,
            text=f"即将把已勾选的 {self.plan.count} 项候选备份移到 Windows 回收站",
            bg=COLORS["warning_bg"],
            fg=COLORS["warning_text"],
            font=font(13, "bold"),
            anchor="w",
            justify="left",
        )
        self.header_label.grid(row=0, column=0, sticky="ew")

        text_wrap = tk.Frame(frame, bg=COLORS["page"])
        text_wrap.grid(row=1, column=0, sticky="nsew")
        text_wrap.columnconfigure(0, weight=1)
        text_wrap.rowconfigure(0, weight=1)
        lines = []
        for index, item in enumerate(self.plan.candidates, start=1):
            lines.append(f"{index}. {item.path}")
            lines.append(f"    {item.kind.label} · {format_candidate_size(item)}")
        self.items_text = tk.Text(
            text_wrap,
            height=min(12, max(3, self.plan.count * 2 + 1)),
            wrap="none",
            relief="flat",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            bg=COLORS["surface"],
            fg=COLORS["text"],
            padx=10,
            pady=8,
            font=font(10),
            takefocus=False,
        )
        vertical = ttk.Scrollbar(text_wrap, orient="vertical", command=self.items_text.yview)
        horizontal = ttk.Scrollbar(text_wrap, orient="horizontal", command=self.items_text.xview)
        self.items_text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.items_text.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.items_text.insert("1.0", "\n".join(lines))
        self.items_text.configure(state="disabled")

        self.summary_label = tk.Label(
            frame,
            text=f"数量：{self.plan.count} 项    合计大小：{format_size(self.plan.total_bytes)}（按当前扫描结果）",
            bg=COLORS["page"],
            fg=COLORS["text"],
            font=font(12, "bold"),
        )
        self.summary_label.grid(row=2, column=0, sticky="w", pady=(10, 5))
        self.safety_label = tk.Label(
            frame,
            text=(
                "只会处理上面完整列出的已勾选项。移到回收站不会立即释放磁盘空间；"
                "如需释放空间，请在核对回收站内容后自行决定是否清空。\n"
                "本程序不会清空回收站，也不会自动执行永久删除。"
            ),
            bg=COLORS["page"],
            fg=COLORS["text_secondary"],
            font=font(10),
            justify="left",
            wraplength=830,
        )
        self.safety_label.grid(row=3, column=0, sticky="w", pady=(0, 5))
        self.permanent_var = tk.BooleanVar(value=False)
        self.permanent_check = ttk.Checkbutton(
            frame,
            text="永久删除（本版禁用；回收站不可用时也不会改用永久删除）",
            variable=self.permanent_var,
            style="Page.TCheckbutton",
            state="disabled",
        )
        self.permanent_check.grid(row=4, column=0, sticky="w", pady=(0, 6))

        buttons = tk.Frame(frame, bg=COLORS["page"])
        buttons.grid(row=5, column=0, sticky="e")
        self.cancel_button = ttk.Button(
            buttons,
            text="取消",
            style="Secondary.TButton",
            command=self._cancel,
        )
        self.cancel_button.grid(row=0, column=0, padx=(0, 8))
        self.confirm_button = ttk.Button(
            buttons,
            text=f"确认移到回收站（{self.plan.count} 项）",
            style="Danger.TButton",
            command=self._confirm,
        )
        self.confirm_button.grid(row=0, column=1)

    def _cancel(self) -> None:
        if self._done:
            return
        self._done = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    def _confirm(self) -> None:
        if self._done:
            return
        self._done = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        accepted = self.on_confirm(self.plan)
        if accepted is False:
            self._done = False
            try:
                self.grab_set()
            except tk.TclError:
                pass
            return
        self.destroy()


class BackupCleanerApp:
    """主窗口控制器；后台线程只通过队列与界面通信，不直接调用 Tk。"""

    def __init__(
        self,
        root: tk.Tk,
        *,
        rules: BackupRules | None = None,
        config_path: Path | str | None = None,
        state_path: Path | str | None = None,
        startup_notice: str | None = None,
        scanner_factory: Callable[[BackupRules], BackupScanner] | None = None,
    ) -> None:
        self.root = root
        self.rules = rules or BackupRules()
        self.config_path = Path(config_path) if config_path is not None else None
        if state_path is not None:
            self.state_path: Path | None = Path(state_path)
        elif self.config_path is not None:
            self.state_path = state_path_for_config(self.config_path)
        else:
            self.state_path = None
        self._state_notice: str | None = None
        self.startup_notice = startup_notice
        self.scanner_factory: Callable[[BackupRules], BackupScanner] = (
            scanner_factory or (lambda current_rules: BackupScanner(current_rules))
        )

        self.roots: list[str] = self._load_remembered_roots()
        self.candidates: list[BackupCandidate] = []
        self.issues: list[ScanIssue] = []
        self.last_result: ScanResult | None = None
        self.selection = SelectionState()
        self._visible: list[BackupCandidate] = []
        self._visible_by_iid: dict[str, str] = {}

        self.scan_running = False
        self.scan_cancel_requested = False
        self._scan_cancel_event: threading.Event | None = None
        self._scan_token = 0
        self._scanned_so_far = 0
        self._queue: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._poll_after_id: str | None = None
        self._closing = False
        self._rules_dialog: RuleEditorDialog | None = None
        self.delete_running = False
        self.delete_cancel_requested = False
        self._delete_cancel_event: threading.Event | None = None
        self._delete_token = 0
        self._delete_plan: DeletePlan | None = None
        self._delete_outcomes: list[DeletionOutcome] = []
        self._delete_dialog: DeleteConfirmationDialog | None = None
        self.last_deletion_result: DeletionResult | None = None
        self._roots_panel_open = False
        self._advanced_panel_open = False
        self._report_expanded = False
        self._inspected_path: str | None = None
        self._report_summary = "报告 · 暂无记录"
        self._last_inspected: BackupCandidate | None = None
        self.recycle_backend_factory: Callable[[], RecycleBackend] = (
            lambda: WindowsRecycleBin()
        )

        self.filter_var = tk.StringVar()
        self.kind_var = tk.StringVar(value=KIND_FILTER_LABELS["all"])
        self.sort_var = tk.StringVar(value=DEFAULT_SORT_LABEL)
        self.summary_var = tk.StringVar()
        self.count_var = tk.StringVar()
        self.status_var = tk.StringVar(
            value="尚未扫描。请先添加具体文件夹，再点击“开始扫描（只读）”；程序不会自动扫描任何磁盘。"
        )
        self.root.title(f"MC 备份清理器 v{__version__}")
        self.root.configure(bg=COLORS["page"])
        icon_path = _resource_path("assets", "app.ico")
        if icon_path.is_file():
            try:
                self.root.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass
        self.root.geometry("1240x840")
        self.root.minsize(1200, 720)
        self._configure_styles()
        self._build_ui()
        self._refresh_roots_list()
        self._refresh_view()
        self._show_issues()
        self._update_controls()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_after_id = self.root.after(POLL_INTERVAL_MS, self._poll_queue)
        startup_parts: list[str] = []
        if startup_notice:
            startup_parts.append(
                f"读取规则文件失败，本次临时使用默认规则：{startup_notice}。"
                "修正或重新保存规则前，自定义规则不会生效。"
            )
        if self._state_notice:
            startup_parts.append(self._state_notice)
        if self.roots:
            startup_parts.append(
                f"已恢复上次的 {len(self.roots)} 个扫描根目录。不会自动扫描，请核对后点击“开始扫描（只读）”。"
            )
        if startup_parts:
            self._set_status(" ".join(startup_parts))
        self.filter_var.trace_add("write", self._on_filter_changed)

    # ------------------------------------------------------------------ 样式与布局
    def _configure_styles(self) -> None:
        apply_theme(self.root)

    def _build_ui(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        outer = tk.Frame(self.root, bg=COLORS["page"], padx=22, pady=16)
        outer.grid(row=0, column=0, sticky="nsew")
        self._outer = outer
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)

        # 1) 标题与安静的安全提醒
        header = tk.Frame(outer, bg=COLORS["page"])
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.columnconfigure(0, weight=1)
        title_row = tk.Frame(header, bg=COLORS["page"])
        title_row.grid(row=0, column=0, sticky="w")
        tk.Label(
            title_row,
            text="MC 备份清理器",
            font=font(21, "bold"),
            bg=COLORS["page"],
            fg=COLORS["text"],
        ).pack(side="left")
        tk.Label(
            title_row,
            text="  离线 · 只读 · 仅移到回收站  ",
            font=font(9),
            bg=COLORS["accent_soft"],
            fg=COLORS["accent_text"],
            pady=4,
        ).pack(side="left", padx=(12, 0))
        tk.Label(
            header,
            text="从 Minecraft 备份中找出候选，由你核对并确认后安全移到回收站。",
            font=font(10),
            bg=COLORS["page"],
            fg=COLORS["text_secondary"],
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.rules_button = ttk.Button(
            header, text="识别规则", style="Ghost.TButton", command=self.open_rules_dialog
        )
        self.rules_button.grid(row=0, column=1, rowspan=2, sticky="ne")

        banner_card = RoundedCard(
            outer,
            outer_bg=COLORS["page"],
            surface=COLORS["warning_bg"],
            border=COLORS["warning_border"],
            radius=16,
            padding=(16, 11),
        )
        banner_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        banner_card.body.columnconfigure(0, weight=1)
        self.banner_label = tk.Label(
            banner_card.body,
            text=(
                "ⓘ  候选备份，不代表绝对安全可删。请结合来源整合包、完整路径、时间和命中依据自行核对。\n"
                "    不会自动扫描任何磁盘或自动删除；扫描只读，移到回收站前还会再次复核。"
            ),
            bg=COLORS["warning_bg"],
            fg=COLORS["warning_text"],
            justify="left",
            anchor="w",
            font=font(10),
        )
        self.banner_label.grid(row=0, column=0, sticky="ew")

        # 2) 扫描范围：平时只是一句话，需要时才展开管理区。
        scope_card = RoundedCard(
            outer,
            outer_bg=COLORS["page"],
            surface=COLORS["surface"],
            border=COLORS["border"],
            radius=16,
            padding=(18, 14),
        )
        self.scope_card = scope_card
        scope_card.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        scope_body = scope_card.body
        scope_body.columnconfigure(1, weight=1)
        tk.Label(
            scope_body,
            text="扫描范围",
            font=font(11, "bold"),
            bg=COLORS["surface"],
            fg=COLORS["text"],
        ).grid(row=0, column=0, sticky="w")
        self.scope_summary_var = tk.StringVar(value="尚未添加目录")
        self.scope_summary_label = tk.Label(
            scope_body,
            textvariable=self.scope_summary_var,
            font=font(10),
            bg=COLORS["surface"],
            fg=COLORS["text_secondary"],
            anchor="w",
            justify="left",
            wraplength=470,
        )
        self.scope_summary_label.grid(row=0, column=1, sticky="w", padx=(14, 12))
        scope_actions = tk.Frame(scope_body, bg=COLORS["surface"])
        scope_actions.grid(row=0, column=2, sticky="e")
        self.add_root_button = ttk.Button(
            scope_actions,
            text="添加扫描目录…",
            style="Primary.TButton",
            command=self._choose_root,
        )
        self.add_root_button.grid(row=0, column=0)
        self.manage_roots_button = ttk.Button(
            scope_actions,
            text="管理目录 ▾",
            style="Surface.Ghost.TButton",
            command=self._toggle_roots_panel,
        )
        self.manage_roots_button.grid(row=0, column=1, padx=(6, 0))
        self.manage_roots_button.grid_remove()
        self.scan_button = ttk.Button(
            scope_actions,
            text="开始扫描（只读）",
            style="Primary.TButton",
            command=self.start_scan,
        )
        self.scan_button.grid(row=0, column=2, padx=(8, 0))

        self.roots_panel = tk.Frame(
            scope_body,
            bg=COLORS["surface_alt"],
            highlightthickness=1,
            highlightbackground=COLORS["border_soft"],
        )
        self.roots_panel.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.roots_panel.columnconfigure(0, weight=1)
        roots_list_wrap = tk.Frame(self.roots_panel, bg=COLORS["surface_alt"])
        roots_list_wrap.grid(row=0, column=0, sticky="ew", padx=10, pady=(9, 4))
        roots_list_wrap.columnconfigure(0, weight=1)
        self.roots_listbox = tk.Listbox(
            roots_list_wrap,
            height=2,
            activestyle="none",
            exportselection=False,
            selectmode=tk.EXTENDED,
            relief="flat",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
            bg=COLORS["surface"],
            fg=COLORS["text"],
            selectbackground=COLORS["accent_soft"],
            selectforeground=COLORS["text"],
            font=font(10),
        )
        roots_xscroll = ttk.Scrollbar(
            roots_list_wrap, orient="horizontal", command=self.roots_listbox.xview
        )
        self.roots_listbox.configure(xscrollcommand=roots_xscroll.set)
        self.roots_listbox.grid(row=0, column=0, sticky="ew")
        roots_xscroll.grid(row=1, column=0, sticky="ew")
        self.remove_root_button = ttk.Button(
            self.roots_panel,
            text="移除所选目录",
            style="Surface.Secondary.TButton",
            command=self._remove_selected_root,
        )
        self.remove_root_button.grid(
            row=0, column=1, rowspan=2, padx=(8, 10), pady=(9, 4), sticky="n"
        )
        self.roots_hint_label = tk.Label(
            self.roots_panel,
            text="可添加多个具体文件夹；移除目录会使当前结果失效，需要重新扫描。",
            font=font(9),
            bg=COLORS["surface_alt"],
            fg=COLORS["text_secondary"],
            justify="left",
            anchor="w",
        )
        self.roots_hint_label.grid(row=1, column=0, sticky="w", padx=10, pady=(0, 8))
        self.roots_panel.grid_remove()

        # 3) 候选列表：主表只保留重点，其余信息交给详情面板。
        results_card = RoundedCard(
            outer,
            outer_bg=COLORS["page"],
            surface=COLORS["surface"],
            border=COLORS["border"],
            radius=18,
            padding=(18, 15),
        )
        results_card.grid(row=3, column=0, sticky="nsew", pady=(0, 10))
        results_body = results_card.body
        results_body.columnconfigure(0, weight=1)
        results_body.rowconfigure(2, weight=1)
        toolbar = tk.Frame(results_body, bg=COLORS["surface"])
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.columnconfigure(2, weight=1)
        tk.Label(
            toolbar,
            text="候选备份",
            font=font(12, "bold"),
            bg=COLORS["surface"],
            fg=COLORS["text"],
        ).grid(row=0, column=0, sticky="w")
        self.count_badge = tk.Label(
            toolbar,
            textvariable=self.count_var,
            font=font(9),
            bg=COLORS["accent_soft"],
            fg=COLORS["accent_text"],
            padx=10,
            pady=3,
        )
        self.count_badge.grid(row=0, column=1, sticky="w", padx=(10, 0))
        search_wrap = tk.Frame(toolbar, bg=COLORS["surface"])
        search_wrap.grid(row=0, column=3, sticky="e")
        self.search_wrap = search_wrap
        tk.Label(
            search_wrap,
            text="搜索",
            font=font(9),
            bg=COLORS["surface"],
            fg=COLORS["text_secondary"],
        ).pack(side="left", padx=(0, 6))
        self.filter_entry = ttk.Entry(search_wrap, textvariable=self.filter_var, width=27)
        self.filter_entry.pack(side="left")
        self.clear_filter_button = ttk.Button(
            search_wrap,
            text="×",
            style="Small.Ghost.TButton",
            command=self._clear_search,
        )
        self.clear_filter_button.pack(side="left", padx=(2, 0))
        self.clear_filter_button.pack_forget()
        self.advanced_toggle_var = tk.StringVar(value="筛选与排序 ▾")
        self.advanced_toggle_button = ttk.Button(
            toolbar,
            textvariable=self.advanced_toggle_var,
            style="Surface.Ghost.TButton",
            command=self._toggle_advanced_panel,
        )
        self.advanced_toggle_button.grid(row=0, column=4, sticky="e", padx=(6, 0))

        self.advanced_panel = tk.Frame(
            results_body,
            bg=COLORS["surface_alt"],
            highlightthickness=1,
            highlightbackground=COLORS["border_soft"],
        )
        self.advanced_panel.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        advanced_inner = tk.Frame(self.advanced_panel, bg=COLORS["surface_alt"])
        advanced_inner.pack(fill="x", padx=12, pady=9)
        advanced_label_style = {
            "font": font(9),
            "bg": COLORS["surface_alt"],
            "fg": COLORS["text_secondary"],
        }
        tk.Label(advanced_inner, text="类型", **advanced_label_style).grid(
            row=0, column=0, sticky="w"
        )
        self.kind_combo = ttk.Combobox(
            advanced_inner,
            textvariable=self.kind_var,
            values=[label for _value, label in KIND_FILTER_LABELS.items()],
            state="readonly",
            width=12,
        )
        self.kind_combo.grid(row=0, column=1, sticky="w", padx=(6, 18))
        self.kind_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_view())
        tk.Label(advanced_inner, text="排序", **advanced_label_style).grid(
            row=0, column=2, sticky="w"
        )
        self.sort_combo = ttk.Combobox(
            advanced_inner,
            textvariable=self.sort_var,
            values=[option.label for option in SORT_OPTIONS],
            state="readonly",
            width=20,
        )
        self.sort_combo.grid(row=0, column=3, sticky="w", padx=(6, 18))
        self.sort_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_view())
        advanced_inner.columnconfigure(4, weight=1)
        self.check_visible_button = ttk.Button(
            advanced_inner,
            text="勾选当前筛选结果",
            style="Secondary.TButton",
            command=self._check_visible,
        )
        self.check_visible_button.grid(row=0, column=5, sticky="e", padx=(0, 6))
        self.clear_checks_button = ttk.Button(
            advanced_inner,
            text="清除全部勾选",
            style="Alt.Ghost.TButton",
            command=self._clear_checks,
        )
        self.clear_checks_button.grid(row=0, column=6, sticky="e")
        self.advanced_panel.grid_remove()

        content = tk.Frame(results_body, bg=COLORS["surface"])
        content.grid(row=2, column=0, sticky="nsew", pady=(10, 0))
        content.columnconfigure(0, weight=1)
        content.rowconfigure(0, weight=1)
        tree_wrap = tk.Frame(content, bg=COLORS["surface"])
        tree_wrap.grid(row=0, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)
        columns = (
            "name",
            "modpack",
            "path",
            "kind",
            "reason",
            "size",
            "created",
            "modified",
        )
        self.tree = ttk.Treeview(
            tree_wrap,
            columns=columns,
            displaycolumns=("modpack", "name", "size", "created"),
            show="tree headings",
            selectmode="browse",
            height=9,
        )
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.grid(row=0, column=1, sticky="ns")
        self.tree.column("#0", width=48, minwidth=48, stretch=False, anchor="center")
        self.tree.heading("#0", text="选择")
        self.tree.column("name", width=230, minwidth=150, stretch=True, anchor="w")
        self.tree.heading("name", text="名称")
        self.tree.column("modpack", width=155, minwidth=125, stretch=False, anchor="w")
        self.tree.heading("modpack", text="来源整合包")
        self.tree.column("path", width=275, minwidth=190, stretch=False, anchor="w")
        self.tree.heading("path", text="完整路径")
        self.tree.column("kind", width=125, minwidth=115, stretch=False, anchor="w")
        self.tree.heading("kind", text="候选类型")
        self.tree.column("reason", width=250, minwidth=180, stretch=False, anchor="w")
        self.tree.heading("reason", text="命中依据")
        self.tree.column("size", width=110, minwidth=100, stretch=False, anchor="e")
        self.tree.heading("size", text="大小", command=lambda: self._on_heading("size"))
        self.tree.column("created", width=155, minwidth=145, stretch=False, anchor="center")
        self.tree.heading("created", text="创建时间", command=lambda: self._on_heading("created"))
        self.tree.column("modified", width=145, minwidth=138, stretch=False, anchor="center")
        self.tree.heading("modified", text="修改时间（参考）")
        self.tree.tag_configure("even", background=COLORS["surface"])
        self.tree.tag_configure("odd", background=COLORS["row_alt"])
        self.tree.tag_configure("checked", background=COLORS["row_checked"])
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_tree_space)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_selection_changed)

        # 表格中央的空状态；只有没有可见行时显示。
        self.empty_title_var = tk.StringVar()
        self.empty_detail_var = tk.StringVar()
        self.empty_state_frame = tk.Frame(tree_wrap, bg=COLORS["surface"])
        self.empty_state_title = tk.Label(
            self.empty_state_frame,
            textvariable=self.empty_title_var,
            font=font(12, "bold"),
            bg=COLORS["surface"],
            fg=COLORS["text"],
        )
        self.empty_state_title.pack(pady=(0, 6))
        self.empty_state_detail = tk.Label(
            self.empty_state_frame,
            textvariable=self.empty_detail_var,
            font=font(10),
            bg=COLORS["surface"],
            fg=COLORS["text_secondary"],
            wraplength=470,
            justify="center",
        )
        self.empty_state_detail.pack()
        self.empty_action_button = ttk.Button(
            self.empty_state_frame,
            text="清除筛选",
            style="Secondary.TButton",
            command=self._run_empty_action,
        )
        self._empty_action: Callable[[], None] | None = None

        # 右侧详情：主表的隐藏信息都在这里，一次只看一项。
        self.details_card = RoundedCard(
            content,
            outer_bg=COLORS["surface"],
            surface=COLORS["surface_alt"],
            border=COLORS["border_soft"],
            radius=14,
            padding=(16, 10),
            min_width=306,
        )
        self.details_card.grid(row=0, column=1, sticky="ns", padx=(14, 0))
        details_body = self.details_card.body
        details_body.columnconfigure(0, weight=1)
        details_body.rowconfigure(0, weight=1)
        self.details_canvas = tk.Canvas(
            details_body,
            bg=COLORS["surface_alt"],
            highlightthickness=0,
            bd=0,
            relief="flat",
            takefocus=False,
        )
        self.details_scrollbar = ttk.Scrollbar(
            details_body,
            orient="vertical",
            command=self.details_canvas.yview,
        )
        self.details_canvas.configure(yscrollcommand=self.details_scrollbar.set)
        self.details_canvas.grid(row=0, column=0, sticky="nsew")
        self.details_content = tk.Frame(self.details_canvas, bg=COLORS["surface_alt"])
        self._details_window = self.details_canvas.create_window(
            (0, 0), anchor="nw", window=self.details_content
        )
        self.details_content.bind("<Configure>", self._on_details_content_configure)
        self.details_canvas.bind("<Configure>", self._on_details_canvas_configure)
        self.details_canvas.bind("<MouseWheel>", self._on_details_mousewheel)
        self.details_placeholder = tk.Label(
            self.details_content,
            text="选中一项，查看\n完整路径、命中依据\n和更多时间信息。",
            font=font(10),
            bg=COLORS["surface_alt"],
            fg=COLORS["text_secondary"],
            justify="center",
        )
        self.details_placeholder.grid(row=0, column=0)
        self.detail_fields = tk.Frame(self.details_content, bg=COLORS["surface_alt"])
        self.detail_fields.columnconfigure(0, weight=1)
        self.detail_fields.columnconfigure(1, weight=1)
        self._detail_vars: dict[str, tk.StringVar] = {}

        def detail_var(name: str) -> tk.StringVar:
            value = tk.StringVar()
            self._detail_vars[name] = value
            return value

        def muted_label(text: str, row: int, **kwargs: Any) -> tk.Label:
            widget = tk.Label(
                self.detail_fields,
                text=text,
                font=font(9),
                bg=COLORS["surface_alt"],
                fg=COLORS["text_secondary"],
                anchor="w",
                **kwargs,
            )
            widget.grid(row=row, column=0, columnspan=2, sticky="w")
            return widget

        def top_label(name: str, row: int, *, bold: bool, color: str, size: int = 10) -> tk.Label:
            widget = tk.Label(
                self.detail_fields,
                textvariable=detail_var(name),
                font=font(size, "bold" if bold else "normal"),
                bg=COLORS["surface_alt"],
                fg=color,
                anchor="w",
                justify="left",
                wraplength=260,
            )
            widget.grid(row=row, column=0, columnspan=2, sticky="w")
            return widget

        modpack_header = tk.Frame(self.detail_fields, bg=COLORS["surface_alt"])
        modpack_header.grid(row=0, column=0, columnspan=2, sticky="w")
        tk.Label(
            modpack_header,
            text="来源整合包",
            font=font(9),
            bg=COLORS["surface_alt"],
            fg=COLORS["text_secondary"],
        ).pack(side="left")
        tk.Label(
            modpack_header,
            textvariable=detail_var("modpack"),
            font=font(13, "bold"),
            bg=COLORS["surface_alt"],
            fg=COLORS["accent_text"],
        ).pack(side="left", padx=(8, 0))
        top_label("name", 1, bold=True, color=COLORS["text"], size=11).grid_configure(
            pady=(4, 0)
        )
        path_header = tk.Frame(self.detail_fields, bg=COLORS["surface_alt"])
        path_header.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        path_header.columnconfigure(0, weight=1)
        tk.Label(
            path_header,
            text="完整路径",
            font=font(9),
            bg=COLORS["surface_alt"],
            fg=COLORS["text_secondary"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.copy_path_button = ttk.Button(
            path_header,
            text="复制完整路径",
            style="Alt.Ghost.TButton",
            command=self._copy_inspected_path,
        )
        self.copy_path_button.grid(row=0, column=1, sticky="e")
        top_label("path", 3, bold=False, color=COLORS["text_secondary"], size=9)
        muted_label("命中依据", 4).grid_configure(pady=(6, 1))
        self.reason_value_label = top_label(
            "reason", 5, bold=False, color=COLORS["accent_text"], size=10
        )
        self.reason_value_label.configure(
            bg=COLORS["accent_soft"], padx=8, pady=4, wraplength=242
        )
        detail_var("kind")
        detail_var("size")
        detail_var("created")
        detail_var("modified")
        meta_summary = detail_var("meta_summary")
        meta_grid = tk.Frame(self.detail_fields, bg=COLORS["surface_alt"])
        meta_grid.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        meta_grid.columnconfigure(1, weight=1)
        for offset, (label, variable) in enumerate(
            (
                ("类型与大小", meta_summary),
                ("创建时间", self._detail_vars["created"]),
                ("修改时间（参考）", self._detail_vars["modified"]),
            )
        ):
            tk.Label(
                meta_grid,
                text=label,
                font=font(9),
                bg=COLORS["surface_alt"],
                fg=COLORS["text_secondary"],
                anchor="w",
            ).grid(row=offset, column=0, sticky="w", pady=(1, 0))
            tk.Label(
                meta_grid,
                textvariable=variable,
                font=font(9, "bold" if offset == 0 else "normal"),
                bg=COLORS["surface_alt"],
                fg=COLORS["text"],
                anchor="e",
                justify="right",
            ).grid(row=offset, column=1, sticky="e", pady=(1, 0))
        self.detail_fields.grid(row=0, column=0, sticky="new")
        self._apply_reason_style(False)
        self.detail_fields.grid_remove()
        self._bind_details_mousewheel(self.details_content)

        # 4) 可折叠报告。默认收起，只有问题或操作结果才值得占用高度。
        self.report_card = RoundedCard(
            outer,
            outer_bg=COLORS["page"],
            surface=COLORS["surface"],
            border=COLORS["border"],
            radius=16,
            padding=(18, 12),
        )
        self.report_card.grid(row=4, column=0, sticky="ew", pady=(0, 10))
        self.report_card.body.columnconfigure(0, weight=1)
        report_header = tk.Frame(self.report_card.body, bg=COLORS["surface"])
        report_header.grid(row=0, column=0, sticky="ew")
        report_header.columnconfigure(0, weight=1)
        tk.Label(
            report_header,
            text="报告详情",
            font=font(10, "bold"),
            bg=COLORS["surface"],
            fg=COLORS["text"],
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(
            report_header,
            text="收起",
            style="Small.Ghost.TButton",
            command=lambda: self._set_report_expanded(False),
        ).grid(row=0, column=1, sticky="e")
        report_wrap = tk.Frame(self.report_card.body, bg=COLORS["surface"])
        report_wrap.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        report_wrap.columnconfigure(0, weight=1)
        self.issues_text = tk.Text(
            report_wrap,
            height=4,
            wrap="word",
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            bg=COLORS["surface_alt"],
            fg=COLORS["text"],
            padx=10,
            pady=8,
            font=font(10),
        )
        issues_scroll = ttk.Scrollbar(
            report_wrap, orient="vertical", command=self.issues_text.yview
        )
        self.issues_text.configure(yscrollcommand=issues_scroll.set, state="disabled")
        self.issues_text.grid(row=0, column=0, sticky="ew")
        issues_scroll.grid(row=0, column=1, sticky="ns")
        self.report_card.grid_remove()

        # 5) 底部操作栏：只有满足条件时，移到回收站才成为暖色重点。
        actions_card = RoundedCard(
            outer,
            outer_bg=COLORS["page"],
            surface=COLORS["surface"],
            border=COLORS["border_soft"],
            radius=16,
            padding=(18, 12),
        )
        actions_card.grid(row=5, column=0, sticky="ew", pady=(0, 8))
        actions_body = actions_card.body
        actions_body.columnconfigure(0, weight=1)
        summary_wrap = tk.Frame(actions_body, bg=COLORS["surface"])
        summary_wrap.grid(row=0, column=0, sticky="w")
        self.summary_label = tk.Label(
            summary_wrap,
            textvariable=self.summary_var,
            font=font(11, "bold"),
            bg=COLORS["surface"],
            fg=COLORS["text"],
            anchor="w",
        )
        self.summary_label.grid(row=0, column=0, sticky="w")
        self.selection_note_label = tk.Label(
            summary_wrap,
            text="核对路径与依据后勾选；确认前仍会复核。",
            font=font(9),
            bg=COLORS["surface"],
            fg=COLORS["text_secondary"],
            anchor="w",
        )
        self.selection_note_label.grid(row=1, column=0, sticky="w", pady=(2, 0))
        actions_right = tk.Frame(actions_body, bg=COLORS["surface"])
        actions_right.grid(row=0, column=1, sticky="e")
        self.progress = ttk.Progressbar(
            actions_right,
            mode="indeterminate",
            length=120,
            style="Soft.Horizontal.TProgressbar",
        )
        self.progress.grid(row=0, column=0, padx=(0, 8))
        self.progress.grid_remove()
        self.cancel_button = ttk.Button(
            actions_right,
            text="取消扫描 / 操作",
            style="Surface.Secondary.TButton",
            command=self.cancel_operation,
        )
        self.cancel_button.grid(row=0, column=1, padx=(0, 4))
        self.cancel_button.configure(state="disabled")
        self.cancel_button.grid_remove()
        self.report_toggle_var = tk.StringVar(value=self._report_summary)
        self.report_toggle_button = ttk.Button(
            actions_right,
            textvariable=self.report_toggle_var,
            style="Surface.Ghost.TButton",
            command=self._toggle_report,
        )
        self.report_toggle_button.grid(row=0, column=2, padx=(4, 8))
        self.delete_button = ttk.Button(
            actions_right,
            text="移到回收站…",
            style="Danger.TButton",
            command=self.request_delete,
        )
        self.delete_button.grid(row=0, column=3)

        # 6) 安静的单行页脚：状态消息 + 版本/离线提示。
        footer = tk.Frame(outer, bg=COLORS["page"])
        footer.grid(row=6, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.status_label = tk.Label(
            footer,
            textvariable=self.status_var,
            anchor="w",
            justify="left",
            bg=COLORS["page"],
            fg=COLORS["text_secondary"],
            font=font(9),
            padx=2,
            pady=2,
        )
        self.status_label.grid(row=0, column=0, sticky="w")
        tk.Label(
            footer,
            text=f"v{__version__} · 普通用户权限 · 离线可用",
            font=font(9),
            bg=COLORS["page"],
            fg=COLORS["text_secondary"],
        ).grid(row=0, column=1, sticky="e")
        outer.bind("<Configure>", self._on_outer_configure)

    def _on_outer_configure(self, event: tk.Event) -> None:
        width = max(360, int(event.width) - 48)
        try:
            self.banner_label.configure(wraplength=max(300, width - 44))
            self.status_label.configure(wraplength=max(260, width - 290))
            self.roots_hint_label.configure(wraplength=max(280, width - 200))
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 根目录与规则

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)

    def _is_busy(self) -> bool:
        return self.scan_running or self.delete_running

    def _root_conflict_message(
        self, normalized: str, existing_roots: list[str]
    ) -> str | None:
        normalized_key = os.path.normcase(normalized)
        for existing in existing_roots:
            existing_key = os.path.normcase(existing)
            if normalized_key == existing_key:
                return f"该文件夹已在扫描根目录列表中：{existing}"
            if normalized_key.startswith(existing_key + os.sep):
                return f"该文件夹已包含在扫描根目录 {existing} 内，无需重复添加。"
            if existing_key.startswith(normalized_key + os.sep):
                return (
                    f"现有根目录 {existing} 位于这个文件夹内；"
                    "请先移除现有根目录，再添加更具体的文件夹。"
                )
        return None

    def _load_remembered_roots(self) -> list[str]:
        """启动时恢复上次的根目录；只校验路径，不扫描、不改写状态文件。"""

        if self.state_path is None:
            return []
        try:
            raw_roots = load_scan_roots(self.state_path)
        except StateError as exc:
            self._state_notice = (
                f"读取已记忆的扫描根目录失败，本次从空列表开始：{exc}。"
                "本次添加或移除根目录时会重写该文件。"
            )
            return []
        accepted: list[str] = []
        skipped = 0
        for raw_root in raw_roots:
            try:
                normalized = normalize_scan_root(raw_root)
            except RootRejected:
                skipped += 1
                continue
            if self._root_conflict_message(normalized, accepted) is not None:
                skipped += 1
                continue
            accepted.append(normalized)
        if skipped:
            self._state_notice = (
                f"有 {skipped} 个已记忆的扫描根目录无法恢复（可能已被移动、删除或不再安全），已忽略；"
                "请重新添加具体文件夹。"
            )
        return accepted

    def _remember_roots(self) -> str | None:
        """立即保存根目录列表；失败时返回提示文本，不影响本次会话使用。"""

        if self.state_path is None:
            return None
        try:
            save_scan_roots(self.state_path, self.roots)
        except StateError as exc:
            return str(exc)
        return None

    def _refresh_roots_list(self) -> None:
        self.roots_listbox.delete(0, "end")
        for root in self.roots:
            self.roots_listbox.insert("end", root)
        if not self.roots and self._roots_panel_open:
            self._set_roots_panel_open(False)
        if not self.roots:
            self.scope_summary_var.set("尚未添加目录")
            self.add_root_button.configure(text="添加扫描目录…", style="Primary.TButton")
            self.manage_roots_button.grid_remove()
        else:
            if len(self.roots) == 1:
                summary = f"已记住 1 个目录 · {_compact_path(self.roots[0])}"
            else:
                first_name = os.path.basename(self.roots[0].rstrip("\\/")) or self.roots[0]
                summary = f"已记住 {len(self.roots)} 个目录 · {first_name} 等"
            self.scope_summary_var.set(summary)
            self.add_root_button.configure(text="添加目录…", style="Surface.Secondary.TButton")
            self.manage_roots_button.configure(
                text="管理目录 ▴" if self._roots_panel_open else "管理目录 ▾"
            )
            self.manage_roots_button.grid()
        self._update_controls()

    def _set_roots_panel_open(self, opened: bool) -> None:
        self._roots_panel_open = bool(opened and self.roots)
        if self._roots_panel_open:
            self.roots_panel.grid()
            self.manage_roots_button.configure(text="管理目录 ▴")
        else:
            self.roots_panel.grid_remove()
            self.manage_roots_button.configure(text="管理目录 ▾")
        self.root.update_idletasks()
        self.scope_card.refresh_layout()

    def _toggle_roots_panel(self) -> None:
        if self._is_busy() or not self.roots:
            return
        self._set_roots_panel_open(not self._roots_panel_open)

    def _choose_root(self) -> None:
        if self._is_busy():
            return
        chosen = filedialog.askdirectory(
            parent=self.root,
            title="选择要只读扫描的根目录（请选择具体文件夹）",
            mustexist=True,
        )
        if not chosen:
            return
        accepted, message = self.add_root(chosen)
        if not accepted:
            messagebox.showwarning("无法添加扫描根目录", message, parent=self.root)

    def add_root(self, raw_path: str) -> tuple[bool, str]:
        """添加一个扫描根目录；供文件夹选择器及界面测试使用。"""

        if self._is_busy():
            message = "扫描或回收站操作进行中，暂时不能修改扫描根目录。"
            self._set_status(message)
            return False, message
        try:
            normalized = normalize_scan_root(raw_path)
        except RootRejected as exc:
            message = str(exc)
            self._set_status(f"无法添加扫描根目录：{message}")
            return False, message
        conflict = self._root_conflict_message(normalized, self.roots)
        if conflict is not None:
            self._set_status(conflict)
            return False, conflict
        self.roots.append(normalized)
        self._refresh_roots_list()
        self._invalidate_results()
        self._set_roots_panel_open(False)
        message = f"已添加扫描根目录：{normalized}。请点击“开始扫描（只读）”。"
        persist_error = self._remember_roots()
        if persist_error is not None:
            message += f" 但根目录记忆保存失败：{persist_error}（本次会话仍可使用）。"
        else:
            message += " 根目录已记住，下次打开会自动恢复。"
        self._set_status(message)
        return True, ""

    def _remove_selected_root(self) -> None:
        if self._is_busy():
            return
        indices = list(self.roots_listbox.curselection())
        if not indices:
            self._set_status("请先在扫描根目录列表中选择要移除的文件夹。")
            return
        for index in reversed(indices):
            if 0 <= index < len(self.roots):
                del self.roots[index]
        self._refresh_roots_list()
        self._invalidate_results()
        self._set_roots_panel_open(False)
        message = "已移除所选扫描根目录；之前的结果已清空，请重新扫描。"
        persist_error = self._remember_roots()
        if persist_error is not None:
            message += f" 根目录记忆保存失败：{persist_error}。"
        else:
            message += " 新的根目录列表已记住。"
        self._set_status(message)

    def open_rules_dialog(self) -> None:
        if self._is_busy():
            return
        if self._rules_dialog is not None and self._rules_dialog.winfo_exists():
            self._rules_dialog.lift()
            return
        self._rules_dialog = RuleEditorDialog(self.root, self.rules, self._save_rules_from_dialog)

    def _save_rules_from_dialog(self, new_rules: BackupRules) -> bool:
        if self.config_path is not None:
            try:
                save_rules(self.config_path, new_rules)
            except RuleError as exc:
                messagebox.showerror("无法保存规则", str(exc), parent=self._rules_dialog)
                return False
        self.rules = new_rules
        self._invalidate_results()
        self._set_status(
            "识别规则已保存并应用。请重新扫描；符合规则的结果仍只是候选备份，不代表绝对安全。"
        )
        return True

    def _invalidate_results(self) -> None:
        self.candidates = []
        self.issues = []
        self.last_result = None
        self.last_deletion_result = None
        self._delete_outcomes = []
        self.selection.clear()
        self._visible = []
        self._scanned_so_far = 0
        self._inspected_path = None
        self._refresh_view()
        self._show_issues()
        self._set_report_expanded(False)

    # ------------------------------------------------------------------ 列表刷新与勾选
    def _sort_option(self) -> SortOption:
        return SORT_BY_LABEL.get(self.sort_var.get(), SORT_OPTIONS[0])

    def _refresh_view(self) -> None:
        if not hasattr(self, "tree"):
            return
        option = self._sort_option()
        kind_filter = KIND_FILTER_VALUES_BY_LABEL.get(self.kind_var.get(), "all")
        visible = filter_candidates(self.candidates, self.filter_var.get(), kind_filter)
        visible = sort_candidates(visible, option.key, option.descending)
        self._visible = visible
        self._visible_by_iid = {}
        try:
            self.tree.delete(*self.tree.get_children())
        except tk.TclError:
            return
        for index, item in enumerate(visible):
            iid = f"row-{index}"
            checked = self.selection.is_checked(item.path)
            row_tag = "checked" if checked else ("odd" if index % 2 else "even")
            self.tree.insert(
                "",
                "end",
                iid=iid,
                text=CHECKED_GLYPH if checked else UNCHECKED_GLYPH,
                values=(
                    item.name,
                    format_modpack(item.modpack),
                    item.path,
                    item.kind.label,
                    item.matched_rule,
                    format_candidate_size(item),
                    format_local_time(item.created_at),
                    format_local_time(item.modified_at),
                ),
                tags=(row_tag,),
            )
            self._visible_by_iid[iid] = item.path
        self._update_headings(option)
        self.count_var.set(f"当前显示 {len(visible)} / 共 {len(self.candidates)} 项")
        self.summary_var.set(format_selection_summary(self.selection.selected(self.candidates)))
        if self.candidates:
            self.count_badge.grid()
            self.search_wrap.grid()
            self.advanced_toggle_button.grid()
            self.details_card.grid()
        else:
            self.count_badge.grid_remove()
            self.search_wrap.grid_remove()
            self.advanced_toggle_button.grid_remove()
            self.details_card.grid_remove()
        if self.filter_var.get():
            if not self.clear_filter_button.winfo_manager():
                self.clear_filter_button.pack(side="left", padx=(2, 0))
        else:
            self.clear_filter_button.pack_forget()
        inspected = next(
            (item for item in visible if item.path == self._inspected_path), None
        )
        if inspected is not None:
            inspected_iid = next(
                iid for iid, path in self._visible_by_iid.items() if path == inspected.path
            )
            if self.tree.selection() != (inspected_iid,):
                self.tree.selection_set(inspected_iid)
            self._show_candidate_details(inspected)
        else:
            self._show_empty_details()
        self._update_controls()
        self._update_advanced_toggle()
        self._refresh_empty_state()

    def _update_headings(self, option: SortOption) -> None:
        self.tree.heading("created", text="创建时间" + (" ↓" if option.key == "created" and option.descending else " ↑" if option.key == "created" else ""))
        self.tree.heading("size", text="大小" + (" ↓" if option.key == "size" and option.descending else " ↑" if option.key == "size" else ""))

    def _on_filter_changed(self, *_args: Any) -> None:
        if hasattr(self, "tree"):
            self._refresh_view()

    def _apply_reason_style(self, active: bool) -> None:
        if active:
            self.reason_value_label.configure(
                bg=COLORS["accent_soft"], fg=COLORS["accent_text"]
            )
        else:
            self.reason_value_label.configure(
                bg=COLORS["surface_alt"], fg=COLORS["text_secondary"]
            )

    def _bind_details_mousewheel(self, widget: tk.Misc) -> None:
        widget.bind("<MouseWheel>", self._on_details_mousewheel)
        for child in widget.winfo_children():
            self._bind_details_mousewheel(child)

    def _on_details_mousewheel(self, event: tk.Event) -> str:
        if self.details_content.winfo_reqheight() > self.details_canvas.winfo_height():
            steps = -1 if getattr(event, "delta", 0) > 0 else 1
            self.details_canvas.yview_scroll(steps * 3, "units")
        return "break"

    def _on_details_content_configure(self, _event: tk.Event | None = None) -> None:
        self._update_details_scroll()

    def _on_details_canvas_configure(self, event: tk.Event) -> None:
        self.details_canvas.itemconfigure(self._details_window, width=max(1, event.width))
        self._update_details_scroll()

    def _update_details_scroll(self) -> None:
        if not hasattr(self, "details_canvas"):
            return
        width = max(1, self.details_canvas.winfo_width())
        height = self.details_content.winfo_reqheight()
        self.details_canvas.configure(scrollregion=(0, 0, width, height))
        if height > self.details_canvas.winfo_height() + 1:
            if not self.details_scrollbar.winfo_manager():
                self.details_scrollbar.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        else:
            self.details_scrollbar.grid_remove()
            self.details_canvas.yview_moveto(0)

    def _show_empty_details(self) -> None:
        self._inspected_path = None
        self._last_inspected = None
        for variable in self._detail_vars.values():
            variable.set("")
        self._apply_reason_style(False)
        self.detail_fields.grid_remove()
        self.details_placeholder.grid()
        self.details_canvas.yview_moveto(0)

    def _show_candidate_details(self, item: BackupCandidate) -> None:
        self._inspected_path = item.path
        self._last_inspected = item
        self._detail_vars["modpack"].set(format_modpack(item.modpack))
        self._detail_vars["name"].set(item.name)
        self._detail_vars["path"].set(item.path)
        self._detail_vars["reason"].set(item.matched_rule)
        self._detail_vars["kind"].set(item.kind.label)
        self._detail_vars["size"].set(format_candidate_size(item))
        self._detail_vars["meta_summary"].set(
            f"{item.kind.label} · {format_candidate_size(item)}"
        )
        self._detail_vars["created"].set(format_local_time(item.created_at))
        self._detail_vars["modified"].set(format_local_time(item.modified_at))
        self.details_placeholder.grid_remove()
        self.detail_fields.grid()
        self._apply_reason_style(True)
        self.details_canvas.yview_moveto(0)

    def _on_tree_selection_changed(self, _event: tk.Event | None = None) -> None:
        if not hasattr(self, "tree"):
            return
        selection = self.tree.selection()
        if not selection:
            self._show_empty_details()
            self._update_controls()
            return
        path = self._visible_by_iid.get(selection[0])
        item = next((candidate for candidate in self._visible if candidate.path == path), None)
        if item is None:
            self._show_empty_details()
        else:
            self._show_candidate_details(item)
        self._update_controls()

    def _copy_inspected_path(self) -> None:
        if self._inspected_path is None:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._inspected_path)
            self.root.update_idletasks()
        except tk.TclError:
            self._set_status("无法访问剪贴板，未复制路径。")
            return
        self._set_status("已复制完整路径到剪贴板。")

    def _clear_search(self) -> None:
        self.filter_var.set("")
        self.filter_entry.focus_set()

    def _clear_filters(self) -> None:
        self.kind_var.set(KIND_FILTER_LABELS["all"])
        self.filter_var.set("")

    def _run_empty_action(self) -> None:
        if self._empty_action is not None:
            self._empty_action()

    def _refresh_empty_state(self) -> None:
        if not hasattr(self, "empty_state_frame"):
            return
        self._empty_action = None
        if self._visible:
            self.empty_action_button.pack_forget()
            self.empty_state_frame.place_forget()
            return
        kind_filter = KIND_FILTER_VALUES_BY_LABEL.get(self.kind_var.get(), "all")
        has_text_filter = bool(self.filter_var.get().strip())
        has_kind_filter = kind_filter != "all"
        if self.scan_running:
            title = "正在只读扫描…"
            detail = (
                f"已检查 {self._scanned_so_far} 个路径，找到的候选会陆续显示在这里。\n"
                "扫描只读，不会改动任何备份。"
            )
        elif self.delete_running:
            title = "正在处理已勾选的备份…"
            detail = "当前项完成后，其余项目才会开始处理。"
        elif self.last_result is not None:
            if self.last_result.cancelled:
                title = "扫描已取消，结果不完整"
                detail = (
                    "取消前找到的候选仍列在上方（如果有）。"
                    "结果不完整，不能据此执行移动；请重新完整扫描。"
                )
            elif not self.last_result.completed:
                title = "扫描未完成"
                detail = "请查看下方报告中的原因；未完整扫描前不会允许移到回收站。"
            elif self.candidates and (has_text_filter or has_kind_filter):
                title = "没有符合当前条件的候选"
                detail = "可以清除搜索或关闭类型筛选。已勾选但被隐藏的项目仍会保留。"
                self._empty_action = self._clear_filters
            elif not self.candidates:
                title = "没有找到候选备份"
                detail = (
                    "模组包、资源包和普通压缩包默认不会列为候选。\n"
                    "可以检查扫描范围或识别规则后重新扫描。"
                )
            else:
                self.empty_state_frame.place_forget()
                return
        elif not self.roots:
            title = "从添加扫描目录开始"
            detail = (
                "选择 .minecraft 或具体备份目录。\n"
                "程序只读取你明确添加的目录，不会自动扫描任何磁盘。"
            )
        else:
            title = "扫描范围已准备好"
            detail = (
                "点击上方「开始扫描（只读）」，找到的候选会显示在这里。\n"
                "扫描只会读取文件，不会移动或删除任何内容。"
            )
        self.empty_title_var.set(title)
        self.empty_detail_var.set(detail)
        if self._empty_action is None:
            self.empty_action_button.pack_forget()
        else:
            self.empty_action_button.configure(text="清除筛选")
            if not self.empty_action_button.winfo_manager():
                self.empty_action_button.pack(pady=(12, 0))
        self.empty_state_frame.place(relx=0.5, rely=0.48, anchor="center")
        self.empty_state_frame.lift()

    def _update_advanced_toggle(self) -> None:
        kind_filter = KIND_FILTER_VALUES_BY_LABEL.get(self.kind_var.get(), "all")
        suffix = " · 已启用" if kind_filter != "all" else ""
        arrow = "▴" if self._advanced_panel_open else "▾"
        self.advanced_toggle_var.set(f"筛选与排序{suffix} {arrow}")

    def _set_advanced_panel_open(self, opened: bool) -> None:
        self._advanced_panel_open = opened
        if opened:
            self.advanced_panel.grid()
        else:
            self.advanced_panel.grid_remove()
        self._update_advanced_toggle()

    def _toggle_advanced_panel(self) -> None:
        self._set_advanced_panel_open(not self._advanced_panel_open)

    def _on_heading(self, column: str) -> None:
        current = self._sort_option()
        if column == "created":
            if current.key == "created":
                label = next(
                    option.label
                    for option in SORT_OPTIONS
                    if option.key == "created" and option.descending is not current.descending
                )
            else:
                label = next(
                    option.label
                    for option in SORT_OPTIONS
                    if option.key == "created" and option.descending
                )
        elif column == "size":
            if current.key == "size":
                label = next(
                    option.label
                    for option in SORT_OPTIONS
                    if option.key == "size" and option.descending is not current.descending
                )
            else:
                label = next(
                    option.label
                    for option in SORT_OPTIONS
                    if option.key == "size" and option.descending
                )
        else:
            return
        self.sort_var.set(label)
        self._refresh_view()

    def _on_tree_click(self, event: tk.Event) -> str | None:
        region = self.tree.identify_region(event.x, event.y)
        if region not in {"tree", "cell"}:
            return None
        if self.tree.identify_column(event.x) != "#0":
            return None
        iid = self.tree.identify_row(event.y)
        if not iid:
            return None
        self._toggle_iid(iid)
        return "break"

    def _on_tree_double_click(self, event: tk.Event) -> str | None:
        if self.tree.identify_column(event.x) == "#0":
            return "break"
        return None

    def _on_tree_space(self, _event: tk.Event | None = None) -> str:
        if self._is_busy():
            return "break"
        iid = self.tree.focus()
        if not iid:
            selected = self.tree.selection()
            iid = selected[0] if selected else ""
        if iid:
            self._toggle_iid(iid)
        return "break"

    def _toggle_iid(self, iid: str) -> None:
        if self._is_busy():
            return
        path = self._visible_by_iid.get(iid)
        if path is None:
            return
        checked = self.selection.toggle(path)
        row_index = int(iid.rsplit("-", 1)[-1])
        row_tag = "checked" if checked else ("odd" if row_index % 2 else "even")
        self.tree.item(
            iid,
            text=CHECKED_GLYPH if checked else UNCHECKED_GLYPH,
            tags=(row_tag,),
        )
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.tree.focus_set()
        self.summary_var.set(format_selection_summary(self.selection.selected(self.candidates)))
        item = next((candidate for candidate in self._visible if candidate.path == path), None)
        if item is not None:
            self._show_candidate_details(item)
        self._update_controls()

    def toggle_checked_path(self, path: str) -> None:
        """测试与辅助方法：按当前可见行切换勾选。"""

        for iid, visible_path in self._visible_by_iid.items():
            if visible_path == path:
                self._toggle_iid(iid)
                return

    def _check_visible(self) -> None:
        if self._is_busy():
            return
        self.selection.check_paths(item.path for item in self._visible)
        self._refresh_view()

    def _clear_checks(self) -> None:
        if self._is_busy():
            return
        self.selection.clear()
        self._refresh_view()

    def _update_controls(self) -> None:
        scanning = self.scan_running
        deleting = self.delete_running
        busy = scanning or deleting
        self.scan_button.configure(state="disabled" if busy or not self.roots else "normal")
        self.cancel_button.configure(
            state=(
                "normal"
                if (scanning and not self.scan_cancel_requested)
                or (deleting and not self.delete_cancel_requested)
                else "disabled"
            )
        )
        if busy:
            if not self.progress.winfo_manager():
                self.progress.grid()
            if not self.cancel_button.winfo_manager():
                self.cancel_button.grid()
        else:
            self.progress.grid_remove()
            self.cancel_button.grid_remove()
        for widget in (self.add_root_button, self.remove_root_button, self.rules_button):
            widget.state(["disabled"] if busy else ["!disabled"])
        self.manage_roots_button.state(
            ["disabled"] if busy or not self.roots else ["!disabled"]
        )
        if busy or not self.roots:
            self.remove_root_button.state(["disabled"])
        can_delete = (
            not busy
            and self.last_result is not None
            and self.last_result.usable_for_deletion
            and len(self.selection) > 0
        )
        self.delete_button.configure(state="normal" if can_delete else "disabled")
        can_check = bool(self._visible) and not busy
        has_checked = len(self.selection) > 0
        self.check_visible_button.state(["!disabled"] if can_check else ["disabled"])
        self.clear_checks_button.state(["!disabled"] if has_checked and not busy else ["disabled"])
        self.filter_entry.configure(state="disabled" if deleting else "normal")
        self.kind_combo.configure(state="disabled" if deleting else "readonly")
        self.sort_combo.configure(state="disabled" if deleting else "readonly")
        self.advanced_toggle_button.state(["disabled"] if deleting else ["!disabled"])
        selected_count = len(self.selection)
        self.summary_label.configure(
            fg=COLORS["accent_text"] if selected_count else COLORS["text"]
        )
        if selected_count and can_delete:
            self.selection_note_label.configure(
                text="已勾选但尚未移动；点击“移到回收站…”后还会再次确认和复核。"
            )
        else:
            self.selection_note_label.configure(
                text="核对路径与依据后勾选；确认前仍会复核。"
            )
        self.copy_path_button.configure(
            state="normal" if self._inspected_path is not None and not busy else "disabled"
        )

    def _show_issues(self) -> None:
        if not hasattr(self, "issues_text"):
            return
        lines: list[str] = []
        if self.issues:
            for issue in self.issues:
                label = ISSUE_LABELS.get(issue.code, issue.code)
                lines.append(f"[{label}] {issue.path}\n    {issue.detail}")
        if self.last_deletion_result is not None:
            if lines:
                lines.append("")
            lines.append("最近一次移到回收站的结果：")
            for outcome in self.last_deletion_result.outcomes:
                lines.append(f"[{outcome.status.label}] {outcome.candidate.path}")
                lines.append(f"    {outcome.detail}")
        if lines:
            content = "\n".join(lines)
        elif self.last_result is not None:
            content = "本次扫描没有报告访问问题。请仍自行核对候选备份，程序不会判断其内容是否重要。"
        else:
            content = "尚未扫描。"
        self.issues_text.configure(state="normal")
        self.issues_text.delete("1.0", "end")
        self.issues_text.insert("1.0", content)
        self.issues_text.configure(state="disabled")
        if self.issues or self.last_deletion_result is not None:
            parts: list[str] = []
            if self.issues:
                parts.append(f"{len(self.issues)} 个访问问题")
            if self.last_deletion_result is not None:
                parts.append("最新操作结果")
            self._report_summary = "报告 · " + " / ".join(parts)
        elif self.last_result is not None:
            self._report_summary = "报告 · 未见访问问题"
        else:
            self._report_summary = "报告 · 暂无记录"
        self._update_report_toggle()

    def _update_report_toggle(self) -> None:
        if not hasattr(self, "report_toggle_var"):
            return
        arrow = "▴" if self._report_expanded else "▾"
        self.report_toggle_var.set(f"{self._report_summary} {arrow}")

    def _set_report_expanded(self, expanded: bool) -> None:
        self._report_expanded = bool(expanded)
        if self._report_expanded:
            self.report_card.grid()
        else:
            self.report_card.grid_remove()
        self._update_report_toggle()

    def _toggle_report(self) -> None:
        self._set_report_expanded(not self._report_expanded)

    # ------------------------------------------------------------------ 后台扫描
    def start_scan(self) -> None:
        if self._is_busy():
            return
        if not self.roots:
            self._set_status(
                "请先点击“添加文件夹…”，明确选择要扫描的具体根目录；程序不会自动扫描任何磁盘。"
            )
            return
        self._scan_token += 1
        token = self._scan_token
        cancel_event = threading.Event()
        self._scan_cancel_event = cancel_event
        self.scan_running = True
        self.scan_cancel_requested = False
        self._scanned_so_far = 0
        self.candidates = []
        self.issues = []
        self.last_result = None
        self.last_deletion_result = None
        self._delete_outcomes = []
        self.selection.clear()
        self._visible = []
        self._inspected_path = None
        self._refresh_view()
        self._show_issues()
        self._set_report_expanded(False)
        self.progress.configure(mode="indeterminate", maximum=100, value=0)
        self.progress.start(12)
        self.status_var.set("正在只读扫描… 已检查 0 个路径。不会跟随链接；可随时点击“取消扫描”。")
        self._update_controls()
        roots_tuple = tuple(self.roots)
        rules = self.rules
        thread = threading.Thread(
            target=self._scan_worker,
            args=(token, roots_tuple, rules, cancel_event),
            name=f"mc-backup-scan-{token}",
            daemon=True,
        )
        thread.start()

    def _scan_worker(
        self,
        token: int,
        roots: tuple[str, ...],
        rules: BackupRules,
        cancel_event: threading.Event,
    ) -> None:
        try:
            scanner = self.scanner_factory(rules)
            result = scanner.scan(
                roots,
                cancel_event,
                on_candidate=lambda item: self._queue.put(("scan_candidate", token, item)),
                on_issue=lambda issue: self._queue.put(("scan_issue", token, issue)),
                on_progress=lambda count: self._queue.put(("scan_progress", token, count)),
            )
            self._queue.put(("scan_done", token, result))
        except Exception as exc:  # 后台异常必须转为可见报告，而不是悄悄退出线程。
            self._queue.put(("scan_error", token, f"{type(exc).__name__}: {exc}"))

    def cancel_scan(self) -> None:
        if not self.scan_running or self._scan_cancel_event is None:
            return
        self.scan_cancel_requested = True
        self._scan_cancel_event.set()
        self._set_status("正在取消扫描，等待当前读取操作返回；取消前已找到的项会作为不完整结果保留。")
        self._update_controls()

    # ------------------------------------------------------------------ 回收站操作
    def cancel_operation(self) -> None:
        if self.scan_running:
            self.cancel_scan()
        elif self.delete_running:
            self.cancel_delete()

    def cancel_delete(self) -> None:
        if not self.delete_running or self._delete_cancel_event is None or self.delete_cancel_requested:
            return
        self.delete_cancel_requested = True
        self._delete_cancel_event.set()
        self._set_status(
            "正在取消回收站操作：当前正在移动的一项会由 Windows 完成；"
            "尚未开始的项不会处理，完成后显示详细结果。"
        )
        self._update_controls()

    def request_delete(self) -> None:
        """由“移到回收站…”触发：先复核白名单，再显示逐项确认窗口。"""

        if self._is_busy():
            return
        try:
            selected_paths = [item.path for item in self.selection.selected(self.candidates)]
            plan = build_delete_plan(self.last_result, selected_paths)
        except DeleteRejected as exc:
            self._set_status(f"无法移到回收站：{exc}")
            messagebox.showwarning("无法移到回收站", str(exc), parent=self.root)
            return
        if self._delete_dialog is not None and self._delete_dialog.winfo_exists():
            self._delete_dialog.lift()
            return
        self._delete_plan = plan
        self._delete_dialog = DeleteConfirmationDialog(
            self.root, plan, self._on_delete_confirmed
        )

    def _on_delete_confirmed(self, plan: DeletePlan) -> bool:
        if self._is_busy():
            self._set_status("另一项操作仍在进行，未开始回收站移动。")
            return False
        if self.last_result is None or not self.last_result.usable_for_deletion:
            self._set_status("当前扫描结果已失效或未完成，请重新扫描后再选择。")
            return False
        current_paths = [item.path for item in self.selection.selected(self.candidates)]
        if current_paths != [item.path for item in plan.candidates]:
            self._set_status("勾选内容已变化，请关闭确认窗口后重新核对已勾选项。")
            return False
        self._delete_dialog = None
        self._delete_plan = plan
        self._delete_token += 1
        token = self._delete_token
        cancel_event = threading.Event()
        self._delete_cancel_event = cancel_event
        self.delete_running = True
        self.delete_cancel_requested = False
        self._delete_outcomes = []
        self.last_deletion_result = None
        try:
            self.progress.stop()
        except tk.TclError:
            pass
        self.progress.configure(mode="determinate", maximum=max(1, plan.count), value=0)
        self._set_status(
            f"正在逐项复核并移到 Windows 回收站… 0/{plan.count} 项已处理。"
            "不会立即释放磁盘空间；可点击取消，当前正在移动的一项会完成后停止。"
        )
        self._show_issues()
        self._update_controls()
        thread = threading.Thread(
            target=self._delete_worker,
            args=(token, plan, cancel_event),
            name=f"mc-backup-recycle-{token}",
            daemon=True,
        )
        thread.start()
        return True

    def _delete_worker(
        self, token: int, plan: DeletePlan, cancel_event: threading.Event
    ) -> None:
        try:
            backend = self.recycle_backend_factory()
            result = move_to_recycle_bin(
                plan,
                cancel_event=cancel_event,
                backend=backend,
                on_outcome=lambda outcome: self._queue.put(
                    ("delete_outcome", token, outcome)
                ),
            )
            self._queue.put(("delete_done", token, result))
        except Exception as exc:
            self._queue.put(("delete_error", token, f"{type(exc).__name__}: {exc}"))

    def _end_delete_ui(self) -> None:
        self.delete_running = False
        self.delete_cancel_requested = False
        self._delete_cancel_event = None
        try:
            self.progress.stop()
        except tk.TclError:
            pass

    def _apply_deletion_result(self, result: DeletionResult) -> None:
        """只把后端确认成功的项从当前扫描结果与勾选中移除。"""

        self.last_deletion_result = result
        moved_paths = {
            outcome.candidate.path
            for outcome in result.outcomes
            if outcome.status is OutcomeStatus.MOVED
        }
        for path in moved_paths:
            self.selection.set(path, False)
        remaining = [item for item in self.candidates if item.path not in moved_paths]
        old_result = self.last_result
        if old_result is not None:
            self.last_result = ScanResult(
                roots=old_result.roots,
                candidates=remaining,
                issues=old_result.issues,
                cancelled=old_result.cancelled,
                scanned_entries=old_result.scanned_entries,
                completed=old_result.completed,
            )
        self.candidates = remaining
        self._refresh_view()
        self._show_issues()

    def _finish_delete(self, result: DeletionResult) -> None:
        self._end_delete_ui()
        self._apply_deletion_result(result)
        self._set_report_expanded(True)
        moved = result.moved_count
        failed = result.failed_count
        not_attempted = result.not_attempted_count
        if result.cancelled:
            self._set_status(
                f"操作已取消：已将 {moved} 项移到 Windows 回收站，{failed} 项失败，"
                f"{not_attempted} 项未处理。失败和未处理项仍在列表中；不会立即释放磁盘空间。"
            )
        elif failed:
            self._set_status(
                f"移到回收站完成：成功 {moved} 项，失败 {failed} 项。"
                "失败项仍在列表中，请查看下方报告；不会立即释放磁盘空间。"
            )
        else:
            self._set_status(
                f"已将 {moved} 项候选备份移到 Windows 回收站。它们没有立即释放磁盘空间；"
                "确认无需还原后，你可以在资源管理器中自行清空回收站。"
            )
        self._update_controls()

    def _fail_delete(self, message: str) -> None:
        was_cancelled = self.delete_cancel_requested
        self._end_delete_ui()
        plan = self._delete_plan
        observed = {outcome.candidate.path for outcome in self._delete_outcomes}
        outcomes = list(self._delete_outcomes)
        if plan is not None:
            for candidate in plan.candidates:
                if candidate.path not in observed:
                    outcomes.append(
                        DeletionOutcome(
                            candidate,
                            OutcomeStatus.FAILED,
                            f"操作异常终止，无法确认此项是否移动：{message}。请同时检查原路径和回收站。",
                        )
                    )
        self._apply_deletion_result(
            DeletionResult(outcomes=outcomes, cancelled=was_cancelled)
        )
        self._set_report_expanded(True)
        self._set_status(
            f"回收站操作出现错误：{message}。请查看下方报告并人工核对；"
            "未确认成功的项仍保留在列表中。"
        )
        self._update_controls()

    def _poll_queue(self) -> None:
        if self._closing:
            return
        candidates_changed = False
        issues_changed = False
        deletion_report_changed = False
        try:
            while True:
                message = self._queue.get_nowait()
                kind, token, *payload = message
                if kind.startswith("scan_") and token != self._scan_token:
                    continue
                if kind.startswith("delete_") and token != self._delete_token:
                    continue
                if kind == "scan_candidate":
                    if self.scan_running:
                        self.candidates.append(payload[0])
                        candidates_changed = True
                elif kind == "scan_issue":
                    if self.scan_running:
                        self.issues.append(payload[0])
                        issues_changed = True
                elif kind == "scan_progress":
                    if self.scan_running:
                        self._scanned_so_far = int(payload[0])
                elif kind == "scan_done":
                    if self.scan_running:
                        self._finish_scan(payload[0])
                        candidates_changed = False
                        issues_changed = False
                elif kind == "scan_error":
                    if self.scan_running:
                        self._fail_scan(str(payload[0]))
                        candidates_changed = False
                        issues_changed = False
                elif kind == "delete_outcome":
                    if self.delete_running:
                        outcome: DeletionOutcome = payload[0]
                        self._delete_outcomes.append(outcome)
                        deletion_report_changed = True
                        completed = sum(
                            1
                            for item in self._delete_outcomes
                            if item.status
                            in {OutcomeStatus.MOVED, OutcomeStatus.FAILED}
                        )
                        if self._delete_plan is not None:
                            self.progress.configure(value=completed)
                elif kind == "delete_done":
                    if self.delete_running:
                        self._finish_delete(payload[0])
                        candidates_changed = False
                        issues_changed = False
                        deletion_report_changed = False
                elif kind == "delete_error":
                    if self.delete_running:
                        self._fail_delete(str(payload[0]))
                        candidates_changed = False
                        issues_changed = False
                        deletion_report_changed = False
        except queue.Empty:
            pass
        if candidates_changed:
            self._refresh_view()
        if issues_changed:
            self._show_issues()
        if deletion_report_changed:
            self._show_issues()
        if self.scan_running and not self.scan_cancel_requested:
            self._set_status(
                f"正在只读扫描… 已检查 {self._scanned_so_far} 个路径，"
                f"暂发现 {len(self.candidates)} 项候选备份。扫描只读，可随时取消。"
            )
        elif self.delete_running and not self.delete_cancel_requested and self._delete_plan is not None:
            completed = sum(
                1
                for item in self._delete_outcomes
                if item.status in {OutcomeStatus.MOVED, OutcomeStatus.FAILED}
            )
            self._set_status(
                f"正在复核并移到 Windows 回收站… {completed}/{self._delete_plan.count} 项已处理。"
                "不会立即释放磁盘空间；可点击取消，当前正在移动的一项会完成后停止。"
            )
        if self.scan_running:
            self._refresh_empty_state()
        if not self._closing:
            self._poll_after_id = self.root.after(POLL_INTERVAL_MS, self._poll_queue)

    def _end_scan_ui(self) -> None:
        self.scan_running = False
        self.scan_cancel_requested = False
        self._scan_cancel_event = None
        try:
            self.progress.stop()
        except tk.TclError:
            pass

    def _finish_scan(self, result: ScanResult) -> None:
        self._end_scan_ui()
        self.candidates = list(result.candidates)
        self.issues = list(result.issues)
        self.last_result = result
        self._scanned_so_far = result.scanned_entries
        self.selection.clear()
        self._refresh_view()
        self._show_issues()
        if result.issues:
            self._set_report_expanded(True)
        count = len(self.candidates)
        issue_count = len(self.issues)
        if result.cancelled:
            suffix = f"，访问问题 {issue_count} 项" if issue_count else ""
            self._set_status(
                f"扫描已取消：以下是取消前找到的 {count} 项候选备份（结果不完整{suffix}）。"
                "不代表完整清单，请重新完整扫描后再作决定。"
            )
        elif issue_count:
            self._set_status(
                f"扫描完成：找到 {count} 项候选备份；访问问题 {issue_count} 项，已报告并继续。"
                "候选不代表可安全删除，请自行核对。"
            )
        else:
            self._set_status(
                f"扫描完成：找到 {count} 项候选备份。候选不代表可安全删除，请自行核对后再勾选。"
            )
        self._update_controls()

    def _fail_scan(self, message: str) -> None:
        self._end_scan_ui()
        issue = ScanIssue(path="", code="scan_error", detail=message)
        self.issues.append(issue)
        self.last_result = ScanResult(
            roots=tuple(self.roots),
            candidates=list(self.candidates),
            issues=list(self.issues),
            completed=False,
        )
        self._show_issues()
        self._set_report_expanded(True)
        self._refresh_view()
        self._set_status(
            f"扫描失败：{message}。已保留失败前找到的 {len(self.candidates)} 项候选；这些结果不完整。"
        )

    # ------------------------------------------------------------------ 退出
    def _on_close(self) -> None:
        if self.delete_running:
            self.cancel_delete()
            return
        if self._delete_dialog is not None:
            try:
                if self._delete_dialog.winfo_exists():
                    self._delete_dialog._cancel()
            except tk.TclError:
                pass
        self._closing = True
        if self._scan_cancel_event is not None:
            self._scan_cancel_event.set()
        if self._poll_after_id is not None:
            try:
                self.root.after_cancel(self._poll_after_id)
            except tk.TclError:
                pass
        self.root.destroy()


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def _resource_path(*parts: str) -> Path:
    """源码运行时从项目根读取；PyInstaller 单文件运行时从解包目录读取。"""

    bundle_root = getattr(sys, "_MEIPASS", None)
    base = Path(bundle_root) if bundle_root else Path(__file__).resolve().parent.parent
    return base.joinpath(*parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mc-backup-cleaner",
        description="MC 备份清理器：只读发现候选备份，由用户确认后移至 Windows 回收站。",
    )
    parser.add_argument("--version", action="version", version=f"MC 备份清理器 {__version__}")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="规则文件路径（默认：%%APPDATA%%\\MCBackupCleaner\\settings.json；仅保存规则，不保存扫描根目录）",
    )
    args = parser.parse_args(argv)
    config_path = args.config if args.config is not None else default_config_path()
    startup_notice: str | None = None
    try:
        rules = load_rules(config_path)
    except RuleError as exc:
        rules = BackupRules()
        startup_notice = str(exc)
    _enable_dpi_awareness()
    root = tk.Tk()
    BackupCleanerApp(
        root,
        rules=rules,
        config_path=config_path,
        startup_notice=startup_notice,
    )
    root.mainloop()
    return 0
