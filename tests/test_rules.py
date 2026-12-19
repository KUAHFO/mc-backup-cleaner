from __future__ import annotations

import json
import unittest

from mc_backup_cleaner.models import ItemKind
from mc_backup_cleaner.rules import (
    DEFAULT_ARCHIVE_EXTENSIONS,
    DEFAULT_ARCHIVE_NAME_PATTERNS,
    DEFAULT_BACKUP_CONTAINER_NAMES,
    DEFAULT_EXCLUDED_DIRECTORY_NAMES,
    BackupRules,
    RuleError,
    is_timestamped_name,
    kind_for_extension,
    load_rules,
    normalize_archive_extension,
    rules_from_fields,
    rules_from_text,
    save_rules,
)

from tests.support import make_test_dir, cleanup_test_dir


class BackupRulesTests(unittest.TestCase):
    def test_known_backup_containers_are_not_single_folder_candidates(self) -> None:
        rules = BackupRules()
        for name, kind in (
            ("backup", "backups"),
            ("backups", "backups"),
            ("BACKUPS", "backups"),
            ("备份", "backups"),
            ("SimpleBackups", "simplebackups"),
            ("Bkups", "bkups"),
        ):
            with self.subTest(name=name):
                self.assertEqual(rules.container_kind(name), kind)
                self.assertIsNone(rules.match_folder(name))

    def test_generic_backup_named_folders_match_case_insensitively(self) -> None:
        rules = BackupRules()
        for name in (
            "backup-2026-01-01",
            "world_backups",
            "My Modpack-backups",
            "mc-backup",
            "备份 2026 年",
        ):
            with self.subTest(name=name):
                self.assertIsNotNone(rules.match_folder(name))
                self.assertIsNone(rules.container_kind(name))

    def test_ordinary_folders_are_not_candidates(self) -> None:
        rules = BackupRules()
        for name in ("saves", "mods", "config", "resourcepacks", "screenshots", "我的世界"):
            with self.subTest(name=name):
                self.assertIsNone(rules.match_folder(name))
                self.assertIsNone(rules.container_kind(name))

    def test_excluded_directory_names_are_case_insensitive_exact_names(self) -> None:
        rules = BackupRules()
        for name in ("mods", "MODS", "resourcepacks", "shaderpacks", "datapacks", "libraries", "assets", "screenshots", "logs", "crash-reports", ".git", "cache", ".cache"):
            with self.subTest(name=name):
                self.assertTrue(rules.is_excluded_directory(name))
        # versions 可能是版本隔离游戏目录的父目录，绝不能整棵跳过。
        for name in ("versions", "VERSIONS", "mods-backup", "maps", "myresourcepacks", "config", "saves", "backup-mods"):
            with self.subTest(name=name):
                self.assertFalse(rules.is_excluded_directory(name))

    def test_archive_extensions_are_case_insensitive_and_compound_extensions_win(self) -> None:
        rules = BackupRules()
        self.assertEqual(rules.match_archive("World 备份.ZIP"), ".zip")
        self.assertEqual(rules.match_archive("saves.7z"), ".7z")
        self.assertEqual(rules.match_archive("World_2026.TAR.ZST"), ".tar.zst")
        self.assertEqual(rules.match_archive("World_2026.tar.gz"), ".tar.gz")
        self.assertEqual(rules.match_archive("World_2026.tar.bz2"), ".tar.bz2")
        self.assertEqual(rules.match_archive("World_2026.tar.xz"), ".tar.xz")
        self.assertEqual(rules.match_archive("World_2026.sbk"), ".sbk")
        self.assertIsNone(rules.match_archive(".zip"))
        self.assertIsNone(rules.match_archive("zip"))
        self.assertIsNone(rules.match_archive("backup.zip.txt"))
        for extension in DEFAULT_ARCHIVE_EXTENSIONS:
            with self.subTest(extension=extension):
                self.assertTrue(rules.match_archive("backup" + extension) == extension)
        self.assertEqual(kind_for_extension(".zip"), ItemKind.ZIP)
        self.assertEqual(kind_for_extension(".7Z"), ItemKind.SEVEN_ZIP)
        self.assertEqual(kind_for_extension(".rar"), ItemKind.ARCHIVE)
        self.assertEqual(kind_for_extension(".tar.zst"), ItemKind.ARCHIVE)

    def test_archive_name_patterns_and_timestamp_names_are_distinct_name_evidence(self) -> None:
        rules = BackupRules()
        self.assertEqual(rules.match_archive_name("World 备份.ZIP"), "*备份*")
        self.assertEqual(rules.match_archive_name("old-backup-world.zip"), "*backup*")
        self.assertEqual(rules.match_archive_name("My Back-up.7z"), "*back-up*")
        self.assertEqual(rules.match_archive_name("存檔備份.zip"), "*備份*")
        self.assertEqual(rules.match_archive_name("World_2025-05-06_17-01-02.zip"), "日期/时间命名")
        self.assertEqual(rules.match_archive_name("2025.05.06_17.01.02.tar.gz"), "日期/时间命名")
        self.assertIsNone(rules.match_archive_name("ordinary-resourcepack.zip"))
        self.assertIsNone(rules.match_archive_name("mods.zip"))
        self.assertIsNone(rules.match_archive_name("my-project-v2.1.7z"))

    def test_timestamp_detection_requires_a_date_shape(self) -> None:
        for name in (
            "2025-05-06.zip",
            "World_2025-05-06_17-01-02.zip",
            "2025.05.06_17.01.02.zip",
            "backup-2025-01-01",
            "2025-5-6_17-1-2.zip",
        ):
            with self.subTest(name=name):
                self.assertTrue(is_timestamped_name(name))
        for name in ("ordinary.zip", "v2025.zip", "release-2025-1.zip", "file-20250506.zip"):
            with self.subTest(name=name):
                self.assertFalse(is_timestamped_name(name))

    def test_rules_are_configurable(self) -> None:
        rules = BackupRules(
            ("my-snapshots", "快照-*"),
            ("zip", ".7Z", ".PART1.RAR"),
            ("*manual*", "*快照*"),
            ("my-backups", "Bkups"),
            ("tmp", "MODS"),
            True,
        )
        self.assertEqual(rules.folder_patterns, ("my-snapshots", "快照-*"))
        self.assertEqual(rules.archive_extensions, (".zip", ".7z", ".part1.rar"))
        self.assertEqual(rules.archive_name_patterns, ("*manual*", "*快照*"))
        self.assertEqual(rules.backup_container_names, ("my-backups", "Bkups"))
        self.assertEqual(rules.excluded_directory_names, ("tmp", "MODS"))
        self.assertTrue(rules.include_all_archives)
        self.assertIsNotNone(rules.match_folder("快照-星期一"))
        self.assertIsNone(rules.match_folder("backups"))
        self.assertEqual(rules.match_archive("World.PART1.RAR"), ".part1.rar")
        self.assertIsNone(rules.match_archive("world.rar"))
        self.assertEqual(rules.match_archive_name("my-manual-copy.zip"), "*manual*")
        self.assertEqual(rules.container_kind("my-backups"), "backups")
        self.assertEqual(rules.container_kind("bkups"), "bkups")
        self.assertTrue(rules.is_excluded_directory("mods"))
        self.assertFalse(rules.is_excluded_directory("mods-backup"))
        self.assertIsNone(rules.container_kind("backups"))  # 自定义容器列表替换了默认值

    def test_duplicate_rules_are_removed_without_changing_order(self) -> None:
        rules = BackupRules(
            ("Backups", "backups", " mine "),
            (".zip", ".ZIP", "7z"),
            ("*backup*", "*BACKUP*"),
            ("Bkups", "bkups", "custom"),
            ("mods", "MODS", "logs"),
        )
        self.assertEqual(rules.folder_patterns, ("Backups", "mine"))
        self.assertEqual(rules.archive_extensions, (".zip", ".7z"))
        self.assertEqual(rules.archive_name_patterns, ("*backup*",))
        self.assertEqual(rules.backup_container_names, ("Bkups", "custom"))
        self.assertEqual(rules.excluded_directory_names, ("mods", "logs"))

    def test_invalid_rules_are_rejected(self) -> None:
        invalid_cases = [
            {"folder_patterns": ("sub/backup",)},
            {"folder_patterns": ("backup", "")},
            {"folder_patterns": ("backup[",)},
            {"archive_extensions": ("",)},
            {"archive_extensions": ("..",)},
            {"folder_patterns": (), "archive_extensions": ()},
            {"archive_name_patterns": ("bad/name*",)},
            {"archive_name_patterns": ("unclosed[",)},
            {"backup_container_names": ("a/b",)},
            {"backup_container_names": ("backup*",)},
            {"excluded_directory_names": ("a\\b",)},
            {"excluded_directory_names": ("",)},
            {"include_all_archives": "yes"},
        ]
        for kwargs in invalid_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(RuleError):
                    BackupRules(**kwargs)  # type: ignore[arg-type]

    def test_extensions_are_normalized_and_malformed_ones_rejected(self) -> None:
        self.assertEqual(normalize_archive_extension(" 7z "), ".7z")
        self.assertEqual(normalize_archive_extension("tar.gz"), ".tar.gz")
        for value in ("", ".", "..", ".zip/evil", r".zip\evil", ".zip name"):
            with self.subTest(value=value):
                with self.assertRaises(RuleError):
                    normalize_archive_extension(value)

    def test_round_trip_json_and_missing_file_uses_defaults(self) -> None:
        workdir = make_test_dir()
        self.addCleanup(cleanup_test_dir, workdir)
        config = workdir / "设置" / "rules.json"
        self.assertEqual(load_rules(config), BackupRules())
        rules = BackupRules(
            ("我的备份", "backup-*"),
            (".zip", ".7z", ".rar"),
            ("*manual*",),
            ("backups", "my-backups"),
            ("mods", "cache"),
            True,
        )
        save_rules(config, rules)
        self.assertEqual(load_rules(config), rules)
        raw = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(raw["version"], 3)
        self.assertEqual(raw["folder_patterns"], ["我的备份", "backup-*"])
        self.assertEqual(raw["archive_name_patterns"], ["*manual*"])
        self.assertEqual(raw["backup_container_names"], ["backups", "my-backups"])
        self.assertEqual(raw["excluded_directory_names"], ["mods", "cache"])
        self.assertIs(raw["include_all_archives"], True)
        # 规则文件不应保存扫描根目录之类的个人路径。
        self.assertEqual(
            set(raw),
            {
                "version",
                "folder_patterns",
                "archive_extensions",
                "archive_name_patterns",
                "backup_container_names",
                "excluded_directory_names",
                "include_all_archives",
            },
        )

    def test_bad_rule_file_raises_instead_of_silently_changing_rules(self) -> None:
        workdir = make_test_dir()
        self.addCleanup(cleanup_test_dir, workdir)
        path = workdir / "rules.json"
        for text in (
            "{not json",
            "[]",
            '{"folder_patterns":"backup"}',
            '{"version":99}',
            '{"version":true}',
            '{"include_all_archives":"yes"}',
            '{"archive_name_patterns":"*backup*"}',
            '{"excluded_directory_names":[123]}',
        ):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text=text):
                with self.assertRaises(RuleError):
                    load_rules(path)

    def test_v1_config_keeps_old_fields_and_gets_stricter_defaults(self) -> None:
        rules = BackupRules.from_dict(
            {"version": 1, "folder_patterns": ["仅此一个"], "archive_extensions": [".zip"]}
        )
        self.assertEqual(rules.folder_patterns, ("仅此一个",))
        self.assertEqual(rules.archive_extensions, (".zip",))
        self.assertEqual(rules.archive_name_patterns, DEFAULT_ARCHIVE_NAME_PATTERNS)
        self.assertEqual(rules.backup_container_names, DEFAULT_BACKUP_CONTAINER_NAMES)
        self.assertEqual(rules.excluded_directory_names, DEFAULT_EXCLUDED_DIRECTORY_NAMES)
        self.assertFalse(rules.include_all_archives)

    def test_v2_config_migrates_the_bad_default_versions_exclusion(self) -> None:
        raw = BackupRules().to_dict()
        raw["version"] = 2
        raw["excluded_directory_names"] = ["mods", "versions", "cache"]
        migrated = BackupRules.from_dict(raw)
        self.assertEqual(migrated.excluded_directory_names, ("mods", "cache"))
        self.assertNotIn("versions", {name.casefold() for name in migrated.excluded_directory_names})
        self.assertEqual(migrated.to_dict()["version"], 3)

    def test_v3_config_preserves_an_explicit_versions_exclusion(self) -> None:
        custom = BackupRules(
            excluded_directory_names=("mods", "versions"),
            include_all_archives=False,
        )
        loaded = BackupRules.from_dict(custom.to_dict())
        self.assertEqual(loaded, custom)
        self.assertTrue(loaded.is_excluded_directory("versions"))

    def test_from_dict_can_omit_sections_to_keep_defaults(self) -> None:
        rules = BackupRules.from_dict({"folder_patterns": ["仅此一个"]})
        self.assertEqual(rules.folder_patterns, ("仅此一个",))
        self.assertEqual(rules.archive_extensions, DEFAULT_ARCHIVE_EXTENSIONS)
        self.assertEqual(rules.archive_name_patterns, DEFAULT_ARCHIVE_NAME_PATTERNS)
        self.assertFalse(rules.include_all_archives)

    def test_editor_text_accepts_blank_lines_and_various_separators(self) -> None:
        rules = rules_from_text("\n 备份 A  \n\nbackup-*\n", "zip；7Z, rar")
        self.assertEqual(rules.folder_patterns, ("备份 A", "backup-*"))
        self.assertEqual(rules.archive_extensions, (".zip", ".7z", ".rar"))
        self.assertEqual(rules.archive_name_patterns, DEFAULT_ARCHIVE_NAME_PATTERNS)
        self.assertFalse(rules.include_all_archives)
        with self.assertRaises(RuleError):
            rules_from_text("\n \n", " \t")

    def test_editor_fields_include_new_strict_rule_controls(self) -> None:
        rules = rules_from_fields(
            "backup-*",
            "zip, tar.zst",
            archive_name_patterns_text="*manual*\n*备份*",
            backup_container_names_text="backups, my-backups",
            excluded_directory_names_text="mods; tmp",
            include_all_archives=True,
        )
        self.assertEqual(rules.archive_extensions, (".zip", ".tar.zst"))
        self.assertEqual(rules.archive_name_patterns, ("*manual*", "*备份*"))
        self.assertEqual(rules.backup_container_names, ("backups", "my-backups"))
        self.assertEqual(rules.excluded_directory_names, ("mods", "tmp"))
        self.assertTrue(rules.include_all_archives)
        cleared = rules_from_fields(
            "backup-*",
            ".zip",
            archive_name_patterns_text="",
            backup_container_names_text="",
            excluded_directory_names_text="",
        )
        self.assertEqual(cleared.archive_name_patterns, ())
        self.assertEqual(cleared.backup_container_names, ())
        self.assertEqual(cleared.excluded_directory_names, ())
        self.assertFalse(cleared.include_all_archives)


if __name__ == "__main__":
    unittest.main()
