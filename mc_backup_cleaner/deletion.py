"""删除计划、执行前复核与仅移入回收站的批处理服务。"""

from __future__ import annotations

import ctypes
import os
import stat
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum

from .models import BackupCandidate, ItemKind, ScanResult
from .recycle_bin import RecycleBackend, RecycleError, WindowsRecycleBin
from .safety import (
    RootRejected,
    ensure_no_reparse_chain,
    is_protected_broad_path,
    is_reparse_stat,
    normalize_scan_root,
)
from .scanner import _creation_timestamp, _timestamp


class DeleteRejected(ValueError):
    """删除计划或复核未通过；绝不把拒绝当作成功或静默跳过。"""

    def __init__(self, message: str, reasons: Iterable[str] = ()) -> None:
        super().__init__(message)
        self.reasons = tuple(reasons)


@dataclass(frozen=True, slots=True)
class DeletePlan:
    """经白名单校验的不可变计划；路径都来自当前完整扫描结果。"""

    candidates: tuple[BackupCandidate, ...]
    roots: tuple[str, ...]

    @property
    def count(self) -> int:
        return len(self.candidates)

    @property
    def total_bytes(self) -> int:
        return sum(item.size_bytes for item in self.candidates)


class OutcomeStatus(str, Enum):
    MOVED = "moved"
    FAILED = "failed"
    NOT_ATTEMPTED = "not_attempted"

    @property
    def label(self) -> str:
        return {
            OutcomeStatus.MOVED: "已移入回收站",
            OutcomeStatus.FAILED: "未移动",
            OutcomeStatus.NOT_ATTEMPTED: "已取消，未处理",
        }[self]


@dataclass(frozen=True, slots=True)
class DeletionOutcome:
    candidate: BackupCandidate
    status: OutcomeStatus
    detail: str
    recycle_path: str | None = None


@dataclass(slots=True)
class DeletionResult:
    outcomes: list[DeletionOutcome]
    cancelled: bool = False

    def count(self, status: OutcomeStatus) -> int:
        return sum(1 for outcome in self.outcomes if outcome.status is status)

    @property
    def moved_count(self) -> int:
        return self.count(OutcomeStatus.MOVED)

    @property
    def failed_count(self) -> int:
        return self.count(OutcomeStatus.FAILED)

    @property
    def not_attempted_count(self) -> int:
        return self.count(OutcomeStatus.NOT_ATTEMPTED)

    @property
    def moved_candidates(self) -> list[BackupCandidate]:
        return [
            outcome.candidate
            for outcome in self.outcomes
            if outcome.status is OutcomeStatus.MOVED
        ]


OutcomeCallback = Callable[[DeletionOutcome], None]


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _strictly_within(path: str, base: str) -> bool:
    try:
        return os.path.commonpath((_key(path), _key(base))) == _key(base) and _key(path) != _key(base)
    except ValueError:
        return False


_kernel32 = None
if os.name == "nt":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    _kernel32.GetDriveTypeW.restype = ctypes.c_uint


def is_local_fixed_drive(path: str) -> bool:
    """只允许本机固定磁盘；网络路径、U 盘等由 Backend 拒绝更明确。"""

    if os.name != "nt" or _kernel32 is None:
        return False
    absolute = os.path.abspath(path)
    drive, _tail = os.path.splitdrive(absolute)
    if len(drive) != 2 or drive[1] != ":":
        return False
    root = drive + "\\"
    return int(_kernel32.GetDriveTypeW(root)) == 3  # DRIVE_FIXED


