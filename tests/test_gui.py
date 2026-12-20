from __future__ import annotations

import os
import threading
import time
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mc_backup_cleaner.app import BackupCleanerApp
from mc_backup_cleaner.deletion import OutcomeStatus
from mc_backup_cleaner.models import ScanResult
from mc_backup_cleaner.recycle_bin import RecycleError
from mc_backup_cleaner.rules import BackupRules, load_rules
from mc_backup_cleaner.scanner import BackupScanner
from mc_backup_cleaner.state import load_scan_roots, save_scan_roots
from mc_backup_cleaner.ui_theme import COLORS
from mc_backup_cleaner.view import (
    DEFAULT_SORT_LABEL,
    format_size,
    sort_candidates,
)

from tests.support import (
    FailingFakeBackend,
    FakeRecycleBackend,
    cleanup_test_dir,
    make_test_dir,
)


class BlockingScanner:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.cancelled = threading.Event()
        self.worker_thread_id: int | None = None

    def scan(self, roots, cancel_event, **callbacks):
        self.worker_thread_id = threading.get_ident()
        self.started.set()
        while not self.release.wait(0.01):
            if cancel_event is not None and cancel_event.is_set():
                self.cancelled.set()
                return ScanResult(roots=tuple(roots), cancelled=True)
        return ScanResult(roots=tuple(roots))


class BlockingDeleteBackend:
    """第一项开始时阻塞；放行后只把假项移到测试目录里的假回收站。"""

    def __init__(self, trash_dir: Path) -> None:
        self.trash_dir = trash_dir
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        self.started = threading.Event()
        self.allow = threading.Event()
        self.calls: list[str] = []

    def move_to_recycle(self, path: str) -> str:
        self.calls.append(path)
        self.started.set()
        if not self.allow.wait(6.0):
            raise RecycleError("测试未及时放行")
        target = self.trash_dir / f"fake-{len(self.calls):03d}-{Path(path).name}"
        os.replace(path, target)
        return str(target)


class DesktopAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = make_test_dir("gui-")
        self.addCleanup(cleanup_test_dir, self.workdir)
        self.root = tk.Tk()
        self.root.withdraw()
        self.config_path = self.workdir / "settings" / "rules.json"
        self.app = BackupCleanerApp(self.root, config_path=self.config_path)
        self.addCleanup(self._close_app)
        self.root.update()

    def _close_app(self) -> None:
        try:
            if self.root.winfo_exists():
                self.app._on_close()
        except tk.TclError:
            pass

    def pump_until(self, predicate, timeout: float = 6.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                return
            time.sleep(0.008)
        self.fail("等待界面状态超时")

    def _pump_root_until(self, root: tk.Tk, predicate, timeout: float = 6.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            root.update()
            if predicate():
                return
            time.sleep(0.008)
        self.fail("等待新窗口界面状态超时")

    def _spawn_app(self, **kwargs) -> tuple[tk.Tk, BackupCleanerApp]:
        root = tk.Tk()
        root.withdraw()
        app = BackupCleanerApp(root, config_path=self.config_path, **kwargs)

        def close() -> None:
            try:
                if root.winfo_exists():
                    app._on_close()
            except tk.TclError:
                pass

        self.addCleanup(close)
        root.update()
        return root, app

    def make_fixture(self) -> tuple[Path, dict[str, Path]]:
        root = self.workdir / ".minecraft"
        root.mkdir()
        old = root / "backup-old"
        old.mkdir()
        (old / "level.dat").write_bytes(b"a" * 1500)
        newer = root / "saves" / "backup-nested"
        newer.mkdir(parents=True)
        (newer / "region.mca").write_bytes(b"b" * 300)
        (newer / "nested.zip").write_bytes(b"z" * 50)
        # 真实的备份存储目录是容器：内部任意名称的归档按位置单独列为候选。
        backups = root / "backups"
        backups.mkdir()
        # 版本隔离目录下的备份应显示来源整合包 versions 后的文件夹名。
        zh_zip = root / "versions" / "1.20.1FORGE" / "backups" / "存档 七月.ZIP"
        zh_zip.parent.mkdir(parents=True)
        zh_zip.write_bytes(b"z" * 4096)
        seven = backups / "世界 快照.7z"
        seven.write_bytes(b"7" * 2048)
        # 普通模组/资源包/下载归档不应出现在候选中。
        (root / "mods").mkdir()
        (root / "mods" / "普通 模组包.zip").write_bytes(b"m" * 777)
        (root / "downloads").mkdir()
        (root / "downloads" / "普通整合包.zip").write_bytes(b"d" * 888)
        (root / "some_snapshots").mkdir()
        return root, {
            "old": old,
            "newer": newer,
            "zh_zip": zh_zip,
            "seven": seven,
            "ignored": root / "some_snapshots",
        }

    def scan_root(self, root: Path) -> None:
        normalized = os.path.normpath(str(root))
        if normalized not in self.app.roots:
            accepted, message = self.app.add_root(normalized)
            self.assertTrue(accepted, message)
        self.app.start_scan()
        self.pump_until(lambda: not self.app.scan_running)
        self.root.update()

    def test_initial_state_is_empty_and_explains_candidate_status(self) -> None:
        self.assertEqual(self.app.roots, [])
        self.assertEqual(self.app.roots_listbox.size(), 0)
        self.assertEqual(self.app.tree.get_children(), ())
        self.assertIn("候选备份", self.app.banner_label.cget("text"))
        self.assertIn("不代表绝对安全", self.app.banner_label.cget("text"))
        self.assertIn("不会自动扫描", self.app.banner_label.cget("text"))
        self.assertEqual(self.app.sort_var.get(), DEFAULT_SORT_LABEL)
        self.assertEqual(self.app.summary_var.get(), "已勾选 0 项 · 合计 0 B")
        self.assertEqual(str(self.app.scan_button.cget("state")), "disabled")
        self.assertEqual(str(self.app.cancel_button.cget("state")), "disabled")
        self.assertIn("尚未扫描", self.app.issues_text.get("1.0", "end"))
        # 初始页只保留标题、提醒、扫描范围和结果空状态。
        self.assertEqual(self.app.empty_title_var.get(), "从添加扫描目录开始")
        self.assertIn(".minecraft", self.app.empty_detail_var.get())
        self.assertIn("不会自动扫描", self.app.empty_detail_var.get())
        self.assertEqual(self.app.empty_state_frame.winfo_manager(), "place")
        self.assertFalse(self.app._roots_panel_open)
        self.assertEqual(self.app.roots_panel.winfo_manager(), "")
        self.assertEqual(self.app.search_wrap.winfo_manager(), "")
        self.assertEqual(self.app.advanced_panel.winfo_manager(), "")
        self.assertEqual(self.app.details_card.winfo_manager(), "")
        self.assertEqual(self.app.report_card.winfo_manager(), "")
        self.assertEqual(self.app.progress.winfo_manager(), "")
        self.assertEqual(self.app.cancel_button.winfo_manager(), "")
        self.assertEqual(self.app.add_root_button.cget("style"), "Primary.TButton")
        self.assertEqual(self.app.report_toggle_var.get(), "报告 · 暂无记录 ▾")
        self.assertEqual(self.app.summary_label.cget("fg").lower(), COLORS["text"].lower())
        self.app.start_scan()
        self.assertFalse(self.app.scan_running)
        self.assertIn("不会自动扫描", self.app.status_var.get())

    def test_folder_chooser_adds_root_and_remove_invalidates_results(self) -> None:
        root, _paths = self.make_fixture()
        with patch("mc_backup_cleaner.app.filedialog.askdirectory", return_value=str(root)):
            self.app._choose_root()
        self.assertEqual(self.app.roots, [os.path.normpath(str(root))])
        self.assertEqual(self.app.roots_listbox.get(0), os.path.normpath(str(root)))
        self.assertIn("已添加扫描根目录", self.app.status_var.get())
        duplicate, message = self.app.add_root(str(root))
        self.assertFalse(duplicate)
        self.assertIn("已在扫描根目录列表", message)
        rejected, message = self.app.add_root("C:\\")
        self.assertFalse(rejected)
        self.assertIn("不能选择", message)

        self.scan_root(root)
        chosen = self.app.candidates[0]
        self.app.toggle_checked_path(chosen.path)
        self.assertEqual(len(self.app.selection), 1)
        self.app.roots_listbox.selection_set(0)
        self.app._remove_selected_root()
        self.assertEqual(self.app.roots, [])
        self.assertEqual(self.app.candidates, [])
        self.assertEqual(self.app.tree.get_children(), ())
        self.assertEqual(len(self.app.selection), 0)
        self.assertIn("已清空", self.app.status_var.get())

    def test_roots_are_remembered_across_restarts_without_auto_scanning(self) -> None:
        root, paths = self.make_fixture()
        accepted, message = self.app.add_root(str(root))
        self.assertTrue(accepted, message)
        self.assertEqual(self.app.state_path, self.workdir / "settings" / "app-state.json")
        self.assertEqual(load_scan_roots(self.app.state_path), [os.path.normpath(str(root))])
        self.assertIn("根目录已记住", self.app.status_var.get())
        self.app._on_close()

        # 新的窗口/进程只读取本地 app-state.json，不自动扫描。
        root2, app2 = self._spawn_app()
        self.assertEqual(app2.roots, [os.path.normpath(str(root))])
        self.assertEqual(app2.roots_listbox.get(0), os.path.normpath(str(root)))
        self.assertEqual(app2.candidates, [])
        self.assertEqual(app2.tree.get_children(), ())
        self.assertFalse(app2.scan_running)
        self.assertIn("已恢复上次的 1 个扫描根目录", app2.status_var.get())
        self.assertIn("不会自动扫描", app2.status_var.get())

        # 恢复后的根目录可直接扫描，来源整合包列正确显示。
        app2.start_scan()
        self._pump_root_until(root2, lambda: not app2.scan_running)
        root2.update()
        self.assertEqual(len(app2.candidates), 4)
        values_by_path = {
            path: app2.tree.item(iid, "values")
            for iid, path in app2._visible_by_iid.items()
        }
        self.assertEqual(values_by_path[str(paths["zh_zip"])][1], "1.20.1FORGE")
        self.assertEqual(values_by_path[str(paths["seven"])][1], "未归属版本")

        # 从恢复的窗口移除根目录后，记忆文件随即清空；第三个窗口从空列表开始。
        app2.roots_listbox.selection_set(0)
        app2._remove_selected_root()
        self.assertEqual(app2.roots, [])
        self.assertEqual(load_scan_roots(app2.state_path), [])
        self.assertIn("新的根目录列表已记住", app2.status_var.get())
        app2._on_close()
        _root3, app3 = self._spawn_app()
        self.assertEqual(app3.roots, [])
        self.assertEqual(app3.roots_listbox.size(), 0)
        self.assertFalse(app3.scan_running)

    def test_corrupt_state_file_is_reported_and_app_still_starts(self) -> None:
        state_path = self.workdir / "settings" / "app-state.json"
        state_path.parent.mkdir(parents=True)
        state_path.write_text("{broken state", encoding="utf-8")
        _root2, app2 = self._spawn_app()
        self.assertEqual(app2.roots, [])
        self.assertEqual(app2.roots_listbox.size(), 0)
        self.assertFalse(app2.scan_running)
        self.assertIn("读取已记忆的扫描根目录失败", app2.status_var.get())

    def test_unusable_remembered_roots_are_skipped_with_notice(self) -> None:
        valid = self.workdir / "仍存在的根 目录"
        valid.mkdir()
        save_scan_roots(
            self.workdir / "settings" / "app-state.json",
            [str(valid), str(self.workdir / "已经消失的根"), "C:\\Windows"],
        )
        _root2, app2 = self._spawn_app()
        self.assertEqual(app2.roots, [os.path.normpath(str(valid))])
        self.assertIn("有 2 个已记忆的扫描根目录无法恢复", app2.status_var.get())
        self.assertIn("已恢复上次的 1 个扫描根目录", app2.status_var.get())

    def test_state_save_failure_keeps_session_usable_and_is_reported(self) -> None:
        root, _paths = self.make_fixture()
        blocked_state_path = self.workdir / "state-is-a-directory"
        blocked_state_path.mkdir()
        _root2, app2 = self._spawn_app(state_path=blocked_state_path)
        accepted, message = app2.add_root(str(root))
        self.assertTrue(accepted, message)
        self.assertEqual(app2.roots, [os.path.normpath(str(root))])
        self.assertEqual(app2.roots_listbox.size(), 1)
        self.assertIn("根目录记忆保存失败", app2.status_var.get())
        self.assertIn("本次会话仍可使用", app2.status_var.get())

    def test_scan_list_sort_filter_checkbox_and_selection_summary(self) -> None:
        root, paths = self.make_fixture()
        self.scan_root(root)
        self.assertFalse(self.app.scan_running)
        self.assertIsNotNone(self.app.last_result)
        self.assertFalse(self.app.last_result.cancelled)
        self.assertEqual(len(self.app.candidates), 4)
        names = {item.name for item in self.app.candidates}
        self.assertEqual(names, {"backup-old", "backup-nested", "存档 七月.ZIP", "世界 快照.7z"})
        self.assertNotIn("普通 模组包.zip", names)
        self.assertNotIn("普通整合包.zip", names)
        self.assertNotIn("backups", names)
        self.assertNotIn("some_snapshots", names)
        self.assertEqual(self.app.issues, [])
        self.assertEqual(len(self.app.tree.get_children()), 4)
        self.assertIn("当前显示 4 / 共 4 项", self.app.count_var.get())
        self.assertIn("候选", self.app.status_var.get())

        # 默认创建时间新到旧，与纯逻辑排序一致；未知时间不会凭空出现。
        expected_default = [item.path for item in sort_candidates(self.app.candidates)]
        self.assertEqual([item.path for item in self.app._visible], expected_default)
        reason_by_name = {}
        modpack_by_name = {}
        for iid in self.app.tree.get_children():
            values = self.app.tree.item(iid, "values")
            self.assertRegex(values[6], r"^\d{4}-\d{2}-\d{2} ")
            self.assertRegex(values[7], r"^\d{4}-\d{2}-\d{2} ")
            self.assertTrue(values[4], "命中依据列不能为空")
            self.assertEqual(self.app.tree.item(iid, "text"), "☐")
            reason_by_name[values[0]] = values[4]
            modpack_by_name[values[0]] = values[1]
        self.assertIn("位于备份目录 'backups' 内", reason_by_name["存档 七月.ZIP"])
        self.assertIn("位于备份目录 'backups' 内", reason_by_name["世界 快照.7z"])
        self.assertIn("backup-*", reason_by_name["backup-old"])
        self.assertIn("backup-*", reason_by_name["backup-nested"])
        self.assertEqual(modpack_by_name["存档 七月.ZIP"], "1.20.1FORGE")
        for name in ("backup-old", "backup-nested", "世界 快照.7z"):
            self.assertEqual(modpack_by_name[name], "未归属版本")
        self.app.filter_var.set("1.20.1FORGE")
        self.root.update()
        self.assertEqual([item.name for item in self.app._visible], ["存档 七月.ZIP"])
        self.assertIn("当前显示 1 / 共 4 项", self.app.count_var.get())
        self.app.filter_var.set("")
        self.root.update()

        # 按大小降序/升序，再点击创建时间表头切换新→旧。
        self.app.sort_var.set("大小：大 → 小")
        self.app._refresh_view()
        sizes = [item.size_bytes for item in self.app._visible]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertIn("大小 ↓", self.app.tree.heading("size")["text"])
        self.app._on_heading("size")
        self.assertEqual(self.app.sort_var.get(), "大小：小 → 大")
        sizes = [item.size_bytes for item in self.app._visible]
        self.assertEqual(sizes, sorted(sizes))
        self.app._on_heading("created")
        self.assertEqual(self.app.sort_var.get(), "创建时间：新 → 旧")

        # 文本 + 类型筛选，不影响已勾选状态和已勾选总大小。
        old_item = next(item for item in self.app.candidates if item.name == "backup-old")
        self.app.toggle_checked_path(old_item.path)
        old_iids = [iid for iid, path in self.app._visible_by_iid.items() if path == old_item.path]
        self.assertEqual(len(old_iids), 1)
        self.assertEqual(self.app.tree.item(old_iids[0], "text"), "☑")
        summary = self.app.summary_var.get()
        self.assertIn("已勾选 1 项", summary)
        self.assertIn(format_size(old_item.size_bytes), summary)

        self.app.filter_var.set("世界 快照")
        self.root.update()
        self.assertEqual([item.name for item in self.app._visible], ["世界 快照.7z"])
        self.assertIn("当前显示 1 / 共 4 项", self.app.count_var.get())
        self.assertIn("已勾选 1 项", self.app.summary_var.get())
        self.assertIn(format_size(old_item.size_bytes), self.app.summary_var.get())
        self.app.filter_var.set("")
        self.app.kind_var.set("ZIP 归档")
        self.app._refresh_view()
        self.assertEqual({item.kind.value for item in self.app._visible}, {"zip"})
        self.app.kind_var.set("全部类型")
        self.app._refresh_view()
        self.assertEqual(len(self.app._visible), 4)

        # 勾选当前筛选结果只影响可见行；清除全部勾选后总大小归零。
        # 两个勾选可见项都在 backups 容器里，之前勾选的 backup-old 被筛选隐藏。
        self.app.filter_var.set("backups")
        self.root.update()
        self.app._check_visible()
        self.assertEqual(len(self.app.selection), 3)  # 2 个可见项 + 之前被筛掉的 backup-old。
        self.assertTrue(self.app.selection.is_checked(old_item.path))
        self.app._clear_checks()
        self.assertEqual(len(self.app.selection), 0)
        self.assertEqual(self.app.summary_var.get(), "已勾选 0 项 · 合计 0 B")
        self.assertTrue(paths["zh_zip"].exists())

        # 新扫描会清空旧勾选。
        self.app.toggle_checked_path(self.app._visible[0].path)
        self.assertEqual(len(self.app.selection), 1)
        self.app.start_scan()
        self.pump_until(lambda: not self.app.scan_running)
        self.assertEqual(len(self.app.selection), 0)
        self.assertEqual(self.app.summary_var.get(), "已勾选 0 项 · 合计 0 B")

    def test_scope_card_is_compact_until_roots_are_managed(self) -> None:
        root, _paths = self.make_fixture()
        self.assertEqual(self.app.scope_summary_var.get(), "尚未添加目录")
        self.assertEqual(self.app.add_root_button.cget("text"), "添加扫描目录…")
        self.assertEqual(self.app.add_root_button.cget("style"), "Primary.TButton")
        self.assertEqual(self.app.manage_roots_button.winfo_manager(), "")
        accepted, message = self.app.add_root(str(root))
        self.assertTrue(accepted, message)
        self.root.update()
        self.assertIn("已记住 1 个目录", self.app.scope_summary_var.get())
        self.assertIn(".minecraft", self.app.scope_summary_var.get())
        self.assertEqual(str(self.app.scan_button.cget("state")), "normal")
        self.assertEqual(self.app.add_root_button.cget("text"), "添加目录…")
        self.assertEqual(
            self.app.add_root_button.cget("style"), "Surface.Secondary.TButton"
        )
        self.assertEqual(self.app.manage_roots_button.winfo_manager(), "grid")
        self.assertIn("管理目录 ▾", self.app.manage_roots_button.cget("text"))
        self.assertEqual(self.app.roots_panel.winfo_manager(), "")
        self.app._toggle_roots_panel()
        self.root.update()
        self.assertTrue(self.app._roots_panel_open)
        self.assertEqual(self.app.roots_panel.winfo_manager(), "grid")
        self.assertIn("管理目录 ▴", self.app.manage_roots_button.cget("text"))
        self.assertGreater(self.app.scope_card.winfo_reqheight(), 100)
        self.app.roots_listbox.selection_set(0)
        self.app._remove_selected_root()
        self.root.update()
        self.assertEqual(self.app.roots, [])
        self.assertFalse(self.app._roots_panel_open)
        self.assertEqual(self.app.roots_panel.winfo_manager(), "")
        self.assertEqual(self.app.manage_roots_button.winfo_manager(), "")
        self.assertEqual(self.app.scope_summary_var.get(), "尚未添加目录")
        self.assertEqual(self.app.add_root_button.cget("text"), "添加扫描目录…")
        self.assertEqual(self.app.add_root_button.cget("style"), "Primary.TButton")
        self.assertEqual(str(self.app.scan_button.cget("state")), "disabled")

    def test_compact_table_inspects_hides_and_copies_candidate_details(self) -> None:
        root, paths = self.make_fixture()
        self.scan_root(root)
        self.root.update()
        self.assertEqual(
            tuple(self.app.tree["displaycolumns"]), ("modpack", "name", "size", "created")
        )
        self.assertEqual(self.app.search_wrap.winfo_manager(), "grid")
        self.assertEqual(self.app.advanced_toggle_button.winfo_manager(), "grid")
        self.assertEqual(self.app.details_card.winfo_manager(), "grid")
        self.assertEqual(self.app.details_placeholder.winfo_manager(), "grid")
        self.assertEqual(self.app.detail_fields.winfo_manager(), "")
        self.assertEqual(self.app.count_badge.winfo_manager(), "grid")
        self.assertIn("未见访问问题", self.app.report_toggle_var.get())
        self.assertFalse(self.app._report_expanded)
        self.assertEqual(self.app.report_card.winfo_manager(), "")

        zh = next(item for item in self.app.candidates if item.path == str(paths["zh_zip"]))
        zh_iid = next(
            iid for iid, path in self.app._visible_by_iid.items() if path == zh.path
        )
        self.app.tree.selection_set(zh_iid)
        self.app.tree.focus(zh_iid)
        self.app._on_tree_selection_changed()
        self.root.update()
        self.assertEqual(self.app._inspected_path, zh.path)
        self.assertEqual(self.app.detail_fields.winfo_manager(), "grid")
        self.assertEqual(self.app.details_placeholder.winfo_manager(), "")
        details = self.app._detail_vars
        self.assertEqual(details["modpack"].get(), "1.20.1FORGE")
        self.assertEqual(details["name"].get(), "存档 七月.ZIP")
        self.assertEqual(details["path"].get(), str(paths["zh_zip"]))
        self.assertEqual(details["reason"].get(), zh.matched_rule)
        self.assertIn("位于备份目录 'backups' 内", details["reason"].get())
        self.assertEqual(details["kind"].get(), zh.kind.label)
        self.assertIn(zh.kind.label, details["meta_summary"].get())
        self.assertIn(format_size(zh.size_bytes), details["meta_summary"].get())
        self.assertIn(format_size(zh.size_bytes), details["size"].get())
        self.assertRegex(details["created"].get(), r"^\d{4}-\d{2}-\d{2} ")
        self.assertRegex(details["modified"].get(), r"^\d{4}-\d{2}-\d{2} ")
        self.assertEqual(str(self.app.copy_path_button.cget("state")), "normal")

        self.app._copy_inspected_path()
        self.root.update()
        self.assertEqual(self.root.clipboard_get(), str(paths["zh_zip"]))
        self.assertIn("已复制完整路径", self.app.status_var.get())

        # 排序后仍选中/查看同一路径，不出现行号复用导致的信息错配。
        self.app._on_heading("size")
        self.root.update()
        self.assertEqual(self.app._inspected_path, zh.path)
        selected_iid = self.app.tree.selection()[0]
        self.assertEqual(self.app._visible_by_iid[selected_iid], zh.path)
        self.assertEqual(self.app._detail_vars["path"].get(), zh.path)

        # 被筛选隐藏时详情清空，但勾选状态和合计保持。
        seven = next(item for item in self.app.candidates if item.path == str(paths["seven"]))
        self.app.filter_var.set("世界 快照")
        self.root.update()
        self.assertIsNone(self.app._inspected_path)
        self.assertIsNone(self.app._last_inspected)
        self.assertEqual(self.app.detail_fields.winfo_manager(), "")
        self.assertEqual(self.app.details_placeholder.winfo_manager(), "grid")
        self.assertEqual(str(self.app.copy_path_button.cget("state")), "disabled")
        self.app.filter_var.set("")
        self.root.update()
        self.app.toggle_checked_path(seven.path)
        self.root.update()
        self.assertEqual(self.app._inspected_path, seven.path)
        self.assertEqual(self.app._detail_vars["modpack"].get(), "未归属版本")
        self.assertEqual(self.app._detail_vars["name"].get(), "世界 快照.7z")
        self.assertIn("已勾选 1 项", self.app.summary_var.get())
        self.assertEqual(
            self.app.summary_label.cget("fg").lower(), COLORS["accent_text"].lower()
        )
        self.assertIn("尚未移动", self.app.selection_note_label.cget("text"))
        self.assertEqual(str(self.app.delete_button.cget("state")), "normal")

    def test_empty_states_while_scanning_and_no_candidates(self) -> None:
        empty_root = self.workdir / "empty-pack"
        empty_root.mkdir()
        accepted, message = self.app.add_root(str(empty_root))
        self.assertTrue(accepted, message)
        self.root.update()
        self.assertEqual(self.app.empty_title_var.get(), "扫描范围已准备好")
        self.assertIn("开始扫描", self.app.empty_detail_var.get())
        self.assertEqual(self.app.empty_state_frame.winfo_manager(), "place")
        fake = BlockingScanner()
        self.app.scanner_factory = lambda _rules: fake
        self.app.start_scan()
        self.root.update()
        self.assertEqual(self.app.empty_title_var.get(), "正在只读扫描…")
        self.assertIn("不会改动任何备份", self.app.empty_detail_var.get())
        self.assertEqual(self.app.progress.winfo_manager(), "grid")
        self.assertEqual(self.app.cancel_button.winfo_manager(), "grid")
        self.pump_until(fake.started.is_set, timeout=3.0)
        fake.release.set()
        self.pump_until(lambda: not self.app.scan_running, timeout=4.0)
        self.root.update()
        self.assertEqual(self.app.candidates, [])
        self.assertEqual(self.app.empty_title_var.get(), "没有找到候选备份")
        self.assertIn("模组包、资源包", self.app.empty_detail_var.get())
        self.assertEqual(self.app.empty_state_frame.winfo_manager(), "place")
        self.assertEqual(self.app.search_wrap.winfo_manager(), "")
        self.assertEqual(self.app.details_card.winfo_manager(), "")
        self.assertEqual(self.app.progress.winfo_manager(), "")
        self.assertEqual(self.app.cancel_button.winfo_manager(), "")
        self.assertEqual(self.app.empty_action_button.winfo_manager(), "")

    def test_advanced_panel_badge_and_filter_empty_action(self) -> None:
        root, _paths = self.make_fixture()
        self.scan_root(root)
        self.root.update()
        self.assertFalse(self.app._advanced_panel_open)
        self.assertEqual(self.app.advanced_toggle_var.get(), "筛选与排序 ▾")
        self.assertEqual(self.app.advanced_panel.winfo_manager(), "")
        self.app._toggle_advanced_panel()
        self.root.update()
        self.assertTrue(self.app._advanced_panel_open)
        self.assertEqual(self.app.advanced_panel.winfo_manager(), "grid")
        self.assertEqual(self.app.advanced_toggle_var.get(), "筛选与排序 ▴")
        self.app.kind_var.set("ZIP 归档")
        self.app._refresh_view()
        self.app._set_advanced_panel_open(False)
        self.root.update()
        self.assertEqual(self.app.advanced_panel.winfo_manager(), "")
        self.assertIn("已启用", self.app.advanced_toggle_var.get())
        self.assertIn("▾", self.app.advanced_toggle_var.get())
        self.app.kind_var.set("全部类型")
        self.app.filter_var.set("完全不存在")
        self.root.update()
        self.assertEqual(self.app._visible, [])
        self.assertEqual(self.app.empty_title_var.get(), "没有符合当前条件的候选")
        self.assertEqual(self.app.empty_state_frame.winfo_manager(), "place")
        self.assertEqual(self.app.empty_action_button.winfo_manager(), "pack")
        self.assertEqual(self.app.clear_filter_button.winfo_manager(), "pack")
        self.assertIn("可以清除搜索或关闭类型筛选", self.app.empty_detail_var.get())
        self.app.empty_action_button.invoke()
        self.root.update()
        self.assertEqual(self.app.filter_var.get(), "")
        self.assertEqual(len(self.app._visible), 4)
        self.assertEqual(self.app.empty_state_frame.winfo_manager(), "")
        self.assertEqual(self.app.empty_action_button.winfo_manager(), "")
        self.assertEqual(self.app.clear_filter_button.winfo_manager(), "")

    def test_unknown_time_is_rendered_as_unknown(self) -> None:
        root, _paths = self.make_fixture()
        self.scan_root(root)
        from dataclasses import replace

        self.app.candidates = [replace(item, created_at=None, modified_at=None) for item in self.app.candidates]
        self.app._refresh_view()
        for iid in self.app.tree.get_children():
            values = self.app.tree.item(iid, "values")
            self.assertEqual(values[6], "未知")
            self.assertEqual(values[7], "未知")
        # 未知创建时间始终排在最后。
        self.assertEqual(
            sum(1 for item in self.app._visible[: -4] if item.created_at is None),
            0,
        )

    def test_real_checkbox_click_and_space_key_toggle(self) -> None:
        root, _paths = self.make_fixture()
        self.scan_root(root)
        self.root.deiconify()
        self.root.update()
        try:
            iid = self.app.tree.get_children()[0]
            self.app.tree.see(iid)
            self.root.update()
            bbox = self.app.tree.bbox(iid, "#0")
            self.assertTrue(bbox, "Treeview 首列应可见")
            self.app.tree.event_generate(
                "<Button-1>", x=bbox[0] + bbox[2] // 2, y=bbox[1] + bbox[3] // 2
            )
            self.root.update()
            self.assertEqual(self.app.tree.item(iid, "text"), "☑")
            self.assertEqual(len(self.app.selection), 1)
            self.assertIn("已勾选 1 项", self.app.summary_var.get())
            self.app.tree.focus_set()
            self.app.tree.focus(iid)
            self.root.update()
            self.app.tree.event_generate("<space>")
            self.root.update()
            self.assertEqual(self.app.tree.item(iid, "text"), "☐")
            self.assertEqual(len(self.app.selection), 0)
        finally:
            self.root.withdraw()
            self.root.update()

    def test_rule_editor_opens_validates_and_saves(self) -> None:
        self.root.deiconify()
        self.root.update()
        try:
            self.app.open_rules_dialog()
            self.root.update()
            dialog = self.app._rules_dialog
            self.assertIsNotNone(dialog)
            self.assertTrue(dialog.winfo_exists())
            hint = dialog.excluded_hint_label.cget("text")
            self.assertIn("versions 不排除", hint)
            self.assertNotIn("assets、versions", hint)
            self.assertEqual(dialog.cget("bg"), COLORS["page"])
            dialog.patterns_text.delete("1.0", "end")
            dialog.patterns_text.insert("1.0", "快照-*\n我的备份\n")
            dialog.extensions_var.set("zip, rar")
            dialog.archive_patterns_text.delete("1.0", "end")
            dialog.archive_patterns_text.insert("1.0", "*manual*\n*快照*\n")
            dialog.backup_container_names_var.set("backups, custom-backups")
            dialog.excluded_dirs_var.set("mods, tmp-cache")
            dialog.include_all_var.set(True)
            dialog._save()
            self.root.update()
            expected = BackupRules(
                ("快照-*", "我的备份"),
                (".zip", ".rar"),
                ("*manual*", "*快照*"),
                ("backups", "custom-backups"),
                ("mods", "tmp-cache"),
                True,
            )
            self.assertEqual(self.app.rules, expected)
            self.assertTrue(self.app.rules.include_all_archives)
            self.assertEqual(load_rules(self.config_path), expected)
            self.assertEqual(dialog.winfo_exists(), 0)
            self.assertIn("已保存并应用", self.app.status_var.get())
        finally:
            self.root.withdraw()
            self.root.update()

    def test_scan_runs_in_worker_and_can_be_cancelled_without_freezing_ui(self) -> None:
        root, _paths = self.make_fixture()
        accepted, message = self.app.add_root(str(root))
        self.assertTrue(accepted, message)
        fake = BlockingScanner()
        self.app.scanner_factory = lambda _rules: fake
        beats: list[float] = []
        heartbeat_id: list[str | None] = [None]

        def cancel_heartbeat() -> None:
            if heartbeat_id[0] is not None:
                try:
                    self.root.after_cancel(heartbeat_id[0])
                except tk.TclError:
                    pass

        def heartbeat() -> None:
            beats.append(time.monotonic())
            if not self.app._closing:
                heartbeat_id[0] = self.root.after(15, heartbeat)

        heartbeat_id[0] = self.root.after(15, heartbeat)
        self.addCleanup(cancel_heartbeat)
        self.app.start_scan()
        self.assertTrue(self.app.scan_running)
        self.assertEqual(str(self.app.scan_button.cget("state")), "disabled")
        self.assertEqual(str(self.app.cancel_button.cget("state")), "normal")
        self.assertEqual(self.app.progress.winfo_manager(), "grid")
        self.assertEqual(self.app.cancel_button.winfo_manager(), "grid")
        self.assertEqual(self.app.empty_title_var.get(), "正在只读扫描…")
        self.assertIn("正在只读扫描", self.app.status_var.get())
        self.pump_until(fake.started.is_set, timeout=3.0)
        self.assertNotEqual(fake.worker_thread_id, threading.get_ident())
        # 扫描线程仍在等待时，Tk 事件循环已多次执行心跳，证明扫描没有卡住界面。
        self.pump_until(lambda: len(beats) >= 3, timeout=3.0)
        self.assertTrue(self.app.scan_running)
        self.app.cancel_scan()
        self.pump_until(lambda: not self.app.scan_running, timeout=4.0)
        self.root.update()
        self.assertTrue(fake.cancelled.is_set())
        self.assertTrue(self.app.last_result.cancelled)
        self.assertIn("扫描已取消", self.app.status_var.get())
        self.assertIn("不完整", self.app.status_var.get())
        self.assertEqual(str(self.app.scan_button.cget("state")), "normal")
        self.assertEqual(str(self.app.cancel_button.cget("state")), "disabled")
        self.assertEqual(self.app.progress.winfo_manager(), "")
        self.assertEqual(self.app.cancel_button.winfo_manager(), "")
        self.assertEqual(self.app.empty_title_var.get(), "扫描已取消，结果不完整")
        fake.release.set()

    def test_scan_issues_are_shown_and_remaining_candidates_still_complete(self) -> None:
        root = self.workdir / "root"
        root.mkdir()
        backups = root / "backups"
        backups.mkdir()
        (backups / "good.zip").write_bytes(b"good")
        vanished = backups / "vanished.7z"
        vanished.write_bytes(b"fake")
        vanished_key = os.path.normcase(str(vanished))

        def guarded_lstat(path: str):
            if os.path.normcase(path) == vanished_key:
                raise FileNotFoundError(2, "fake path disappeared", path)
            return os.lstat(path)

        self.app.scanner_factory = lambda rules: BackupScanner(rules, lstat_func=guarded_lstat)
        self.scan_root(root)
        self.assertFalse(self.app.scan_running)
        self.assertEqual([item.name for item in self.app.candidates], ["good.zip"])
        self.assertEqual([(issue.code, issue.path) for issue in self.app.issues], [("not_found", str(vanished))])
        issue_text = self.app.issues_text.get("1.0", "end")
        self.assertIn("路径消失", issue_text)
        self.assertIn(str(vanished), issue_text)
        self.assertIn("访问问题 1 项", self.app.status_var.get())
        self.assertIn("继续", self.app.status_var.get())
        # 有访问问题时自动展开一次报告，标签同时显示数量；仍可手动收起再展开。
        self.assertTrue(self.app._report_expanded)
        self.assertEqual(self.app.report_card.winfo_manager(), "grid")
        self.assertIn("1 个访问问题", self.app.report_toggle_var.get())
        self.assertIn("▴", self.app.report_toggle_var.get())
        self.app._toggle_report()
        self.root.update()
        self.assertFalse(self.app._report_expanded)
        self.assertEqual(self.app.report_card.winfo_manager(), "")
        self.assertIn("▾", self.app.report_toggle_var.get())
        self.app._toggle_report()
        self.root.update()
        self.assertEqual(self.app.report_card.winfo_manager(), "grid")

    def test_rules_save_persists_only_rules_and_invalidates_current_results(self) -> None:
        root, _paths = self.make_fixture()
        self.scan_root(root)
        self.assertTrue(self.app.candidates)
        new_rules = BackupRules(("快照-*", "我的备份"), (".rar", ".zip"))
        self.assertTrue(self.app._save_rules_from_dialog(new_rules))
        self.assertEqual(self.app.rules, new_rules)
        self.assertEqual(load_rules(self.config_path), new_rules)
        self.assertEqual(self.app.candidates, [])
        self.assertEqual(self.app.tree.get_children(), ())
        self.assertIn("已保存并应用", self.app.status_var.get())

    # ------------------------------------------------------------------ 回收站确认与结果
    def test_delete_action_requires_complete_scan_and_checked_items(self) -> None:
        self.assertEqual(str(self.app.delete_button.cget("state")), "disabled")
        root, _paths = self.make_fixture()
        self.scan_root(root)
        self.assertEqual(str(self.app.delete_button.cget("state")), "disabled")
        chosen = self.app.candidates[0]
        self.app.toggle_checked_path(chosen.path)
        self.assertEqual(str(self.app.delete_button.cget("state")), "normal")
        # 取消或失败的扫描结果即使被程序化塞回，也绝不允许进入删除确认。
        self.app.last_result = replace(self.app.last_result, cancelled=True)
        self.app._update_controls()
        self.assertEqual(str(self.app.delete_button.cget("state")), "disabled")
        with patch("mc_backup_cleaner.app.messagebox.showwarning") as warning:
            self.app.request_delete()
        warning.assert_called_once()
        self.assertIsNone(self.app._delete_dialog)
        self.assertIsNone(self.app.last_deletion_result)
        self.assertEqual(len(self.app.selection), 1)
        self.assertTrue(self.app.selection.is_checked(chosen.path))
        self.assertTrue(Path(chosen.path).exists())
        self.app.last_result = replace(self.app.last_result, cancelled=False, completed=False)
        self.app._update_controls()
        self.assertEqual(str(self.app.delete_button.cget("state")), "disabled")

    def test_confirmation_lists_only_checked_items_and_cancel_deletes_nothing(self) -> None:
        root, paths = self.make_fixture()
        self.scan_root(root)
        by_name = {item.name: item for item in self.app.candidates}
        chosen = [by_name["backup-old"], by_name["存档 七月.ZIP"]]
        for item in chosen:
            self.app.toggle_checked_path(item.path)
        total = sum(item.size_bytes for item in chosen)
        # 即使其中一项被筛选隐藏，确认窗口仍必须列出全部已勾选项。
        self.app.filter_var.set("存档 七月")
        self.root.update()
        self.assertEqual(len(self.app._visible), 1)
        backend_created: list[bool] = []
        self.app.recycle_backend_factory = lambda: backend_created.append(True)
        self.app.request_delete()
        self.root.update()
        dialog = self.app._delete_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.winfo_exists())
        self.assertIn("2 项", dialog.header_label.cget("text"))
        self.assertIn("数量：2 项", dialog.summary_label.cget("text"))
        self.assertIn(format_size(total), dialog.summary_label.cget("text"))
        self.assertIn("按当前扫描结果", dialog.summary_label.cget("text"))
        listing = dialog.items_text.get("1.0", "end")
        for item in chosen:
            self.assertIn(item.path, listing)
        self.assertNotIn(by_name["世界 快照.7z"].path, listing)
        self.assertNotIn(by_name["backup-nested"].path, listing)
        safety = dialog.safety_label.cget("text")
        self.assertIn("不会立即释放磁盘空间", safety)
        self.assertIn("不会清空回收站", safety)
        self.assertFalse(dialog.permanent_var.get())
        self.assertIn("disabled", dialog.permanent_check.state())
        self.assertIn("本版禁用", dialog.permanent_check.cget("text"))

        # 调用取消按钮：没有任何后端调用、文件仍存在、勾选保留。
        dialog.cancel_button.invoke()
        self.root.update()
        self.assertEqual(dialog.winfo_exists(), 0)
        self.assertIsNone(self.app.last_deletion_result)
        self.assertEqual(backend_created, [])
        self.assertFalse(self.app.delete_running)
        for item in chosen:
            self.assertTrue(Path(item.path).exists())
        self.assertEqual(len(self.app.selection), 2)
        self.assertEqual(str(self.app.delete_button.cget("state")), "normal")

    def test_confirmation_button_moves_only_selected_and_updates_list_and_report(self) -> None:
        root, paths = self.make_fixture()
        self.scan_root(root)
        by_name = {item.name: item for item in self.app.candidates}
        chosen = [by_name["backup-old"], by_name["存档 七月.ZIP"]]
        for item in chosen:
            self.app.toggle_checked_path(item.path)
        backend = FakeRecycleBackend(self.workdir / "假回收站")
        self.app.recycle_backend_factory = lambda: backend
        self.app.request_delete()
        self.root.update()
        dialog = self.app._delete_dialog
        self.assertIsNotNone(dialog)
        dialog.confirm_button.invoke()
        self.root.update()
        self.pump_until(lambda: not self.app.delete_running)
        self.root.update()
        result = self.app.last_deletion_result
        self.assertIsNotNone(result)
        self.assertEqual(result.moved_count, 2)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.not_attempted_count, 0)
        self.assertFalse(result.cancelled)
        self.assertEqual(set(backend.calls), {item.path for item in chosen})
        for item in chosen:
            self.assertFalse(Path(item.path).exists())
        remaining_names = {item.name for item in self.app.candidates}
        self.assertEqual(remaining_names, {"backup-nested", "世界 快照.7z"})
        self.assertEqual(len(self.app.tree.get_children()), 2)
        self.assertTrue(paths["newer"].exists())
        self.assertTrue(paths["seven"].exists())
        self.assertEqual(len(self.app.selection), 0)
        self.assertEqual(self.app.summary_var.get(), "已勾选 0 项 · 合计 0 B")
        self.assertEqual(str(self.app.delete_button.cget("state")), "disabled")
        self.assertEqual(str(self.app.scan_button.cget("state")), "normal")
        status = self.app.status_var.get()
        self.assertIn("已将 2 项", status)
        self.assertIn("没有立即释放磁盘空间", status)
        self.assertIn("自行清空回收站", status)
        report = self.app.issues_text.get("1.0", "end")
        for outcome in result.outcomes:
            self.assertIn("[已移入回收站]", report)
            self.assertIn(outcome.candidate.path, report)
            self.assertIn(outcome.recycle_path, report)
        self.assertTrue(self.app._report_expanded)
        self.assertEqual(self.app.report_card.winfo_manager(), "grid")
        self.assertIn("最新操作结果", self.app.report_toggle_var.get())
        self.assertIn("▴", self.app.report_toggle_var.get())
        self.assertIsNotNone(self.app.last_result)
        self.assertTrue(self.app.last_result.usable_for_deletion)
        self.assertEqual({item.name for item in self.app.last_result.candidates}, remaining_names)

    def test_cancel_during_recycle_batch_finishes_current_item_and_preserves_rest(self) -> None:
        root, _paths = self.make_fixture()
        self.scan_root(root)
        by_name = {item.name: item for item in self.app.candidates}
        chosen = [by_name["backup-old"], by_name["存档 七月.ZIP"], by_name["世界 快照.7z"]]
        for item in chosen:
            self.app.toggle_checked_path(item.path)
        backend = BlockingDeleteBackend(self.workdir / "假回收站")
        self.app.recycle_backend_factory = lambda: backend
        self.app.request_delete()
        self.root.update()
        self.app._delete_dialog.confirm_button.invoke()
        self.root.update()
        self.pump_until(backend.started.is_set, timeout=4.0)
        self.assertTrue(self.app.delete_running)
        self.assertEqual(str(self.app.cancel_button.cget("state")), "normal")
        beats: list[float] = []
        heartbeat_id: list[str | None] = [None]

        def cancel_heartbeat() -> None:
            if heartbeat_id[0] is not None:
                try:
                    self.root.after_cancel(heartbeat_id[0])
                except tk.TclError:
                    pass

        def heartbeat() -> None:
            beats.append(time.monotonic())
            if not self.app._closing and self.app.delete_running:
                heartbeat_id[0] = self.root.after(15, heartbeat)

        heartbeat_id[0] = self.root.after(15, heartbeat)
        self.addCleanup(cancel_heartbeat)
        self.pump_until(lambda: len(beats) >= 3, timeout=3.0)
        # 删除线程阻塞时界面心跳依然运行，操作按钮、筛选和勾选均被锁定。
        self.assertEqual(str(self.app.scan_button.cget("state")), "disabled")
        self.assertEqual(str(self.app.filter_entry.cget("state")), "disabled")
        self.assertTrue(self.app.check_visible_button.instate(["disabled"]))
        self.app.cancel_button.invoke()
        self.root.update()
        self.assertTrue(self.app.delete_cancel_requested)
        self.assertEqual(str(self.app.cancel_button.cget("state")), "disabled")
        self.assertIn("正在取消回收站操作", self.app.status_var.get())
        backend.allow.set()
        self.pump_until(lambda: not self.app.delete_running, timeout=5.0)
        self.root.update()
        result = self.app.last_deletion_result
        self.assertIsNotNone(result)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.moved_count, 1)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.not_attempted_count, 2)
        self.assertEqual(backend.calls, [chosen[0].path])
        self.assertEqual(len(self.app.candidates), 3)
        self.assertEqual(len(self.app.selection), 2)
        for outcome in result.outcomes[1:]:
            self.assertEqual(outcome.status, OutcomeStatus.NOT_ATTEMPTED)
            self.assertTrue(Path(outcome.candidate.path).exists())
            self.assertTrue(self.app.selection.is_checked(outcome.candidate.path))
        self.assertFalse(Path(chosen[0].path).exists())
        self.assertEqual(str(self.app.scan_button.cget("state")), "normal")
        self.assertEqual(str(self.app.delete_button.cget("state")), "normal")
        status = self.app.status_var.get()
        self.assertIn("操作已取消", status)
        self.assertIn("2 项未处理", status)
        report = self.app.issues_text.get("1.0", "end")
        self.assertIn("[已取消，未处理]", report)
        for outcome in result.outcomes[1:]:
            self.assertIn(outcome.candidate.path, report)

    def test_failed_recycle_item_stays_listed_and_checked_with_report(self) -> None:
        root, _paths = self.make_fixture()
        self.scan_root(root)
        by_name = {item.name: item for item in self.app.candidates}
        chosen = [by_name["backup-old"], by_name["存档 七月.ZIP"]]
        for item in chosen:
            self.app.toggle_checked_path(item.path)
        original_paths = {item.path for item in self.app.candidates}
        # 扫描顺序中 backup-old 在最前；仅让这一项失败，下一项仍应继续。
        first_path = next(item.path for item in self.app.candidates if item.path in {c.path for c in chosen})
        backend = FailingFakeBackend(self.workdir / "假回收站", first_path)
        self.app.recycle_backend_factory = lambda: backend
        self.app.request_delete()
        self.root.update()
        self.app._delete_dialog.confirm_button.invoke()
        self.root.update()
        self.pump_until(lambda: not self.app.delete_running)
        self.root.update()
        result = self.app.last_deletion_result
        self.assertIsNotNone(result)
        self.assertEqual(result.moved_count, 1)
        self.assertEqual(result.failed_count, 1)
        self.assertEqual(result.not_attempted_count, 0)
        failed = next(outcome for outcome in result.outcomes if outcome.status is OutcomeStatus.FAILED)
        moved = next(outcome for outcome in result.outcomes if outcome.status is OutcomeStatus.MOVED)
        self.assertTrue(Path(failed.candidate.path).exists())
        self.assertFalse(Path(moved.candidate.path).exists())
        self.assertEqual(
            {item.path for item in self.app.candidates},
            original_paths - {moved.candidate.path},
        )
        self.assertEqual(len(self.app.candidates), 3)
        self.assertTrue(self.app.selection.is_checked(failed.candidate.path))
        self.assertFalse(self.app.selection.is_checked(moved.candidate.path))
        self.assertEqual(len(self.app.selection), 1)
        summary = self.app.summary_var.get()
        self.assertIn("已勾选 1 项", summary)
        self.assertIn(format_size(failed.candidate.size_bytes), summary)
        self.assertEqual(str(self.app.delete_button.cget("state")), "normal")
        status = self.app.status_var.get()
        self.assertIn("成功 1 项，失败 1 项", status)
        self.assertIn("失败项仍在列表中", status)
        report = self.app.issues_text.get("1.0", "end")
        self.assertIn("[未移动]", report)
        self.assertIn(failed.candidate.path, report)
        self.assertIn("模拟回收站拒绝", report)
        self.assertIn("[已移入回收站]", report)
        self.assertIn(moved.candidate.path, report)

    def test_close_request_during_recycle_only_requests_cancel_and_keeps_window(self) -> None:
        root, _paths = self.make_fixture()
        self.scan_root(root)
        self.app.toggle_checked_path(self.app.candidates[0].path)
        backend = BlockingDeleteBackend(self.workdir / "假回收站")
        self.app.recycle_backend_factory = lambda: backend
        self.app.request_delete()
        self.root.update()
        self.app._delete_dialog.confirm_button.invoke()
        self.root.update()
        self.pump_until(backend.started.is_set, timeout=4.0)
        self.app._on_close()
        self.root.update()
        self.assertTrue(self.app.delete_running)
        self.assertTrue(self.root.winfo_exists())
        self.assertTrue(self.app.delete_cancel_requested)
        backend.allow.set()
        self.pump_until(lambda: not self.app.delete_running, timeout=5.0)
        result = self.app.last_deletion_result
        self.assertIsNotNone(result)
        self.assertEqual(result.moved_count, 1)
        self.assertEqual(result.not_attempted_count, 0)
        self.app._on_close()


if __name__ == "__main__":
    unittest.main()
