from __future__ import annotations

import shutil
import unittest
import uuid
import zipfile
from pathlib import Path

from mc_backup_cleaner.scanner import BackupScanner
from scripts.create_demo_data import (
    CHAIN_RELATIVE,
    DEMO_ROOT,
    EXPECTED_CANDIDATE_RELATIVE_PATHS,
    FTB_DIRECTORY_RELATIVE,
    PROJECT_ROOT,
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
        self.assertEqual(scan_root, target.resolve() / ".minecraft")
        self.assertEqual(scan_root.name, ".minecraft")
        self.assertTrue((target / "演示数据说明.txt").is_file())
        self.assertFalse((target / "演示数据说明.txt").is_relative_to(scan_root))

        scan = BackupScanner().scan([str(scan_root)])
        self.assertFalse(scan.cancelled)
        self.assertEqual(scan.issues, [])
        by_rel = {
            Path(item.path).relative_to(scan_root).as_posix(): item
            for item in scan.candidates
        }
        self.assertEqual(set(by_rel), set(EXPECTED_CANDIDATE_RELATIVE_PATHS))
        self.assertEqual(len(scan.candidates), 12)
        # 已知容器本身、Bkups 回收区、普通模组/资源包/下载包都不能被列为候选。
        self.assertNotIn("backups", by_rel)
        self.assertNotIn("simplebackups", by_rel)
        self.assertNotIn("bkups", by_rel)
        self.assertNotIn("backup", by_rel)
        names = {item.name for item in scan.candidates}
        for ignored_name in (
            "deleted-backup.zip",
            "普通模组包.zip",
            "一个模组的备份功能.zip",
            "World_2026-12-06_12-00-00.zip",
            "普通整合包.zip",
            "普通版本文件.zip",
            "full.zip",
            "child-0001.zip",
            "backups.json",
            "metadata.json",
        ):
            self.assertNotIn(ignored_name, names)

        first_item = by_rel["backups/2026-12-19_19-00-00.zip"]
        self.assertIn("位于备份目录 'backups' 内", first_item.matched_rule)
        zip_path = scan_root / "backups" / "2026-12-19_19-00-00.zip"
        self.assertTrue(zipfile.is_zipfile(zip_path))
        with zipfile.ZipFile(zip_path) as archive:
            self.assertIn("假世界/level-name.txt", archive.namelist())
            self.assertIn("假备份演示文件", archive.read("假世界/level-name.txt").decode("utf-8"))
        self.assertEqual(first_item.size_bytes, zip_path.stat().st_size)

        ftb_folder = by_rel[FTB_DIRECTORY_RELATIVE]
        self.assertEqual(ftb_folder.kind.value, "folder")
        self.assertEqual(ftb_folder.size_bytes, 4096)
        self.assertTrue(ftb_folder.size_complete)
        self.assertFalse(ftb_folder.contains_links)
        self.assertIn("日期/时间命名目录", ftb_folder.matched_rule)

        chain = by_rel[CHAIN_RELATIVE]
        chain_folder = scan_root / CHAIN_RELATIVE
        self.assertEqual(chain.kind.value, "folder")
        self.assertEqual(
            chain.size_bytes,
            sum(path.stat().st_size for path in chain_folder.rglob("*") if path.is_file()),
        )
        self.assertIn("整组", chain.matched_rule)
        self.assertNotIn("simplebackups/新世界/2026-12-11_08-00-00/full.zip", by_rel)
        self.assertEqual(
            by_rel["saves/假世界/世界_2026-12-07_12-00-00.zip"].matched_rule,
            "文件名符合日期/时间命名（按名称）",
        )
        self.assertIn("*backup*", by_rel["downloads/old-backup.7z"].matched_rule)
        version_backup = by_rel["versions/1.20.1FORGE/backups/2026-12-09_18-30-00.zip"]
        self.assertEqual(version_backup.size_bytes, 10 * 1024)
        self.assertEqual(version_backup.modpack, "1.20.1FORGE")
        self.assertEqual(version_backup.matched_rule, "位于备份目录 'backups' 内（按位置）")
        self.assertNotIn("1.20.1FORGE.jar", names)
        self.assertIsNone(by_rel["backups/2026-12-19_19-00-00.zip"].modpack)
        self.assertEqual(
            by_rel["backup/假世界/2026.12.08_21-20-00#手动备份.tar.gz"].kind.value,
            "archive",
        )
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
