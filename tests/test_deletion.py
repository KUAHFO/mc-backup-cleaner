from __future__ import annotations

import os
import threading
import unittest
from dataclasses import replace
from pathlib import Path

from mc_backup_cleaner.deletion import (
    DeleteRejected,
    DeletionOutcome,
    DeletionResult,
    OutcomeStatus,
    build_delete_plan,
    move_to_recycle_bin,
)
from mc_backup_cleaner.models import ItemKind, ScanResult
from mc_backup_cleaner.scanner import BackupScanner

from tests.support import (
    cleanup_test_dir,
    create_junction,
    FailingFakeBackend,
    FakeRecycleBackend,
    make_test_dir,
    remove_junction,
)


class DeletionPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = make_test_dir("delete-plan-")
        self.addCleanup(cleanup_test_dir, self.workdir)
        self.root = self.workdir / "扫描根 目录"
        self.root.mkdir()
        (self.root / "backup-old").mkdir()
        (self.root / "backup-old" / "level.dat").write_bytes(b"a" * 100)
        self.zip_path = self.root / "世界 备份.ZIP"
        self.zip_path.write_bytes(b"z" * 40)
        self.seven_path = self.root / "older-backup.7z"
        self.seven_path.write_bytes(b"7" * 30)
        (self.root / "not-a-candidate.txt").write_bytes(b"x")
        self.scan = BackupScanner().scan([str(self.root)])
        self.assertFalse(self.scan.cancelled)
        self.assertEqual(len(self.scan.candidates), 3)
        self.by_name = {item.name: item for item in self.scan.candidates}

    def test_plan_contains_only_checked_scanned_candidates_and_exact_total(self) -> None:
        selected = self.by_name["世界 备份.ZIP"]
        plan = build_delete_plan(self.scan, [selected.path])
        self.assertEqual(plan.count, 1)
        self.assertEqual(plan.candidates, (selected,))
        self.assertEqual(plan.total_bytes, 40)
        self.assertEqual(plan.roots, (os.path.normpath(str(self.root)),))
        # 仅生成计划：未选与已选项都还在原处。
        self.assertTrue(self.zip_path.exists())
        self.assertTrue(self.seven_path.exists())

    def test_empty_unknown_incomplete_and_cancelled_scans_are_rejected(self) -> None:
        with self.assertRaises(DeleteRejected) as caught:
            build_delete_plan(self.scan, [])
        self.assertIn("至少一项", str(caught.exception))
        with self.assertRaises(DeleteRejected) as caught:
            build_delete_plan(self.scan, [self.zip_path, str(self.workdir / "未扫描.zip")])
        self.assertIn("不在当前扫描结果中", str(caught.exception))
        self.assertIn("未扫描.zip", str(caught.exception))
        with self.assertRaises(DeleteRejected):
            build_delete_plan(replace(self.scan, cancelled=True), [self.zip_path])
        with self.assertRaises(DeleteRejected):
            build_delete_plan(replace(self.scan, completed=False), [self.zip_path])
        with self.assertRaises(DeleteRejected):
            build_delete_plan(None, [self.zip_path])

    def test_incomplete_or_link_containing_items_are_rejected(self) -> None:
        original = self.by_name["backup-old"]
        for changes, phrase in (
            ({"size_complete": False}, "大小不完整"),
            ({"contains_links": True}, "包含符号链接"),
            ({"file_id": None}, "缺少完整"),
        ):
            with self.subTest(changes=changes):
                bad = replace(original, **changes)
                scan = replace(self.scan, candidates=[bad])
                with self.assertRaises(DeleteRejected) as caught:
                    build_delete_plan(scan, [bad.path])
                self.assertIn(phrase, str(caught.exception))

    def test_protected_outside_root_and_root_itself_are_rejected_even_for_tampered_models(self) -> None:
        original = self.by_name["世界 备份.ZIP"]
        cases = [
            (
                replace(original, path=r"C:\Windows\Temp\backup.zip", name="backup.zip"),
                "受保护",
            ),
            (
                replace(original, path=str(self.workdir / "other" / "backup.zip"), name="backup.zip"),
                "不在扫描根目录",
            ),
            (
                replace(self.by_name["backup-old"], path=str(self.root), name=self.root.name),
                "根目录本身",
            ),
            (
                replace(original, root=str(self.workdir / "未曾扫描")),
                "所属扫描根目录",
            ),
            (
                replace(original, name="别名.zip"),
                "名称与路径不一致",
            ),
        ]
        for bad, phrase in cases:
            with self.subTest(phrase=phrase, path=bad.path):
                scan = replace(self.scan, candidates=[bad])
                with self.assertRaises(DeleteRejected) as caught:
                    build_delete_plan(scan, [bad.path])
                self.assertIn(phrase, str(caught.exception))


class DeletionServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = make_test_dir("delete-service-")
        self.addCleanup(cleanup_test_dir, self.workdir)
        self.root = self.workdir / "root"
        self.root.mkdir()
        self.archive = self.root / "世界 备份.ZIP"
        self.archive.write_bytes(b"Z" * 123)
        self.folder = self.root / "backup-folder"
        (self.folder / "嵌套 目录").mkdir(parents=True)
        (self.folder / "level.dat").write_bytes(b"L" * 77)
        (self.folder / "嵌套 目录" / "region.bin").write_bytes(b"R" * 15)
        self.other = self.root / "unselected-backup.7z"
        self.other.write_bytes(b"O" * 9)
        self.scan = BackupScanner().scan([str(self.root)])
        self.assertEqual(len(self.scan.candidates), 3)
        self.by_name = {item.name: item for item in self.scan.candidates}
        self.trash = self.workdir / "假回收站"

    def test_only_selected_items_move_and_unselected_files_remain_untouched(self) -> None:
        selected = [self.archive, self.folder]
        plan = build_delete_plan(self.scan, [str(path) for path in selected])
        backend = FakeRecycleBackend(self.trash)
        seen: list[DeletionOutcome] = []
        result = move_to_recycle_bin(plan, backend=backend, on_outcome=seen.append)
        self.assertEqual(result.moved_count, 2)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.not_attempted_count, 0)
        self.assertFalse(result.cancelled)
        self.assertEqual(seen, result.outcomes)
        self.assertEqual(set(backend.calls), {str(self.archive), str(self.folder)})
        self.assertEqual(len(backend.moved), 2)
        self.assertFalse(self.archive.exists())
        self.assertFalse(self.folder.exists())
        self.assertTrue(self.other.exists())
        self.assertEqual(self.other.read_bytes(), b"O" * 9)
        # 假后端只是移动到另一个测试目录，因此可以核对内容完整。
        recycled_paths = {Path(outcome.candidate.path).name: Path(outcome.recycle_path) for outcome in result.outcomes}
        self.assertEqual((recycled_paths[self.archive.name]).read_bytes(), b"Z" * 123)
        self.assertEqual(
            (recycled_paths[self.folder.name] / "嵌套 目录" / "region.bin").read_bytes(),
            b"R" * 15,
        )
        self.assertTrue(all(outcome.status is OutcomeStatus.MOVED for outcome in result.outcomes))

    def test_backend_failure_is_reported_and_later_selected_items_continue(self) -> None:
        selected = [self.archive, self.folder]
        plan = build_delete_plan(self.scan, [str(path) for path in selected])
        backend = FailingFakeBackend(self.trash, plan.candidates[0].path)
        result = move_to_recycle_bin(plan, backend=backend)
        self.assertEqual(result.moved_count, 1)
        self.assertEqual(result.failed_count, 1)
        self.assertEqual(backend.calls, [item.path for item in plan.candidates])
        failed, moved = result.outcomes
        self.assertEqual(failed.status, OutcomeStatus.FAILED)
        self.assertIn("模拟回收站拒绝", failed.detail)
        self.assertTrue(Path(failed.candidate.path).exists())
        self.assertFalse(Path(moved.candidate.path).exists())
        self.assertEqual(moved.status, OutcomeStatus.MOVED)

    def test_cancel_before_start_never_calls_backend(self) -> None:
        plan = build_delete_plan(self.scan, [str(self.archive), str(self.folder)])
        backend = FakeRecycleBackend(self.trash)
        event = threading.Event()
        event.set()
        result = move_to_recycle_bin(plan, backend=backend, cancel_event=event)
        self.assertTrue(result.cancelled)
        self.assertEqual(backend.calls, [])
        self.assertEqual(result.moved_count, 0)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.not_attempted_count, 2)
        self.assertTrue(all(outcome.status is OutcomeStatus.NOT_ATTEMPTED for outcome in result.outcomes))
        self.assertTrue(self.archive.exists())
        self.assertTrue(self.folder.exists())

    def test_cancel_between_items_finishes_current_move_and_leaves_rest(self) -> None:
        plan = build_delete_plan(self.scan, [str(self.archive), str(self.folder), str(self.other)])
        event = threading.Event()

        def cancel_after_first(_path: str, _backend) -> None:
            event.set()

        backend = FakeRecycleBackend(self.trash, on_move=cancel_after_first)
        result = move_to_recycle_bin(plan, backend=backend, cancel_event=event)
        self.assertTrue(result.cancelled)
        first_path = plan.candidates[0].path
        # 当前正在移动的一项由 Windows/后端完成；尚未开始的项不触碰。
        self.assertEqual(backend.calls, [first_path])
        self.assertEqual(
            [outcome.status for outcome in result.outcomes],
            [OutcomeStatus.MOVED, OutcomeStatus.NOT_ATTEMPTED, OutcomeStatus.NOT_ATTEMPTED],
        )
        self.assertFalse(Path(first_path).exists())
        for outcome in result.outcomes[1:]:
            self.assertTrue(Path(outcome.candidate.path).exists())
        self.assertIn("已取消", result.outcomes[1].detail)

    def test_changed_vanished_or_replaced_items_fail_preflight_without_backend_call(self) -> None:
        # 1) 归档在扫描后增长。
        scan = BackupScanner().scan([str(self.root)])
        fresh_zip = next(item for item in scan.candidates if item.name == self.archive.name)
        plan = build_delete_plan(scan, [fresh_zip.path])
        self.archive.write_bytes(b"Z" * 150)
        backend = FakeRecycleBackend(self.trash)
        outcome = move_to_recycle_bin(plan, backend=backend).outcomes[0]
        self.assertEqual(outcome.status, OutcomeStatus.FAILED)
        self.assertTrue("修改时间" in outcome.detail or "大小" in outcome.detail)
        self.assertIn("重新扫描", outcome.detail)
        self.assertEqual(backend.calls, [])
        # 恢复测试夹具，避免影响后面的子场景。
        self.archive.write_bytes(b"Z" * 123)

        # 2) 归档被另一个文件替换，即使大小和修改时间一致也不是同一文件。
        scan = BackupScanner().scan([str(self.root)])
        fresh_zip = next(item for item in scan.candidates if item.name == self.archive.name)
        plan = build_delete_plan(scan, [fresh_zip.path])
        original_stat = self.archive.stat()
        replacement = self.workdir / "replacement.tmp"
        replacement.write_bytes(b"Y" * 123)
        os.utime(replacement, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        os.replace(replacement, self.archive)
        backend = FakeRecycleBackend(self.trash)
        result = move_to_recycle_bin(plan, backend=backend)
        self.assertEqual(result.outcomes[0].status, OutcomeStatus.FAILED)
        self.assertIn("身份", result.outcomes[0].detail)
        self.assertEqual(backend.calls, [])

        # 3) 文件夹扫描后被加入新文件；即使重置文件夹 mtime，重新汇总仍会发现大小变化。
        scan = BackupScanner().scan([str(self.root)])
        fresh_folder = next(item for item in scan.candidates if item.name == self.folder.name)
        plan = build_delete_plan(scan, [fresh_folder.path])
        (self.folder / "后来添加.bin").write_bytes(b"N" * 4)
        assert fresh_folder.modified_at is not None
        os.utime(self.folder, (fresh_folder.modified_at, fresh_folder.modified_at))
        backend = FakeRecycleBackend(self.trash)
        result = move_to_recycle_bin(plan, backend=backend)
        self.assertEqual(result.outcomes[0].status, OutcomeStatus.FAILED)
        self.assertIn("大小", result.outcomes[0].detail)
        self.assertIn("重新扫描", result.outcomes[0].detail)
        self.assertEqual(backend.calls, [])
        self.assertTrue(self.folder.exists())

    def test_new_junction_inside_folder_after_scan_blocks_move(self) -> None:
        scan = BackupScanner().scan([str(self.root)])
        fresh = next(item for item in scan.candidates if item.name == self.folder.name)
        plan = build_delete_plan(scan, [fresh.path])
        external = self.workdir / "外部目标"
        external.mkdir()
        (external / "should-not-move.txt").write_bytes(b"x" * 50)
        link = self.folder / "新出现的联接"
        create_junction(link, external)
        self.addCleanup(remove_junction, link)
        assert fresh.modified_at is not None
        os.utime(self.folder, (fresh.modified_at, fresh.modified_at))
        backend = FakeRecycleBackend(self.trash)
        result = move_to_recycle_bin(plan, backend=backend)
        self.assertEqual(result.outcomes[0].status, OutcomeStatus.FAILED)
        self.assertTrue(
            "重解析" in result.outcomes[0].detail or "符号链接" in result.outcomes[0].detail,
            result.outcomes[0].detail,
        )
        self.assertEqual(backend.calls, [])
        self.assertTrue((external / "should-not-move.txt").exists())
        self.assertTrue(self.folder.exists())

    def test_vanished_item_after_scan_fails_without_backend_call(self) -> None:
        plan = build_delete_plan(self.scan, [self.by_name[self.archive.name].path])
        self.archive.unlink()
        backend = FakeRecycleBackend(self.trash)
        result = move_to_recycle_bin(plan, backend=backend)
        self.assertEqual(result.outcomes[0].status, OutcomeStatus.FAILED)
        self.assertEqual(backend.calls, [])
        self.assertTrue("不存在" in result.outcomes[0].detail or "消失" in result.outcomes[0].detail)


if __name__ == "__main__":
    unittest.main()
