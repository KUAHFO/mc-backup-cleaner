from __future__ import annotations

import os
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mc_backup_cleaner.models import ItemKind
from mc_backup_cleaner.rules import BackupRules
from mc_backup_cleaner.scanner import BackupScanner

from tests.support import (
    cleanup_test_dir,
    create_junction,
    make_test_dir,
    remove_junction,
)


class ScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = make_test_dir("scan-")
        self.addCleanup(cleanup_test_dir, self.workdir)

    def test_minecraft_root_only_lists_context_or_backup_named_archives(self) -> None:
        root = self.workdir / ".minecraft"
        root.mkdir()
        backups = root / "backups"
        backups.mkdir()
        context_zip = backups / "2026-1-2_3-4-5.zip"
        context_zip.write_bytes(b"z" * 12)
        context_any = backups / "任意名称的快照.zip"
        context_any.write_bytes(b"q" * 33)
        (backups / "backups.json").write_text("{}", encoding="utf-8")

        folder = root / "config" / "backup-one"
        (folder / "level").mkdir(parents=True)
        (folder / "a.bin").write_bytes(b"1234")
        (folder / "level" / "b.bin").write_bytes(b"123456")
        (folder / "inner.zip").write_bytes(b"z" * 99)
        (root / "config" / "backup-empty").mkdir()
        saves = root / "saves" / "世界"
        saves.mkdir(parents=True)
        dated = saves / "世界_2025-05-06_17-01-02.ZIP"
        dated.write_bytes(b"d" * 20)
        (saves / "说明.txt").write_bytes(b"not a backup")
        downloads = root / "downloads"
        downloads.mkdir()
        named = downloads / "old-backup.7z"
        named.write_bytes(b"7" * 7)
        (downloads / "普通整合包.zip").write_bytes(b"n" * 5)
        (downloads / "disguised.zip.txt").write_bytes(b"not a backup")
        for excluded in ("mods", "resourcepacks", "shaderpacks", "logs", ".git"):
            directory = root / excluded
            directory.mkdir()
            (directory / "backup-inside-excluded.zip").write_bytes(b"x" * 4)

        events: list[str] = []
        progress: list[int] = []
        result = BackupScanner().scan(
            [str(root)],
            on_candidate=lambda item: events.append(item.path),
            on_issue=lambda issue: events.append("issue:" + issue.path),
            on_progress=progress.append,
        )

        self.assertFalse(result.cancelled)
        self.assertEqual(result.roots, (os.path.normpath(str(root)),))
        by_name = {item.name: item for item in result.candidates}
        self.assertEqual(
            set(by_name),
            {
                "backup-one",
                "backup-empty",
                "2026-1-2_3-4-5.zip",
                "任意名称的快照.zip",
                "世界_2025-05-06_17-01-02.ZIP",
                "old-backup.7z",
            },
        )
        self.assertFalse(any(os.path.normcase(item.path) == os.path.normcase(str(root)) for item in result.candidates))
        self.assertNotIn("inner.zip", by_name)
        self.assertNotIn("backups", by_name)
        self.assertNotIn("backup-inside-excluded.zip", by_name)
        self.assertNotIn("普通整合包.zip", by_name)
        self.assertEqual(len(result.candidates), 6)
        self.assertEqual(result.issues, [])
        self.assertEqual(set(events), {item.path for item in result.candidates})

        whole = by_name["backup-one"]
        self.assertEqual(whole.kind, ItemKind.FOLDER)
        self.assertEqual(whole.size_bytes, 4 + 6 + 99)
        self.assertTrue(whole.size_complete)
        self.assertFalse(whole.contains_links)
        self.assertIsNotNone(whole.created_at)
        self.assertIsNotNone(whole.modified_at)
        self.assertIn("backup-*", whole.matched_rule)
        self.assertIsNotNone(whole.file_id)

        empty = by_name["backup-empty"]
        self.assertEqual(empty.size_bytes, 0)
        self.assertTrue(empty.size_complete)
        self.assertEqual(empty.kind, ItemKind.FOLDER)

        self.assertEqual(by_name["2026-1-2_3-4-5.zip"].kind, ItemKind.ZIP)
        self.assertEqual(by_name["2026-1-2_3-4-5.zip"].size_bytes, 12)
        self.assertEqual(by_name["2026-1-2_3-4-5.zip"].path, str(context_zip))
        self.assertIn("位于备份目录 'backups' 内", by_name["2026-1-2_3-4-5.zip"].matched_rule)
        self.assertIn("位于备份目录 'backups' 内", by_name["任意名称的快照.zip"].matched_rule)
        self.assertEqual(by_name["任意名称的快照.zip"].size_bytes, 33)
        self.assertEqual(by_name["任意名称的快照.zip"].path, str(context_any))
        self.assertEqual(by_name["世界_2025-05-06_17-01-02.ZIP"].kind, ItemKind.ZIP)
        self.assertIn("日期/时间命名", by_name["世界_2025-05-06_17-01-02.ZIP"].matched_rule)
        self.assertEqual(by_name["old-backup.7z"].kind, ItemKind.SEVEN_ZIP)
        self.assertIn("*backup*", by_name["old-backup.7z"].matched_rule)
        for item in result.candidates:
            self.assertNotEqual(os.path.normcase(item.path), os.path.normcase(str(root)))
            self.assertTrue(
                os.path.normcase(item.path).startswith(os.path.normcase(str(root)) + os.sep)
            )
        self.assertGreater(result.scanned_entries, 0)
        self.assertEqual(progress[-1], result.scanned_entries)

    def test_custom_rules_are_used_for_matching(self) -> None:
        root = self.workdir / "custom"
        root.mkdir()
        (root / "快照-星期一").mkdir()
        (root / "backups").mkdir()
        (root / "world-backup.rar").write_bytes(b"r" * 3)
        (root / "ignored.zip").write_bytes(b"z" * 4)
        scanner = BackupScanner(BackupRules(("快照-*",), (".rar",)))
        result = scanner.scan([str(root)])
        self.assertEqual({item.name for item in result.candidates}, {"快照-星期一", "world-backup.rar"})
        archive = next(item for item in result.candidates if item.name == "world-backup.rar")
        self.assertEqual(archive.kind, ItemKind.ARCHIVE)

    def test_unreadable_and_vanished_paths_are_reported_without_stopping(self) -> None:
        root = self.workdir / "root"
        good = root / "good"
        good.mkdir(parents=True)
        good_archive = good / "完整 备份.zip"
        good_archive.write_bytes(b"ok")
        forbidden = root / "forbidden"
        (forbidden / "backup-hidden").mkdir(parents=True)
        (forbidden / "backup-hidden" / "secret.bin").write_bytes(b"x" * 50)

        backup_folder = root / "backup-one"
        blocked = backup_folder / "blocked"
        blocked.mkdir(parents=True)
        (backup_folder / "readable.bin").write_bytes(b"12345")
        (blocked / "unreadable.bin").write_bytes(b"x" * 100)
        vanished = root / "vanishing-backup.zip"
        vanished.write_bytes(b"gone")

        def key(path: str | os.PathLike[str]) -> str:
            return os.path.normcase(os.path.abspath(os.fspath(path)))

        def guarded_scandir(path: str):
            if key(path) in {key(forbidden), key(blocked)}:
                raise PermissionError(13, "Access is denied", path)
            return os.scandir(path)

        def guarded_lstat(path: str):
            if key(path) == key(vanished):
                raise FileNotFoundError(2, "The system cannot find the file specified", path)
            return os.lstat(path)

        callback_issues = []
        result = BackupScanner(
            scandir_func=guarded_scandir, lstat_func=guarded_lstat
        ).scan([str(root / "missing-root"), str(root)], on_issue=callback_issues.append)

        self.assertFalse(result.cancelled)
        by_name = {item.name: item for item in result.candidates}
        self.assertIn("完整 备份.zip", by_name)
        self.assertIn("backup-one", by_name)
        self.assertNotIn("vanishing-backup.zip", by_name)
        self.assertNotIn("backup-hidden", by_name)
        # 权限不足的备份子目录不会阻止扫描，但该候选的大小只能报告为“至少 5 字节”。
        folder = by_name["backup-one"]
        self.assertEqual(folder.size_bytes, 5)
        self.assertFalse(folder.size_complete)
        # 根目录和不可读路径都报告；其余路径继续被扫描。
        issues_by_code = {(issue.code, os.path.basename(issue.path)) for issue in result.issues}
        self.assertIn(("root_not_found", "missing-root"), issues_by_code)
        self.assertIn(("permission_denied", "forbidden"), issues_by_code)
        self.assertIn(("permission_denied", "blocked"), issues_by_code)
        self.assertIn(("not_found", "vanishing-backup.zip"), issues_by_code)
        self.assertEqual(result.issues, callback_issues)
        for path in (good_archive, vanished):
            self.assertTrue(path.exists())

    def test_links_and_junctions_are_neither_followed_nor_counted(self) -> None:
        root = self.workdir / "root"
        root.mkdir()
        outside = self.workdir / "outside target"
        (outside / "backup-outside").mkdir(parents=True)
        (outside / "backup-outside" / "huge.bin").write_bytes(b"x" * 5000)
        external_bulk = self.workdir / "外部数据"
        external_bulk.mkdir()
        (external_bulk / "huge.bin").write_bytes(b"y" * 9000)

        folder = root / "backup-linked"
        folder.mkdir()
        (folder / "own.bin").write_bytes(b"12345")
        escape = folder / "escape"
        create_junction(escape, external_bulk)
        self.addCleanup(remove_junction, escape)
        outside_link = root / "link-to-outside"
        create_junction(outside_link, outside)
        self.addCleanup(remove_junction, outside_link)

        result = BackupScanner().scan([str(root)])
        self.assertFalse(result.cancelled)
        self.assertEqual([item.name for item in result.candidates], ["backup-linked"])
        candidate = result.candidates[0]
        self.assertEqual(candidate.size_bytes, 5)
        self.assertTrue(candidate.size_complete)
        self.assertTrue(candidate.contains_links)
        self.assertEqual(
            {(issue.code, os.path.normcase(issue.path)) for issue in result.issues},
            {
                ("skipped_link", os.path.normcase(str(escape))),
                ("skipped_link", os.path.normcase(str(outside_link))),
            },
        )
        # 联接目标没有被改动或删除。
        self.assertEqual((external_bulk / "huge.bin").stat().st_size, 9000)
        self.assertEqual((outside / "backup-outside" / "huge.bin").stat().st_size, 5000)

    def test_missing_time_is_kept_unknown(self) -> None:
        root = self.workdir / "root"
        root.mkdir()
        (root / "fresh-backup.zip").write_bytes(b"z")
        with patch("mc_backup_cleaner.scanner._creation_timestamp", return_value=None):
            result = BackupScanner().scan([str(root)])
        self.assertEqual(len(result.candidates), 1)
        self.assertIsNone(result.candidates[0].created_at)

    def test_pre_cancelled_scan_reads_no_candidates(self) -> None:
        root = self.workdir / "root"
        root.mkdir()
        (root / "backup-one.zip").write_bytes(b"z")
        event = threading.Event()
        event.set()
        result = BackupScanner().scan([str(root)], event)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.candidates, [])
        self.assertTrue((root / "backup-one.zip").exists())

    def test_cancel_after_first_candidate_keeps_partial_result(self) -> None:
        root = self.workdir / "root"
        root.mkdir()
        for index in range(8):
            (root / f"backup-{index}.zip").write_bytes(b"z" * index)
        event = threading.Event()
        seen: list[str] = []

        def on_candidate(item) -> None:
            seen.append(item.path)
            event.set()

        result = BackupScanner().scan([str(root)], event, on_candidate=on_candidate)
        self.assertTrue(result.cancelled)
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(seen, [result.candidates[0].path])
        self.assertEqual(len(list(root.glob("*.zip"))), 8)

    def test_cancel_during_folder_size_measurement_returns_promptly(self) -> None:
        root = self.workdir / "root"
        folder = root / "backup-big"
        folder.mkdir(parents=True)
        for index in range(20):
            (folder / f"part-{index}.bin").write_bytes(b"x" * 10)
        event = threading.Event()
        inside_calls = 0
        folder_key = os.path.normcase(str(folder))

        def cancelling_lstat(path: str):
            nonlocal inside_calls
            if os.path.normcase(path).startswith(folder_key + os.sep):
                inside_calls += 1
                if inside_calls >= 3:
                    event.set()
            return os.lstat(path)

        result = BackupScanner(lstat_func=cancelling_lstat).scan([str(root)], event)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.candidates, [])
        self.assertLess(inside_calls, 20)
        self.assertEqual(len(list(folder.glob("*.bin"))), 20)


if __name__ == "__main__":
    unittest.main()