def _validate_candidate_in_plan(candidate: BackupCandidate, normalized_roots: tuple[str, ...]) -> list[str]:
    reasons: list[str] = []
    label = candidate.path or candidate.name
    try:
        if (
            not isinstance(candidate.path, str)
            or not candidate.path
            or "\0" in candidate.path
            or not os.path.isabs(candidate.path)
        ):
            return [f"路径无效：{label}"]
        if os.path.normcase(os.path.abspath(candidate.path)) != os.path.normcase(candidate.path):
            reasons.append(f"路径不是规范化绝对路径：{label}")
        if not candidate.name or os.path.basename(candidate.path) != candidate.name:
            reasons.append(f"名称与路径不一致：{label}")
        if candidate.kind not in {
            ItemKind.FOLDER,
            ItemKind.ZIP,
            ItemKind.SEVEN_ZIP,
            ItemKind.ARCHIVE,
        }:
            reasons.append(f"未知的候选类型：{label}")
        if candidate.size_bytes < 0 or candidate.file_id is None:
            reasons.append(f"缺少完整的扫描信息：{label}")
        if not candidate.size_complete:
            reasons.append(f"大小不完整（有无法读取的内容）：{label}")
        if candidate.contains_links:
            reasons.append(f"包含符号链接、目录联接或其他重解析点，本版不自动移动：{label}")
        if is_protected_broad_path(candidate.path):
            reasons.append(f"属于受保护的宽泛或系统路径：{label}")
        root_match = next(
            (root for root in normalized_roots if _key(root) == _key(candidate.root)),
            None,
        )
        if root_match is None:
            reasons.append(f"所属扫描根目录不在当前扫描结果中：{label}")
        elif not _strictly_within(candidate.path, root_match):
            reasons.append(f"不在扫描根目录内部，或就是根目录本身：{label}")
        if not is_local_fixed_drive(candidate.root):
            reasons.append(f"所在位置不是本机固定磁盘，Windows 回收站无法接收：{label}")
    except (OSError, TypeError, ValueError) as exc:
        reasons.append(f"无法校验该项（{exc}）：{label}")
    return reasons


def build_delete_plan(scan_result: ScanResult | None, selected_paths: Iterable[str]) -> DeletePlan:
    """仅允许当前完整扫描结果的子集进入确认；任何可疑项都会拒绝整个计划。"""

    if scan_result is None or not scan_result.completed or scan_result.cancelled:
        raise DeleteRejected("当前没有完整、未取消的扫描结果。请先完成一次只读扫描，再勾选要移到回收站的项。")
    normalized_roots: list[str] = []
    for root in scan_result.roots:
        try:
            normalized = normalize_scan_root(root)
        except RootRejected as exc:
            raise DeleteRejected(f"扫描根目录已不可用：{exc}") from exc
        normalized_roots.append(normalized)
    normalized_tuple = tuple(normalized_roots)

    candidate_by_key: dict[str, BackupCandidate] = {}
    for candidate in scan_result.candidates:
        key = _key(candidate.path)
        if key in candidate_by_key:
            raise DeleteRejected(f"扫描结果中存在重复路径，拒绝生成删除计划：{candidate.path}")
        candidate_by_key[key] = candidate

    reasons: list[str] = []
    chosen_keys: set[str] = set()
    raw_selected = list(selected_paths)
    if not raw_selected:
        raise DeleteRejected("请先勾选至少一项候选备份。")
    for raw_path in raw_selected:
        if not isinstance(raw_path, str) or not raw_path:
            reasons.append("勾选项路径无效。")
            continue
        key = _key(raw_path)
        if key not in candidate_by_key:
            reasons.append(f"不在当前扫描结果中，拒绝操作：{raw_path}")
        else:
            chosen_keys.add(key)
    chosen = [
        candidate
        for candidate in scan_result.candidates
        if _key(candidate.path) in chosen_keys
    ]
    for candidate in chosen:
        reasons.extend(_validate_candidate_in_plan(candidate, normalized_tuple))
    if reasons:
        # 去重但保留顺序，并限制提示长度，完整项仍可由界面逐个核对。
        unique = list(dict.fromkeys(reasons))
        message = "未生成删除计划：" + "；".join(unique[:6])
        if len(unique) > 6:
            message += f"；另有 {len(unique) - 6} 个问题"
        raise DeleteRejected(message, unique)
    return DeletePlan(tuple(chosen), normalized_tuple)


