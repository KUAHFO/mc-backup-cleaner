from __future__ import annotations

import os
import unittest
from pathlib import Path

from mc_backup_cleaner.models import ItemKind
from mc_backup_cleaner.rules import BackupRules
from mc_backup_cleaner.scanner import BackupScanner, modpack_from_path

from tests.support import cleanup_test_dir, make_test_dir


def _write(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


class StrictMinecraftRuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = make_test_dir("strict-")
        self.addCleanup(cleanup_test_dir, self.workdir)
        self.root = self.workdir / ".minecraft"
        self.root.mkdir()

    def test_default_skips_excluded_trees_without_descending_and_rejects_ordinary_zips(self) -> None:
        excluded = {
            "mods": "普通模组.zip",
            "resourcepacks": "好看的资源包.zip",
            "shaderpacks": "光影.zip",
            "datapacks": "数据包.zip",
            "libraries": "library.jar.zip",
            "assets": "asset.zip",
            "screenshots": "shot.zip",
            "logs": "log.zip",
            "crash-reports": "crash.zip",
            "cache": "cache.zip",
            ".cache": "dotcache.zip",
            ".git": "object.zip",
        }
        excluded_paths: list[Path] = []
        for directory, filename in excluded.items():
            target = self.root / directory / filename
            _write(target, 3)
            excluded_paths.append(self.root / directory)
        # 普通下载目录不是保留目录：只有名字含备份词或日期的归档才入选。
        ordinary = _write(self.root / "downloads" / "普通整合包.zip", 5)
        dated = _write(self.root / "downloads" / "World_2025-05-06_17-01-02.zip", 7)
        _write(self.root / "mods-backup-notes.zip", 9)
        visited_excluded: list[str] = []
        prefixes = tuple(os.path.normcase(str(path)) + os.sep for path in excluded_paths)

        def tracking_lstat(path: str):
            folded = os.path.normcase(path)
            if any(folded.startswith(prefix) for prefix in prefixes):
                visited_excluded.append(path)
            return os.lstat(path)

        result = BackupScanner(lstat_func=tracking_lstat).scan([str(self.root)])
        self.assertFalse(result.cancelled)
        self.assertEqual(result.issues, [])
        self.assertEqual(
            {Path(item.path).relative_to(self.root).as_posix() for item in result.candidates},
            {
                "downloads/World_2025-05-06_17-01-02.zip",
                "mods-backup-notes.zip",
            },
        )
        by_name = {item.name: item for item in result.candidates}
        self.assertEqual(by_name[dated.name].matched_rule, "文件名符合日期/时间命名（按名称）")
        self.assertEqual(by_name["mods-backup-notes.zip"].matched_rule, "文件名匹配备份规则 '*backup*'")
        self.assertNotIn(ordinary.name, by_name)
        # 只 lstat 了被排除目录的入口，没有进入任何被排除目录读取其子项。
        self.assertEqual(visited_excluded, [])

    def test_version_isolated_game_directory_backups_are_found(self) -> None:
        # 复现实际布局：.minecraft/versions/1.20.1FORGE/backups/2026-12-19_19-31-54.zip
        instance = self.root / "versions" / "1.20.1FORGE"
        backup = _write(
            instance / "backups" / "2026-12-19_19-31-54.zip",
            7 * 1024 * 1024,
        )
        # 同一版本实例里的其他位置也按正常的严格规则处理。
        _write(instance / "1.20.1FORGE.jar", 1024)
        _write(instance / "普通版本文件.zip", 5)
        _write(instance / "mods" / "普通模组.zip", 6)
        _write(instance / "mods" / "某模组备份功能.zip", 6)
        simple = _write(
            self.root / "versions" / "另一个实例" / "simplebackups" / "任意名称.zip",
            5,
        )
        named = _write(
            self.root / "versions" / "另一个实例" / "manual-backup.zip",
            4,
        )
        result = BackupScanner().scan([str(self.root)])
        self.assertFalse(result.cancelled)
        self.assertEqual(result.issues, [])
        by_path = {Path(item.path): item for item in result.candidates}
        self.assertEqual(set(by_path), {backup, simple, named})
        sample = by_path[backup]
        self.assertEqual(sample.kind, ItemKind.ZIP)
        self.assertEqual(sample.size_bytes, 7 * 1024 * 1024)
        self.assertEqual(sample.modpack, "1.20.1FORGE")
        self.assertEqual(sample.matched_rule, "位于备份目录 'backups' 内（按位置）")
        self.assertEqual(by_path[simple].modpack, "另一个实例")
        self.assertEqual(by_path[named].modpack, "另一个实例")
        self.assertEqual(
            by_path[simple].matched_rule,
            "位于 Simple Backups 目录 'simplebackups' 内（按位置）",
        )
        self.assertEqual(by_path[named].matched_rule, "文件名匹配备份规则 '*backup*'")
        # 直接选择版本实例目录或其 backups 目录作为根时，完整路径仍包含 versions/<名称>。
        for narrower_root in (instance, instance / "backups"):
            with self.subTest(narrower_root=narrower_root.name):
                narrow = BackupScanner().scan([str(narrower_root)])
                self.assertEqual([item.path for item in narrow.candidates], [str(backup)])
                self.assertEqual(narrow.candidates[0].modpack, "1.20.1FORGE")

    def test_modpack_attribution_only_uses_versions_child_directory_name(self) -> None:
        self.assertEqual(
            modpack_from_path(r"C:\Users\demo\AppData\Roaming\.minecraft\versions\1.20.1FORGE\backups\x.zip"),
            "1.20.1FORGE",
        )
        self.assertEqual(
            modpack_from_path(r"F:\假数据\versions\My Modpack 2026\backup\001.zip"),
            "My Modpack 2026",
        )
        self.assertEqual(
            modpack_from_path(r"F:\假数据\VERSIONS\另一个实例\simplebackups\x.zip"),
            "另一个实例",
        )
        self.assertIsNone(modpack_from_path(r"F:\假数据\.minecraft\backups\2026-12-19_19-31-54.zip"))
        self.assertIsNone(modpack_from_path(r"F:\假数据\myversions\foo\backups\x.zip"))
        self.assertIsNone(modpack_from_path(r"F:\假数据\versions\x.zip"))

    def test_include_all_archives_restores_broad_old_behavior_as_an_explicit_option(self) -> None:
        files = [
            _write(self.root / "mods" / "普通模组.zip", 11),
            _write(self.root / "resourcepacks" / "World_2025-05-06_17-01-02.zip", 12),
            _write(self.root / "downloads" / "普通整合包.7z", 13),
            _write(self.root / "libraries" / "some.tar.zst", 14),
            _write(self.root / "saves" / "world" / "anything.sbk", 15),
            _write(self.root / "logs" / "not-an-archive.txt", 16),
        ]
        result = BackupScanner(BackupRules(include_all_archives=True)).scan([str(self.root)])
        by_name = {item.name: item for item in result.candidates}
        self.assertEqual({item.name for item in result.candidates}, {path.name for path in files[:-1]})
        self.assertNotIn("not-an-archive.txt", by_name)
        self.assertEqual(by_name["普通模组.zip"].kind, ItemKind.ZIP)
        self.assertEqual(by_name["普通整合包.7z"].kind, ItemKind.SEVEN_ZIP)
        self.assertEqual(by_name["some.tar.zst"].kind, ItemKind.ARCHIVE)
        self.assertEqual(by_name["anything.sbk"].kind, ItemKind.ARCHIVE)
        for item in result.candidates:
            self.assertIn("列出所有归档文件", item.matched_rule)

    def test_research_backed_mod_default_layouts_produce_specific_candidates_and_reasons(self) -> None:
        # FTB Backups 2：通用 backups 根目录；默认 ZIP、可选 tar.zst 与 DIRECTORY。
        backups = self.root / "backups"
        ftb_zip = _write(backups / "2026-12-19_19-0-0.zip", 100)
        ftb_zst = _write(backups / "2026-12-19_19-0-0.tar.zst", 80)
        ftb_dir = backups / "2026-12-19_19-0-0"
        _write(ftb_dir / "level.dat", 17)
        _write(backups / "backups.json", 2)
        # AromaBackup 旧式 backups/<世界>/<年>/<月>/<日>/ 嵌套。
        aroma = _write(
            backups / "世界" / "2026" / "12" / "19" / "Backup--世界--2026-12-19--19-00.zip",
            21,
        )
        # Advanced Backups：backups 下的 zips / differential / incremental / snapshots。
        advanced_zip = _write(
            backups / "saves" / "zips" / "backup_2026-12-19_19-10-00.zip", 22
        )
        advanced_full = _write(
            backups / "saves" / "differential" / "backup_2026-12-19_19-00-00-full.zip", 23
        )
        advanced_partial = _write(
            backups / "saves" / "differential" / "backup_2026-12-19_20-00-00-partial.zip", 24
        )
        # Textile Backup：单数 backup/<世界名>/，默认点号日期，也支持 tar.gz。
        textile = self.root / "backup" / "世界"
        textile_zip = _write(textile / "2026.12.19_19-00-00.zip", 25)
        textile_tar = _write(textile / "2026.12.19_19-05-00#手动.tar.gz", 26)

        # Simple Backups：旧版布局是 simplebackups 下的普通 zip。
        simple_root = self.root / "simplebackups"
        simple_legacy = _write(
            simple_root / "老世界" / "老世界_2025-05-06_17-01-02.zip", 27
        )
        # 当前版本的 full + child 增量链：整个时间戳目录作为一项，不拆出子 zip。
        chain = simple_root / "新世界" / "2026-12-19_19-15-00"
        _write(chain / "full.zip", 100)
        _write(chain / "child-0001.zip", 40)
        _write(chain / "metadata.json", 12)

        # Bkups：只把 Manual / Auto / Exit 当备份；trash / replaced / extracted 跳过。
        bkups = self.root / "bkups"
        manual = _write(bkups / "Manual" / "Manual_世界_2026.zip", 31)
        auto = _write(bkups / "Auto" / "Auto_世界_2026.zip", 32)
        exit_backup = _write(bkups / "Exit" / "Exit_世界_2026.zip", 33)
        for directory, filename in (
            ("trash", "deleted-backup.zip"),
            ("replaced", "old-backup.zip"),
            ("extracted", "extracted-backup.zip"),
        ):
            _write(bkups / directory / filename, 34)

        result = BackupScanner().scan([str(self.root)])
        self.assertFalse(result.cancelled)
        self.assertEqual(result.issues, [])
        by_rel = {
            Path(item.path).relative_to(self.root).as_posix(): item
            for item in result.candidates
        }
        expected = {
            ftb_zip,
            ftb_zst,
            ftb_dir,
            aroma,
            advanced_zip,
            advanced_full,
            advanced_partial,
            textile_zip,
            textile_tar,
            simple_legacy,
            chain,
            manual,
            auto,
            exit_backup,
        }
        self.assertEqual(set(by_rel), {path.relative_to(self.root).as_posix() for path in expected})
        self.assertEqual(len(result.candidates), 14)

        def reason(path: Path) -> str:
            return by_rel[path.relative_to(self.root).as_posix()].matched_rule

        for path in (ftb_zip, ftb_zst, aroma, advanced_zip):
            with self.subTest(path=path.name):
                self.assertEqual(reason(path), "位于备份目录 'backups' 内（按位置）")
        for path in (advanced_full, advanced_partial):
            with self.subTest(path=path.name):
                self.assertIn("位于备份目录 'backups' 内（按位置）", reason(path))
                self.assertIn("可能依赖同组其他文件", reason(path))
        self.assertIn("日期/时间命名目录", reason(ftb_dir))
        self.assertEqual(by_rel[ftb_dir.relative_to(self.root).as_posix()].kind, ItemKind.FOLDER)
        self.assertEqual(by_rel[ftb_dir.relative_to(self.root).as_posix()].size_bytes, 17)
        self.assertIn("位于备份目录 'backup' 内", reason(textile_zip))
        self.assertIn("位于备份目录 'backup' 内", reason(textile_tar))
        self.assertEqual(reason(simple_legacy), "位于 Simple Backups 目录 'simplebackups' 内（按位置）")
        self.assertEqual(
            by_rel[ftb_zst.relative_to(self.root).as_posix()].kind, ItemKind.ARCHIVE
        )
        self.assertEqual(
            by_rel[textile_tar.relative_to(self.root).as_posix()].kind, ItemKind.ARCHIVE
        )
        chain_item = by_rel[chain.relative_to(self.root).as_posix()]
        self.assertEqual(chain_item.kind, ItemKind.FOLDER)
        self.assertIn("Simple Backups", chain_item.matched_rule)
        self.assertIn("整组", chain_item.matched_rule)
        self.assertEqual(chain_item.size_bytes, 100 + 40 + 12)
        self.assertNotIn("full.zip", {item.name for item in result.candidates})
        self.assertNotIn("child-0001.zip", {item.name for item in result.candidates})
        for path, kind in ((manual, "Manual"), (auto, "Auto"), (exit_backup, "Exit")):
            with self.subTest(path=path.name):
                self.assertEqual(
                    reason(path),
                    f"位于 Bkups 的 {kind} 备份目录内（按位置）；差分备份可能依赖同组其他文件",
                )
        names = {item.name for item in result.candidates}
        self.assertNotIn("deleted-backup.zip", names)
        self.assertNotIn("old-backup.zip", names)
        self.assertNotIn("extracted-backup.zip", names)
        self.assertNotIn("metadata.json", names)
        self.assertNotIn("backups.json", names)

    def test_empty_known_containers_are_not_listed_as_whole_backups(self) -> None:
        for directory in ("backups", "backup", "simplebackups", "备份"):
            (self.root / directory).mkdir()
        (self.root / "bkups" / "Manual").mkdir(parents=True)
        result = BackupScanner().scan([str(self.root)])
        self.assertEqual(result.candidates, [])
        self.assertEqual(result.issues, [])

    def test_selecting_backup_storage_directory_directly_still_lists_inner_backups(self) -> None:
        backups = self.root / "backups"
        first = _write(backups / "anything-one.zip", 4)
        second = _write(backups / "2026-12-19_19-00-00.zip", 5)
        result = BackupScanner().scan([str(backups)])
        self.assertEqual({item.path for item in result.candidates}, {str(first), str(second)})
        self.assertTrue(all("位于备份目录 'backups' 内" in item.matched_rule for item in result.candidates))

    def test_custom_container_exclusion_and_archive_name_rules_are_honored(self) -> None:
        rules = BackupRules(
            folder_patterns=("my-snap-*",),
            archive_extensions=(".zip",),
            archive_name_patterns=("*save*",),
            backup_container_names=("mybackups",),
            excluded_directory_names=("ignore-me",),
        )
        _write(self.root / "mybackups" / "arbitrary.zip", 3)
        _write(self.root / "ignore-me" / "my-save.zip", 4)
        _write(self.root / "keep" / "my-save.zip", 5)
        _write(self.root / "backups" / "arbitrary.zip", 6)  # 自定义列表替换了默认容器
        (self.root / "my-snap-1").mkdir()
        result = BackupScanner(rules).scan([str(self.root)])
        self.assertEqual(
            {item.name for item in result.candidates}, {"arbitrary.zip", "my-save.zip", "my-snap-1"}
        )
        first = next(item for item in result.candidates if item.name == "arbitrary.zip")
        self.assertEqual(first.matched_rule, "位于备份目录 'mybackups' 内（按位置）")
        second = next(item for item in result.candidates if item.name == "my-save.zip")
        self.assertEqual(second.matched_rule, "文件名匹配备份规则 '*save*'")
        third = next(item for item in result.candidates if item.name == "my-snap-1")
        self.assertIn("my-snap-*", third.matched_rule)


if __name__ == "__main__":
    unittest.main()
