from __future__ import annotations

import shutil
import unittest
import uuid
import zipfile
from pathlib import Path

from mc_backup_cleaner.scanner import BackupScanner
from scripts.create_demo_data import (
    DEMO_ROOT,
    PROJECT_ROOT,
    REQUIRED_SCAN_NAMES,
    create_demo_data,
)


class DemoDataTests(unittest.TestCase):
    def _new_demo_target(self) -> Path:
        DEMO_ROOT.mkdir(exist_ok=True)
        target = DEMO_ROOT / f"test-{uuid.uuid4().hex[:10]}"
        self.addCleanup(self._cleanup, target)
        return target

    def _cleanup(self, target: Path) -> None:
        resolved = target.resolve()
        root = DEMO_ROOT.resolve()
        if root not in resolved.parents:
            raise RuntimeError(f"拒绝清理 demo-data 之外的位置：{resolved}")
        if resolved.exists():
            shutil.rmtree(resolved)
        try:
            DEMO_ROOT.rmdir()
        except OSError:
            pass

    def test_generated_fake_data_is_recognized_with_expected_sizes_and_ignored_items(self) -> None:
        target = self._new_demo_target()
        scan_root = create_demo_data(target)
        self.assertEqual(scan_root, target.resolve() / "我的整合包")
        self.assertTrue((target / "演示数据说明.txt").is_file())
        self.assertFalse((target / "演示数据说明.txt").is_relative_to(scan_root))

        scan = BackupScanner().scan([str(scan_root)])
        self.assertFalse(scan.cancelled)
        self.assertEqual(scan.issues, [])
        by_name = {item.name: item for item in scan.candidates}
        self.assertEqual(set(by_name), REQUIRED_SCAN_NAMES)
        self.assertNotIn("内部旧快照.zip", by_name)
        self.assertNotIn("普通模组.jar", by_name)

        folder = by_name["backups"]
        self.assertEqual(folder.size_bytes, 4096 + 48 * 1024 + 8192)
        self.assertTrue(folder.size_complete)
        self.assertFalse(folder.contains_links)
        self.assertEqual(by_name["备份 空目录"].size_bytes, 0)
        self.assertEqual(by_name["backup-2026-01-01"].size_bytes, 1536)
        self.assertEqual(by_name["旧版 整合包.7z"].size_bytes, 12 * 1024)
        zip_path = scan_root / "mods" / "整合包 稳定版.ZIP"
        self.assertTrue(zipfile.is_zipfile(zip_path))
        with zipfile.ZipFile(zip_path) as archive:
            self.assertIn("manifest.txt", archive.namelist())
            self.assertIn("假整合包演示文件", archive.read("manifest.txt").decode("utf-8"))
        self.assertEqual(by_name["整合包 稳定版.ZIP"].size_bytes, zip_path.stat().st_size)
        for item in scan.candidates:
            self.assertTrue(Path(item.path).exists())
            self.assertTrue(Path(item.path).is_relative_to(scan_root))

    def test_nonempty_target_is_never_overwritten(self) -> None:
        target = self._new_demo_target()
        create_demo_data(target)
        sentinel = target / "后加文件.txt"
        sentinel.write_text("保留我", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            create_demo_data(target)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "保留我")

    def test_targets_outside_workspace_demo_data_are_rejected_before_creation(self) -> None:
        forbidden = [
            PROJECT_ROOT / f"非演示目录-{uuid.uuid4().hex[:8]}",
            PROJECT_ROOT.parent / f"mc-backup-cleaner-禁止写入-{uuid.uuid4().hex[:8]}",
        ]
        for target in forbidden:
            with self.subTest(target=target):
                with self.assertRaises(ValueError):
                    create_demo_data(target)
                self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()

