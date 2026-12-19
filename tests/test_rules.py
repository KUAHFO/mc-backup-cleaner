from __future__ import annotations

import json
import unittest

from mc_backup_cleaner.models import ItemKind
from mc_backup_cleaner.rules import (
    BackupRules,
    RuleError,
    kind_for_extension,
    load_rules,
    normalize_archive_extension,
    rules_from_text,
    save_rules,
)

from tests.support import make_test_dir, cleanup_test_dir


class BackupRulesTests(unittest.TestCase):
    def test_common_backup_folder_names_match_case_insensitively(self) -> None:
        rules = BackupRules()
        for name in (
            "backups",
            "Backup",
            "backup-2026-01-01",
            "world_backups",
            "My Modpack-backups",
            "mc-backup",
            "备份",
            "备份 2026 年",
        ):
            with self.subTest(name=name):
                self.assertIsNotNone(rules.match_folder(name))

    def test_ordinary_folders_are_not_candidates(self) -> None:
        rules = BackupRules()
        for name in ("saves", "mods", "config", "resourcepacks", "screenshots", "我的世界"):
            with self.subTest(name=name):
                self.assertIsNone(rules.match_folder(name))

    def test_zip_and_7z_are_case_insensitive_but_need_a_basename(self) -> None:
        rules = BackupRules()
        self.assertEqual(rules.match_archive("World 备份.ZIP"), ".zip")
        self.assertEqual(rules.match_archive("saves.7z"), ".7z")
        self.assertIsNone(rules.match_archive(".zip"))
        self.assertIsNone(rules.match_archive("zip"))
        self.assertIsNone(rules.match_archive("backup.zip.txt"))
        self.assertEqual(kind_for_extension(".zip"), ItemKind.ZIP)
        self.assertEqual(kind_for_extension(".7Z"), ItemKind.SEVEN_ZIP)
        self.assertEqual(kind_for_extension(".rar"), ItemKind.ARCHIVE)

    def test_rules_are_configurable(self) -> None:
        rules = BackupRules(("my-snapshots", "快照-*"), ("zip", ".7Z", ".PART1.RAR"))
        self.assertEqual(rules.folder_patterns, ("my-snapshots", "快照-*"))
        self.assertEqual(rules.archive_extensions, (".zip", ".7z", ".part1.rar"))
        self.assertIsNotNone(rules.match_folder("快照-星期一"))
        self.assertIsNone(rules.match_folder("backups"))
        self.assertEqual(rules.match_archive("World.PART1.RAR"), ".part1.rar")
        self.assertIsNone(rules.match_archive("world.rar"))

    def test_duplicate_rules_are_removed_without_changing_order(self) -> None:
        rules = BackupRules(("Backups", "backups", " mine "), (".zip", ".ZIP", "7z"))
        self.assertEqual(rules.folder_patterns, ("Backups", "mine"))
        self.assertEqual(rules.archive_extensions, (".zip", ".7z"))

    def test_invalid_rules_are_rejected(self) -> None:
        invalid_cases = [
            {"folder_patterns": ("sub/backup",)},
            {"folder_patterns": ("backup", "")},
            {"folder_patterns": ("backup[",)},
            {"archive_extensions": ("",)},
            {"archive_extensions": ("..",)},
            {"folder_patterns": (), "archive_extensions": ()},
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
        rules = BackupRules(("我的备份", "backup-*"), (".zip", ".7z", ".rar"))
        save_rules(config, rules)
        self.assertEqual(load_rules(config), rules)
        raw = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(raw["version"], 1)
        self.assertEqual(raw["folder_patterns"], ["我的备份", "backup-*"])
        # 规则文件不应保存扫描根目录之类的个人路径。
        self.assertEqual(set(raw), {"version", "folder_patterns", "archive_extensions"})

    def test_bad_rule_file_raises_instead_of_silently_changing_rules(self) -> None:
        workdir = make_test_dir()
        self.addCleanup(cleanup_test_dir, workdir)
        path = workdir / "rules.json"
        for text in ("{not json", "[]", '{"folder_patterns":"backup"}', '{"version":99}'):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text=text):
                with self.assertRaises(RuleError):
                    load_rules(path)

    def test_from_dict_can_omit_sections_to_keep_defaults(self) -> None:
        rules = BackupRules.from_dict({"folder_patterns": ["仅此一个"]})
        self.assertEqual(rules.folder_patterns, ("仅此一个",))
        self.assertEqual(rules.archive_extensions, (".zip", ".7z"))

    def test_editor_text_accepts_blank_lines_and_various_separators(self) -> None:
        rules = rules_from_text("\n 备份 A  \n\nbackup-*\n", "zip；7Z, rar")
        self.assertEqual(rules.folder_patterns, ("备份 A", "backup-*"))
        self.assertEqual(rules.archive_extensions, (".zip", ".7z", ".rar"))
        with self.assertRaises(RuleError):
            rules_from_text("\n \n", " \t")


if __name__ == "__main__":
    unittest.main()
