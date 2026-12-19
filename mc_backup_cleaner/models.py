"""扫描与界面共用的数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ItemKind(str, Enum):
    """候选备份的类型。"""

    FOLDER = "folder"
    ZIP = "zip"
    SEVEN_ZIP = "7z"
    ARCHIVE = "archive"

    @property
    def label(self) -> str:
        return {
            ItemKind.FOLDER: "候选 · 文件夹",
            ItemKind.ZIP: "候选 · ZIP 归档",
            ItemKind.SEVEN_ZIP: "候选 · 7z 归档",
            ItemKind.ARCHIVE: "候选 · 其他归档",
        }[self]


@dataclass(frozen=True, slots=True)
class BackupCandidate:
    """一个扫描结果；只是候选备份，并不代表可以安全删除。"""

    path: str
    name: str
    kind: ItemKind
    size_bytes: int
    size_complete: bool
    created_at: float | None
    modified_at: float | None
    matched_rule: str
    root: str
    contains_links: bool = False
    file_id: tuple[int, int] | None = None
    modpack: str | None = None


@dataclass(frozen=True, slots=True)
class ScanIssue:
    """扫描时遇到的可报告问题；问题不会阻止其余路径继续扫描。"""

    path: str
    code: str
    detail: str


@dataclass(slots=True)
class ScanResult:
    """一次扫描的结果。cancelled 为真时，列表可能不完整。"""

    roots: tuple[str, ...] = ()
    candidates: list[BackupCandidate] = field(default_factory=list)
    issues: list[ScanIssue] = field(default_factory=list)
    cancelled: bool = False
    scanned_entries: int = 0
    completed: bool = True

    @property
    def usable_for_deletion(self) -> bool:
        """只有完整、未被取消的扫描结果才能作为删除操作的白名单来源。"""

        return self.completed and not self.cancelled