def _scan_lstat(path: str) -> os.stat_result:
    return os.lstat(path)


def _scandir(path: str):
    return os.scandir(path)


def _preflight_candidate(
    candidate: BackupCandidate,
    plan: DeletePlan,
    *,
    lstat_func=_scan_lstat,
    scandir_func=_scandir,
) -> None:
    """在实际移动前逐项复核路径、身份、类型、时间和内容，防御扫描后的变化。"""

    if is_protected_broad_path(candidate.path):
        raise DeleteRejected(f"受保护的宽泛或系统路径，拒绝移动：{candidate.path}")
    root = next(
        (item for item in plan.roots if _key(item) == _key(candidate.root)),
        None,
    )
    if root is None or not _strictly_within(candidate.path, root):
        raise DeleteRejected(f"路径不在当前扫描根目录内，拒绝移动：{candidate.path}")
    if not is_local_fixed_drive(root):
        raise DeleteRejected(f"所在位置不是本机固定磁盘，Windows 回收站无法接收：{candidate.path}")
    try:
        ensure_no_reparse_chain(candidate.path)
    except RootRejected as exc:
        raise DeleteRejected(f"路径校验失败：{candidate.path}（{exc}）") from exc
    try:
        current = lstat_func(candidate.path)
    except FileNotFoundError as exc:
        raise DeleteRejected(f"扫描后路径已消失：{candidate.path}") from exc
    except PermissionError as exc:
        raise DeleteRejected(f"权限不足，无法复核：{candidate.path}") from exc
    except OSError as exc:
        raise DeleteRejected(f"无法复核路径：{candidate.path}（{exc.strerror or exc}）") from exc
    if is_reparse_stat(current):
        raise DeleteRejected(f"该项现在是符号链接、目录联接或其他重解析点，拒绝移动：{candidate.path}")
    if candidate.kind is ItemKind.FOLDER:
        if not stat.S_ISDIR(current.st_mode):
            raise DeleteRejected(f"该项已不再是文件夹，请重新扫描：{candidate.path}")
    elif not stat.S_ISREG(current.st_mode):
        raise DeleteRejected(f"该项已不再是普通归档文件，请重新扫描：{candidate.path}")
    if candidate.file_id is None or (
        int(current.st_dev),
        int(current.st_ino),
    ) != candidate.file_id:
        raise DeleteRejected(f"文件身份与扫描时不一致（可能已被替换），请重新扫描：{candidate.path}")
    if candidate.created_at is not None:
        current_created = _creation_timestamp(current)
        if current_created is None or abs(current_created - candidate.created_at) > 1e-3:
            raise DeleteRejected(f"创建时间与扫描时不一致，请重新扫描：{candidate.path}")
    if candidate.modified_at is not None:
        current_modified = _timestamp(current, "st_mtime")
        if current_modified is None or abs(current_modified - candidate.modified_at) > 1e-3:
            raise DeleteRejected(f"修改时间与扫描时不一致，请重新扫描后再决定：{candidate.path}")
    if candidate.kind is ItemKind.FOLDER:
        size = _remeasure_folder_without_links(candidate.path, scandir_func, lstat_func)
        if size != candidate.size_bytes:
            raise DeleteRejected(
                f"文件夹当前大小（{size} 字节）与扫描时（{candidate.size_bytes} 字节）不同，"
                f"请重新扫描后再决定：{candidate.path}"
            )
    elif int(current.st_size) != candidate.size_bytes:
        raise DeleteRejected(
            f"文件大小与扫描时不同，请重新扫描后再决定：{candidate.path}"
        )


