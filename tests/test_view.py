from __future__ import annotations

import unittest
from dataclasses import replace

from mc_backup_cleaner.models import BackupCandidate, ItemKind
from mc_backup_cleaner.view import (
    UNKNOWN_MODPACK_LABEL,
    SelectionState,
    filter_candidates,
    format_candidate_size,
    format_local_time,
    format_modpack,
    format_selection_summary,
    format_size,
    sort_candidates,
)


def candidate(
    name: str,
    *,
    kind: ItemKind = ItemKind.ZIP,
    size: int = 10,
    created: float | None = 1_700_000_000.0,
    complete: bool = True,
    path: str | None = None,
    modpack: str | None = None,
) -> BackupCandidate:
    full_path = path or rf"F:\假数据\扫描根\{name}"
    return BackupCandidate(
        path=full_path,
        name=name,
        kind=kind,
        size_bytes=size,
        size_complete=complete,
        created_at=created,
        modified_at=1_700_000_100.0,
        matched_rule=f"测试匹配 {name}",
        root=r"F:\假数据\扫描根",
        file_id=(1, 1),
        modpack=modpack,
    )


class ViewLogicTests(unittest.TestCase):
    def test_size_format_uses_binary_units(self) -> None:
        self.assertEqual(format_size(0), "0 B")
        self.assertEqual(format_size(1023), "1023 B")
        self.assertEqual(format_size(1024), "1.0 KB")
        self.assertEqual(format_size(1536), "1.5 KB")
        self.assertEqual(format_size(1024**2), "1.0 MB")
        self.assertEqual(format_size(5 * 1024**4), "5.0 TB")
        self.assertEqual(format_size(-1), "0 B")

    def test_incomplete_size_is_marked_as_a_lower_bound(self) -> None:
        complete = candidate("完整备份", size=2048)
        partial = candidate("部分可读备份", size=2048, complete=False)
        self.assertEqual(format_candidate_size(complete), "2.0 KB")
        self.assertEqual(format_candidate_size(partial), "至少 2.0 KB（不完整）")

    def test_unknown_or_invalid_time_is_displayed_as_unknown(self) -> None:
        self.assertEqual(format_local_time(None), "未知")
        self.assertEqual(format_local_time(float("nan")), "未知")
        self.assertEqual(format_local_time(float("inf")), "未知")
        displayed = format_local_time(1_700_000_000.0)
        self.assertRegex(displayed, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_default_sort_is_creation_time_newest_first_with_unknown_last(self) -> None:
        old = candidate("旧.zip", created=100.0)
        new = candidate("新.zip", created=300.0)
        middle = candidate("中.zip", created=200.0)
        unknown_z = candidate("未知 Z.zip", created=None)
        unknown_a = candidate("未知 A.zip", created=None)
        result = sort_candidates([old, unknown_z, new, unknown_a, middle])
        self.assertEqual([item.name for item in result], ["新.zip", "中.zip", "旧.zip", "未知 A.zip", "未知 Z.zip"])

    def test_ascending_creation_time_keeps_unknown_last(self) -> None:
        old = candidate("旧.zip", created=100.0)
        new = candidate("新.zip", created=300.0)
        unknown = candidate("未知.zip", created=None)
        result = sort_candidates([new, unknown, old], key="created", descending=False)
        self.assertEqual([item.name for item in result], ["旧.zip", "新.zip", "未知.zip"])

    def test_sort_by_size_in_both_directions(self) -> None:
        small = candidate("小.zip", size=1)
        large = candidate("大.zip", size=999)
        middle = candidate("中.zip", size=50)
        self.assertEqual(
            [item.name for item in sort_candidates([small, large, middle], "size", True)],
            ["大.zip", "中.zip", "小.zip"],
        )
        self.assertEqual(
            [item.name for item in sort_candidates([small, large, middle], "size", False)],
            ["小.zip", "中.zip", "大.zip"],
        )
        with self.assertRaises(ValueError):
            sort_candidates([small], "mtime", True)

    def test_filter_by_text_in_name_or_full_path_is_case_insensitive(self) -> None:
        items = [
            candidate("World 存档.ZIP", path=r"F:\假数据\世界 A\World 存档.ZIP"),
            candidate("old.7z", path=r"F:\假数据\另一个地方\old.7z"),
            candidate("备份 2025", kind=ItemKind.FOLDER, path=r"F:\假数据\世界 A\备份 2025"),
        ]
        self.assertEqual(
            [item.name for item in filter_candidates(items, "world")],
            ["World 存档.ZIP"],
        )
        self.assertEqual(
            [item.name for item in filter_candidates(items, "另一个地方 7Z")],
            ["old.7z"],
        )
        self.assertEqual(len(filter_candidates(items, "不存在的关键词")), 0)
        self.assertEqual(len(filter_candidates(items, "  ")), 3)

    def test_filter_by_kind(self) -> None:
        items = [
            candidate("a.zip", kind=ItemKind.ZIP),
            candidate("b.7z", kind=ItemKind.SEVEN_ZIP),
            candidate("c.rar", kind=ItemKind.ARCHIVE),
            candidate("备份", kind=ItemKind.FOLDER),
        ]
        self.assertEqual([item.name for item in filter_candidates(items, kind_filter="zip")], ["a.zip"])
        self.assertEqual([item.name for item in filter_candidates(items, kind_filter="7z")], ["b.7z"])
        self.assertEqual([item.name for item in filter_candidates(items, kind_filter="folder")], ["备份"])
        self.assertEqual([item.name for item in filter_candidates(items, kind_filter="archive")], ["c.rar"])
        self.assertEqual(len(filter_candidates(items, kind_filter="all")), 4)
        self.assertEqual(len(filter_candidates(items, kind_filter="bogus")), 4)

    def test_filter_can_search_the_hit_reason_column(self) -> None:
        located = replace(
            candidate("random-name.zip"),
            matched_rule="位于备份目录 'backups' 内（按位置）",
        )
        named = replace(
            candidate("world-backup.zip"),
            matched_rule="文件名匹配备份规则 '*backup*'",
        )
        self.assertEqual(filter_candidates([located, named], "位于备份目录"), [located])
        self.assertEqual(filter_candidates([located, named], "文件名匹配"), [named])

    def test_modpack_is_displayed_and_searchable_with_honest_fallback(self) -> None:
        self.assertEqual(format_modpack("1.20.1FORGE"), "1.20.1FORGE")
        self.assertEqual(format_modpack(None), UNKNOWN_MODPACK_LABEL)
        self.assertEqual(format_modpack(""), UNKNOWN_MODPACK_LABEL)
        self.assertEqual(UNKNOWN_MODPACK_LABEL, "未归属版本")
        forge = candidate("forge.zip", modpack="1.20.1FORGE")
        fabric = candidate("fabric.zip", modpack="Fabric 1.21")
        unknown = candidate("root.zip")
        self.assertEqual(filter_candidates([forge, fabric, unknown], "1.20.1FORGE"), [forge])
        self.assertEqual(filter_candidates([forge, fabric, unknown], "fabric"), [fabric])
        self.assertEqual(filter_candidates([forge, fabric, unknown], "未归属"), [unknown])

    def test_selection_survives_filtering_and_resolves_only_current_candidates(self) -> None:
        a = candidate("a.zip")
        b = candidate("b.zip")
        state = SelectionState()
        state.set(a.path, True)
        state.check_paths([b.path])
        self.assertEqual([item.name for item in state.selected([b, a])], ["b.zip", "a.zip"])
        visible = filter_candidates([a, b], "a")
        self.assertEqual([item.name for item in state.selected(visible)], ["a.zip"])
        self.assertEqual([item.name for item in state.selected([a, b])], ["a.zip", "b.zip"])
        self.assertFalse(state.toggle(a.path))
        self.assertFalse(state.is_checked(a.path))
        self.assertTrue(state.is_checked(b.path))
        state.clear()
        self.assertEqual(len(state), 0)
        self.assertEqual(state.selected([a, b]), [])

    def test_selection_summary_totals_checked_items_and_marks_incomplete_sizes(self) -> None:
        a = candidate("a.zip", size=1024)
        b = candidate("b.zip", size=2048, complete=False)
        self.assertEqual(format_selection_summary([]), "已勾选 0 项 · 合计 0 B")
        self.assertEqual(format_selection_summary([a]), "已勾选 1 项 · 合计 1.0 KB")
        summary = format_selection_summary([a, b])
        self.assertIn("已勾选 2 项", summary)
        self.assertIn("≥ 3.0 KB", summary)
        self.assertIn("1 项大小不完整", summary)


if __name__ == "__main__":
    unittest.main()
