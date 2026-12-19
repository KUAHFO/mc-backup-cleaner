from __future__ import annotations

import os
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from mc_backup_cleaner.app import BackupCleanerApp
from mc_backup_cleaner.models import ScanResult
from mc_backup_cleaner.rules import BackupRules, load_rules
from mc_backup_cleaner.scanner import BackupScanner
from mc_backup_cleaner.view import (
    DEFAULT_SORT_LABEL,
    format_size,
    sort_candidates,
)

from tests.support import cleanup_test_dir, make_test_dir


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

    def make_fixture(self) -> tuple[Path, dict[str, Path]]:
        root = self.workdir / "假备份 根目录"
        root.mkdir()
        old = root / "backup-old"
        old.mkdir()
        (old / "level.dat").write_bytes(b"a" * 1500)
        newer = root / "saves" / "backups"
        newer.mkdir(parents=True)
        (newer / "region.mca").write_bytes(b"b" * 300)
        (newer / "nested.zip").write_bytes(b"z" * 50)
        zh_zip = root / "存档 七月.ZIP"
        zh_zip.write_bytes(b"z" * 4096)
        nested = root / "saves" / "普通目录"
        nested.mkdir()
        seven = nested / "世界 快照.7z"
        seven.write_bytes(b"7" * 2048)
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
        self.assertEqual(str(self.app.scan_button.cget("state")), "normal")
        self.assertEqual(str(self.app.cancel_button.cget("state")), "disabled")
        self.assertIn("尚未扫描", self.app.issues_text.get("1.0", "end"))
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
        self.app.toggle_checked_path(self.app.candidates[0].path)
        self.assertEqual(len(self.app.selection), 1)
        self.app.roots_listbox.selection_set(0)
        self.app._remove_selected_root()
        self.assertEqual(self.app.roots, [])
        self.assertEqual(self.app.candidates, [])
        self.assertEqual(self.app.tree.get_children(), ())
        self.assertEqual(len(self.app.selection), 0)
        self.assertIn("已清空", self.app.status_var.get())

    def test_scan_list_sort_filter_checkbox_and_selection_summary(self) -> None:
        root, paths = self.make_fixture()
        self.scan_root(root)
        self.assertFalse(self.app.scan_running)
        self.assertIsNotNone(self.app.last_result)
        self.assertFalse(self.app.last_result.cancelled)
        self.assertEqual(len(self.app.candidates), 4)
        names = {item.name for item in self.app.candidates}
        self.assertEqual(names, {"backup-old", "backups", "存档 七月.ZIP", "世界 快照.7z"})
        self.assertNotIn("some_snapshots", names)
        self.assertEqual(self.app.issues, [])
        self.assertEqual(len(self.app.tree.get_children()), 4)
        self.assertIn("当前显示 4 / 共 4 项", self.app.count_var.get())
        self.assertIn("候选", self.app.status_var.get())

        # 默认创建时间新到旧，与纯逻辑排序一致；未知时间不会凭空出现。
        expected_default = [item.path for item in sort_candidates(self.app.candidates)]
        self.assertEqual([item.path for item in self.app._visible], expected_default)
        for iid in self.app.tree.get_children():
            values = self.app.tree.item(iid, "values")
            self.assertRegex(values[4], r"^\d{4}-\d{2}-\d{2} ")
            self.assertRegex(values[5], r"^\d{4}-\d{2}-\d{2} ")
            self.assertEqual(self.app.tree.item(iid, "text"), "☐")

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
        self.app.filter_var.set("saves")
        self.root.update()
        self.app._check_visible()
        self.assertEqual(len(self.app.selection), 3)  # 2 个可见项 + 之前被筛掉的 backup-old。
        self.assertTrue(self.app.selection.is_checked(old_item.path))
        self.assertTrue(all(item.path in self.app.selection._checked for item in self.app._visible))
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

    def test_unknown_time_is_rendered_as_unknown(self) -> None:
        root, _paths = self.make_fixture()
        self.scan_root(root)
        from dataclasses import replace

        self.app.candidates = [replace(item, created_at=None, modified_at=None) for item in self.app.candidates]
        self.app._refresh_view()
        for iid in self.app.tree.get_children():
            values = self.app.tree.item(iid, "values")
            self.assertEqual(values[4], "未知")
            self.assertEqual(values[5], "未知")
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
            dialog.patterns_text.delete("1.0", "end")
            dialog.patterns_text.insert("1.0", "快照-*\n我的备份\n")
            dialog.extensions_var.set("zip, rar")
            dialog._save()
            self.root.update()
            expected = BackupRules(("快照-*", "我的备份"), (".zip", ".rar"))
            self.assertEqual(self.app.rules, expected)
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
        fake.release.set()

    def test_scan_issues_are_shown_and_remaining_candidates_still_complete(self) -> None:
        root = self.workdir / "root"
        root.mkdir()
        (root / "good.zip").write_bytes(b"good")
        vanished = root / "vanished.7z"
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


if __name__ == "__main__":
    unittest.main()