def _remeasure_folder_without_links(path: str, scandir_func, lstat_func) -> int:
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            iterator = scandir_func(current)
        except OSError as exc:
            raise DeleteRejected(
                f"扫描后无法读取文件夹内容：{current}（{exc.strerror or exc}）"
            ) from exc
        try:
            with iterator:
                for entry in iterator:
                    item_path = entry.path
                    try:
                        info = lstat_func(item_path)
                    except OSError as exc:
                        raise DeleteRejected(
                            f"扫描后无法读取条目：{item_path}（{exc.strerror or exc}）"
                        ) from exc
                    if is_reparse_stat(info):
                        raise DeleteRejected(
                            f"扫描后该项内部出现符号链接、目录联接或其他重解析点，"
                            f"为安全起见不移动：{item_path}"
                        )
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(item_path)
                    elif stat.S_ISREG(info.st_mode):
                        total += max(0, int(info.st_size))
                    else:
                        raise DeleteRejected(
                            f"扫描后该项内部出现不支持的条目类型，为安全起见不移动：{item_path}"
                        )
        except OSError as exc:
            raise DeleteRejected(
                f"扫描后无法读取文件夹：{current}（{exc.strerror or exc}）"
            ) from exc
    return total


def preflight_candidate(candidate: BackupCandidate, plan: DeletePlan) -> None:
    """公开的只读复核入口；测试可替换底层 lstat/scandir 注入故障。"""

    _preflight_candidate(candidate, plan)


def move_to_recycle_bin(
    plan: DeletePlan,
    *,
    cancel_event: threading.Event | None = None,
    backend: RecycleBackend | None = None,
    on_outcome: OutcomeCallback | None = None,
    lstat_func=_scan_lstat,
    scandir_func=_scandir,
) -> DeletionResult:
    """逐项复核后移到回收站；取消只在两项之间生效，已开始的一项由 Windows 完成。"""

    mover: RecycleBackend = backend or WindowsRecycleBin()
    outcomes: list[DeletionOutcome] = []
    cancelled = False

    def record(outcome: DeletionOutcome) -> None:
        outcomes.append(outcome)
        if on_outcome is not None:
            on_outcome(outcome)

    for candidate in plan.candidates:
        if cancelled or (cancel_event is not None and cancel_event.is_set()):
            cancelled = True
            record(
                DeletionOutcome(
                    candidate,
                    OutcomeStatus.NOT_ATTEMPTED,
                    "操作已取消；没有开始处理这一项，它仍保留在原位置。",
                )
            )
            continue
        try:
            _preflight_candidate(
                candidate,
                plan,
                lstat_func=lstat_func,
                scandir_func=scandir_func,
            )
        except (DeleteRejected, OSError, ValueError) as exc:
            record(DeletionOutcome(candidate, OutcomeStatus.FAILED, str(exc)))
            continue
        except Exception as exc:
            record(
                DeletionOutcome(
                    candidate,
                    OutcomeStatus.FAILED,
                    f"执行前复核出现意外错误：{type(exc).__name__}: {exc}",
                )
            )
            continue
        if cancel_event is not None and cancel_event.is_set():
            # 复核期间用户取消：尚未调用回收站，当前项也可安全地保持不动。
            cancelled = True
            record(
                DeletionOutcome(
                    candidate,
                    OutcomeStatus.NOT_ATTEMPTED,
                    "操作已取消；没有开始处理这一项，它仍保留在原位置。",
                )
            )
            continue
        try:
            recycled_path = mover.move_to_recycle(candidate.path)
        except (RecycleError, OSError) as exc:
            record(DeletionOutcome(candidate, OutcomeStatus.FAILED, str(exc)))
        except Exception as exc:
            record(
                DeletionOutcome(
                    candidate,
                    OutcomeStatus.FAILED,
                    f"回收站操作出现意外错误：{type(exc).__name__}: {exc}",
                )
            )
        else:
            detail = "Windows 已将该候选备份移入回收站。"
            if recycled_path:
                detail += f" 回收站位置：{recycled_path}"
            record(
                DeletionOutcome(
                    candidate,
                    OutcomeStatus.MOVED,
                    detail,
                    recycle_path=recycled_path,
                )
            )
    return DeletionResult(outcomes=outcomes, cancelled=cancelled)
