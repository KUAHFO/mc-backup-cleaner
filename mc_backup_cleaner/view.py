"""纯逻辑的列表展示：筛选、排序、勾选与格式化，方便独立测试。"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from .models import BackupCandidate, ItemKind


@dataclass(frozen=True, slots=True)
class SortOption:
    label: str
    key: str  # "created" 或 "size"
    descending: bool


SORT_OPTIONS: tuple[SortOption, ...] = (
    SortOption("创建时间：新 → 旧", "created", True),
    SortOption("创建时间：旧 → 新", "created", False),
    SortOption("大小：大 → 小", "size", True),
    SortOption("大小：小 → 大", "size", False),
)
DEFAULT_SORT_LABEL = SORT_OPTIONS[0].label
SORT_BY_LABEL = {option.label: option for option in SORT_OPTIONS}
UNKNOWN_MODPACK_LABEL = "未归属版本"

KIND_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "全部类型"),
    (ItemKind.FOLDER.value, "文件夹"),
    (ItemKind.ZIP.value, "ZIP 归档"),
    (ItemKind.SEVEN_ZIP.value, "7z 归档"),
    (ItemKind.ARCHIVE.value, "其他归档"),
)
KIND_FILTER_LABELS = dict(KIND_FILTERS)
KIND_FILTER_VALUES_BY_LABEL = {label: value for value, label in KIND_FILTERS}


def format_size(size_bytes: int) -> str:
    """按 1024 进制显示大小；负数视为无效并显示 0 B。"""

    value = max(0, int(size_bytes))
    if value < 1024:
        return f"{value} B"
    amount = float(value)
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        amount /= 1024.0
        if amount < 1024.0 or unit == "PB":
            return f"{amount:.1f} {unit}"
    return f"{value} B"


def format_candidate_size(candidate: BackupCandidate) -> str:
    text = format_size(candidate.size_bytes)
    if candidate.size_complete:
        return text
    return f"至少 {text}（不完整）"


def format_local_time(timestamp: float | None) -> str:
    """以本机当前时区显示时间；无法读取的时间必须显示“未知”。"""

    if timestamp is None:
        return "未知"
    try:
        return datetime.fromtimestamp(timestamp).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "未知"


def format_modpack(modpack: str | None) -> str:
    """versions/<名称>/ 下的候选显示名称；其余不猜测来源。"""

    return modpack if modpack else UNKNOWN_MODPACK_LABEL


def sort_candidates(
    candidates: Iterable[BackupCandidate], key: str = "created", descending: bool = True
) -> list[BackupCandidate]:
    """默认按创建时间新到旧；创建时间未知的项无论升降序都排在最后。"""

    items = list(candidates)
    if key == "created":
        known = [item for item in items if item.created_at is not None]
        unknown = [item for item in items if item.created_at is None]
        known.sort(
            key=lambda item: (item.created_at, item.path.casefold()),
            reverse=descending,
        )
        unknown.sort(key=lambda item: item.path.casefold())
        return known + unknown
    if key == "size":
        return sorted(
            items,
            key=lambda item: (item.size_bytes, item.path.casefold()),
            reverse=descending,
        )
    raise ValueError(f"不支持的排序字段：{key!r}")


def filter_candidates(
    candidates: Iterable[BackupCandidate],
    query: str = "",
    kind_filter: str = "all",
) -> list[BackupCandidate]:
    """按名称、完整路径、类型或匹配依据筛选；多个关键词需同时出现。"""

    terms = [term.casefold() for term in query.split() if term]
    kind_value = kind_filter if kind_filter in dict(KIND_FILTERS) else "all"
    result: list[BackupCandidate] = []
    for item in candidates:
        if kind_value != "all" and item.kind.value != kind_value:
            continue
        haystack = "\n".join(
            (
                item.name,
                item.path,
                item.kind.label,
                item.matched_rule,
                format_modpack(item.modpack),
            )
        ).casefold()
        if all(term in haystack for term in terms):
            result.append(item)
    return result


class SelectionState:
    """以完整路径为键保存勾选状态，筛选或滚动列表不会丢失勾选。"""

    def __init__(self) -> None:
        self._checked: set[str] = set()

    def __len__(self) -> int:
        return len(self._checked)

    def is_checked(self, path: str) -> bool:
        return path in self._checked

    def set(self, path: str, checked: bool) -> None:
        if checked:
            self._checked.add(path)
        else:
            self._checked.discard(path)

    def toggle(self, path: str) -> bool:
        new_state = not self.is_checked(path)
        self.set(path, new_state)
        return new_state

    def clear(self) -> None:
        self._checked.clear()

    def check_paths(self, paths: Iterable[str]) -> None:
        self._checked.update(paths)

    def selected(self, candidates: Sequence[BackupCandidate]) -> list[BackupCandidate]:
        return [item for item in candidates if item.path in self._checked]


def format_selection_summary(selected: Sequence[BackupCandidate]) -> str:
    count = len(selected)
    if count == 0:
        return "已勾选 0 项 · 合计 0 B"
    incomplete = sum(1 for item in selected if not item.size_complete)
    total = sum(item.size_bytes for item in selected)
    if incomplete:
        return (
            f"已勾选 {count} 项 · 已知部分合计 ≥ {format_size(total)}"
            f"（其中 {incomplete} 项大小不完整）"
        )
    return f"已勾选 {count} 项 · 合计 {format_size(total)}"
