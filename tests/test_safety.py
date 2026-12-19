from __future__ import annotations

import os
import unittest
from pathlib import Path

from mc_backup_cleaner.safety import (
    RootRejected,
    is_protected_broad_path,
    normalize_scan_root,
    protected_locations,
)

from tests.support import (
    cleanup_test_dir,
    create_junction,
    make_test_dir,
    remove_junction,
)


class ProtectedPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.locations = protected_locations()
        self.workdir = make_test_dir("safety-")
        self.addCleanup(cleanup_test_dir, self.workdir)

    def test_drive_roots_and_unc_share_roots_are_protected(self) -> None:
        for path in ("C:\\", "c:/", "F:\\", "\\\\server\\share", "\\\\server\\share\\"):
            with self.subTest(path=path):
                self.assertTrue(is_protected_broad_path(path, self.locations))

    def test_windows_tree_and_program_files_trees_are_protected(self) -> None:
        trees = list(self.locations.trees)
        self.assertTrue(trees)
        for tree in trees:
            for path in (tree, os.path.join(tree, "backup"), os.path.join(tree, "A B", "backups", "x")):
                with self.subTest(path=path):
                    self.assertTrue(is_protected_broad_path(path, self.locations))

    def test_home_profile_parent_and_direct_profiles_are_protected(self) -> None:
        home = Path(self.locations.home)
        for path in (home, home.parent, home.parent / "另一位用户"):
            with self.subTest(path=path):
                self.assertTrue(is_protected_broad_path(str(path), self.locations))

    def test_specific_folder_below_home_is_allowed(self) -> None:
        mine = Path(self.locations.home) / "AppData" / "Roaming" / ".minecraft" / "backups"
        self.assertFalse(is_protected_broad_path(str(mine), self.locations))

    def test_recycle_bin_and_system_volume_folders_are_protected(self) -> None:
        for path in (
            r"C:\$Recycle.Bin\S-1-5-21\backup",
            r"D:\$Recycle.Bin\backup.zip",
            r"C:\System Volume Information\backup",
            r"C:\Windows.old\backup",
            r"D:\Windows.old\backup",
        ):
            with self.subTest(path=path):
                self.assertTrue(is_protected_broad_path(path, self.locations))

    def test_regular_workspace_fixture_is_not_protected(self) -> None:
        self.assertFalse(is_protected_broad_path(str(self.workdir / "backups"), self.locations))


class ScanRootTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = make_test_dir("root-")
        self.addCleanup(cleanup_test_dir, self.workdir)

    def test_accepts_existing_directory_and_normalizes_separators(self) -> None:
        target = self.workdir / "中文 空格" / "备份"
        target.mkdir(parents=True)
        self.assertEqual(normalize_scan_root(str(target)), os.path.normpath(str(target)))

    def test_rejects_protected_missing_file_and_blank_roots(self) -> None:
        file_path = self.workdir / "not-a-folder.txt"
        file_path.write_text("假文件", encoding="utf-8")
        cases = [
            ("", "root_invalid"),
            (str(self.workdir / "missing"), "root_not_found"),
            (str(file_path), "root_not_directory"),
            ("C:\\", "protected_path"),
            (protected_locations().home, "protected_path"),
            (self.locations_tree(), "protected_path"),
        ]
        for path, code in cases:
            with self.subTest(path=path):
                with self.assertRaises(RootRejected) as caught:
                    normalize_scan_root(path)
                self.assertEqual(caught.exception.code, code)

    def locations_tree(self) -> str:
        return protected_locations().trees[0]

    def test_rejects_junction_root_and_root_with_junction_ancestor(self) -> None:
        target = self.workdir / "target"
        (target / "nested").mkdir(parents=True)
        link = self.workdir / "junction 链接"
        create_junction(link, target)
        self.addCleanup(remove_junction, link)
        for path in (link, link / "nested"):
            with self.subTest(path=path):
                with self.assertRaises(RootRejected) as caught:
                    normalize_scan_root(str(path))
                self.assertEqual(caught.exception.code, "root_reparse")


if __name__ == "__main__":
    unittest.main()
