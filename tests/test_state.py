from __future__ import annotations

import json
import unittest

from mc_backup_cleaner.state import (
    STATE_FILENAME,
    STATE_VERSION,
    StateError,
    load_scan_roots,
    save_scan_roots,
    state_path_for_config,
)

from tests.support import cleanup_test_dir, make_test_dir


class ScanRootStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = make_test_dir("state-")
        self.addCleanup(cleanup_test_dir, self.workdir)

    def test_state_file_sits_beside_config_and_missing_file_is_empty(self) -> None:
        config = self.workdir / "settings" / "rules.json"
        state = state_path_for_config(config)
        self.assertEqual(state, self.workdir / "settings" / STATE_FILENAME)
        self.assertEqual(state.name, "app-state.json")
        self.assertEqual(load_scan_roots(state), [])

    def test_round_trip_saves_only_local_scan_roots(self) -> None:
        state = self.workdir / "配置 目录" / "app-state.json"
        roots = [".minecraft假路径\\我的整合包", "另一个 根目录"]
        save_scan_roots(state, roots)
        self.assertEqual(load_scan_roots(state), roots)
        raw = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(raw, {"version": STATE_VERSION, "scan_roots": roots})
        self.assertEqual(list(state.parent.glob("*.tmp")), [])
        # 重写为新的列表（例如移除根目录后）也是原子替换整个文件。
        save_scan_roots(state, [])
        self.assertEqual(load_scan_roots(state), [])

    def test_bad_state_files_raise_explicit_errors(self) -> None:
        state = self.workdir / "app-state.json"
        for text in (
            "{not json",
            "[]",
            '{"version":99,"scan_roots":[]}',
            '{"version":true,"scan_roots":[]}',
            '{"version":1,"scan_roots":"not-a-list"}',
            '{"version":1,"scan_roots":[123]}',
            '{"version":1,"scan_roots":["   "]}',
            '{"version":1}',
        ):
            state.write_text(text, encoding="utf-8")
            with self.subTest(text=text):
                with self.assertRaises(StateError):
                    load_scan_roots(state)

    def test_invalid_roots_are_not_written_and_write_errors_are_explicit(self) -> None:
        state = self.workdir / "app-state.json"
        for roots in (["valid", ""], ["valid", "   "], [123]):
            with self.subTest(roots=roots):
                with self.assertRaises(StateError):
                    save_scan_roots(state, roots)  # type: ignore[arg-type]
                self.assertFalse(state.exists())
        # 目标路径是目录时不能默默吞掉保存失败。
        directory_target = self.workdir / "is-directory"
        directory_target.mkdir()
        with self.assertRaises(StateError):
            save_scan_roots(directory_target, ["valid"])


if __name__ == "__main__":
    unittest.main()
