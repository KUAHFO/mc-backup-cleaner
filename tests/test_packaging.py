from __future__ import annotations

import unittest
from pathlib import Path

import mc_backup_cleaner
from scripts.create_demo_data import PROJECT_ROOT


class PackagingMetadataTests(unittest.TestCase):
    def test_release_version_matches_version_resource(self) -> None:
        self.assertEqual(mc_backup_cleaner.__version__, "1.3.0")
        version_info = (PROJECT_ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
        self.assertIn("filevers=(1, 3, 0, 0)", version_info)
        self.assertIn("prodvers=(1, 3, 0, 0)", version_info)
        self.assertIn("'FileVersion', '1.3.0'", version_info)
        self.assertIn("'ProductVersion', '1.3.0'", version_info)
        self.assertIn("'MC 备份清理器'", version_info)

    def test_pyinstaller_spec_is_windowed_single_file_with_bundled_icon(self) -> None:
        spec = (PROJECT_ROOT / "mc-backup-cleaner.spec").read_text(encoding="utf-8")
        self.assertIn('name="MCBackupCleaner"', spec)
        self.assertIn("console=False", spec)
        self.assertIn("icon=str(ROOT / \"assets\" / \"app.ico\")", spec)
        self.assertIn("version=str(ROOT / \"packaging\" / \"version_info.txt\")", spec)
        self.assertIn("datas=[(str(ROOT / \"assets\" / \"app.ico\"), \"assets\")]", spec)
        self.assertNotIn("COLLECT(", spec)
        self.assertTrue((PROJECT_ROOT / "run_mc_backup_cleaner.py").is_file())
        icon = (PROJECT_ROOT / "assets" / "app.ico").read_bytes()
        self.assertGreater(len(icon), 1000)
        self.assertEqual(icon[:4], b"\x00\x00\x01\x00")

    def test_build_requirements_and_helpers_are_present(self) -> None:
        requirements = (PROJECT_ROOT / "requirements-build.txt").read_text(encoding="utf-8")
        self.assertIn("PyInstaller==6.22.3", requirements)
        build_script = (PROJECT_ROOT / "scripts" / "build_exe.ps1").read_text(encoding="utf-8")
        self.assertIn(".tools\\packages", build_script)
        self.assertIn("mc-backup-cleaner.spec", build_script)
        self.assertTrue(build_script.isascii())
        self.assertTrue((PROJECT_ROOT / "scripts" / "create_demo_data.py").is_file())
        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        # 记忆根目录的状态文件可能含个人路径，必须保持未跟踪。
        self.assertIn("app-state.json", gitignore)

    def test_mit_license_is_present_and_linked_from_readme(self) -> None:
        license_text = (PROJECT_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith("MIT License\n"))
        self.assertIn("Copyright (c) 2026 KUAHFO", license_text)
        self.assertIn("Permission is hereby granted, free of charge", license_text)
        self.assertIn('THE SOFTWARE IS PROVIDED "AS IS"', license_text)
        readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("[MIT License](LICENSE)", readme)


if __name__ == "__main__":
    unittest.main()
