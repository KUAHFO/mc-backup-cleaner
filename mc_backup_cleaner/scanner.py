"""只读、可取消、不跟随链接的候选备份扫描器。"""

from __future__ import annotations

import math
import os
import stat
import threading
from collections.abc import Callable, Iterable
from typing import Any

from .models import BackupCandidate, ItemKind, ScanIssue, ScanResult
from .rules import BackupRules, kind_for_extension
from .safety import REPARSE_POINT_ATTRIBUTE, RootRejected, normalize_scan_root

CandidateCallback = Callable[[BackupCandidate], None]
IssueCallback = Callable[[ScanIssue], None]
ProgressCallback = Callable[[int], None]


def _event_is_set(cancel_event: threading.Event | None) -> bool:
    return cancel_event is not None and cancel_event.is_set()


def _timestamp(stat_result: os.stat_result, attribute: str) -> float | None:
    raw = getattr(stat_result, attribute, None)
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if value <= 0 or not math.isfinite(value):
        return None
    return value


def _creation_timestamp(stat_result: os.stat_result) -> float | None:
    """读取目录/文件自身的 Windows 创建时间；拿不到就返回 None。"""

    if hasattr(stat_result, "st_birthtime"):
        return _timestamp(stat_result, "st_birthtime")
    if os.name == "nt":
        # Python 3.11 在 Windows 上把创建时间放在 st_ctime；新版本用 st_birthtime。
        return _timestamp(stat_result, "st_ctime")
    return None


def _issue_for_oserror(error: OSError, path: str, *, while_measuring: bool = False) -> ScanIssue:
    if isinstance(error, PermissionError):
        return ScanIssue(
            path=path,
            code="permission_denied",
            detail="权限不足，无法读取；已报告并继续扫描其余路径。",
        )
    if isinstance(error, FileNotFoundError):
        return ScanIssue(
            path=path,
            code="not_found",
            detail="路径不存在或扫描时已消失；已报告并继续。",
        )
    if isinstance(error, NotADirectoryError):
        return ScanIssue(
            path=path,
            code="not_found",
            detail="路径已不是文件夹或已消失；已报告并继续。",
        )
    reason = error.strerror or type(error).__name__
    if while_measuring:
        detail = f"无法继续统计此路径的大小：{reason}；已标记为大小不完整并继续。"
    else:
        detail = f"无法访问：{reason}；已报告并继续扫描其余路径。"
    return ScanIssue(path=path, code="access_error", detail=detail)


class BackupScanner:
    """对用户明确选择的根目录执行只读扫描。

    扫描根目录本身不会成为候选，只有它下面的后代才会被识别。这样即使用户
    选择了名为 ``backups`` 的文件夹，也能逐个查看内部的备份，而不是把整个
    根目录当成一项。``scandir_func`` 和 ``lstat_func`` 仅用于测试故障注入。
    """

    def __init__(
        self,
        rules: BackupRules | None = None,
        *,
        scandir_func: Callable[[str], Any] | None = None,
        lstat_func: Callable[[str], os.stat_result] | None = None,
    ) -> None:
        self.rules = rules or BackupRules()
        self._scandir = scandir_func or os.scandir
        self._lstat = lstat_func or os.lstat

    def scan(
        self,
        roots: Iterable[str],
        cancel_event: threading.Event | None = None,
        *,
        on_candidate: CandidateCallback | None = None,
        on_issue: IssueCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> ScanResult:
        result = ScanResult()
        accepted_roots: list[str] = []
        seen: set[str] = set()
        for raw_root in roots:
            if _event_is_set(cancel_event):
                result.cancelled = True
                break
            try:
                root = normalize_scan_root(str(raw_root))
            except RootRejected as exc:
                raw_text = str(raw_root)
                try:
                    raw_text = os.path.abspath(raw_text)
                except (OSError, ValueError):
                    pass
                self._report(result, ScanIssue(path=raw_text, code=exc.code, detail=str(exc)), on_issue)
                continue
            key = os.path.normcase(root)
            if key in seen:
                continue
            seen.add(key)
            accepted_roots.append(root)
        result.roots = tuple(accepted_roots)
        for root in accepted_roots:
            if _event_is_set(cancel_event):
                result.cancelled = True
                break
            self._scan_root(
                root,
                result,
                cancel_event,
                on_candidate,
                on_issue,
                on_progress,
            )
            if _event_is_set(cancel_event):
                result.cancelled = True
                break
        if on_progress is not None:
            on_progress(result.scanned_entries)
        if result.cancelled:
            result.completed = False
        return result

    def _report(
        self, result: ScanResult, issue: ScanIssue, callback: IssueCallback | None
    ) -> None:
        result.issues.append(issue)
        if callback is not None:
            callback(issue)

    def _progress(self, result: ScanResult, callback: ProgressCallback | None) -> None:
        if callback is not None and (result.scanned_entries <= 1 or result.scanned_entries % 64 == 0):
            callback(result.scanned_entries)

    def _scan_root(
        self,
        root: str,
        result: ScanResult,
        cancel_event: threading.Event | None,
        on_candidate: CandidateCallback | None,
        on_issue: IssueCallback | None,
        on_progress: ProgressCallback | None,
    ) -> None:
        stack = [root]
        while stack:
            if _event_is_set(cancel_event):
                result.cancelled = True
                return
            current = stack.pop()
            try:
                iterator = self._scandir(current)
            except OSError as exc:
                self._report(result, _issue_for_oserror(exc, current), on_issue)
                continue
            try:
                with iterator:
                    for entry in iterator:
                        if _event_is_set(cancel_event):
                            result.cancelled = True
                            return
                        path = entry.path
                        result.scanned_entries += 1
                        try:
                            info = self._lstat(path)
                        except OSError as exc:
                            self._report(result, _issue_for_oserror(exc, path), on_issue)
                            self._progress(result, on_progress)
                            continue
                        self._progress(result, on_progress)
                        if (
                            stat.S_ISLNK(info.st_mode)
                            or bool(getattr(info, "st_file_attributes", 0) & REPARSE_POINT_ATTRIBUTE)
                        ):
                            self._report(
                                result,
                                ScanIssue(
                                    path=path,
                                    code="skipped_link",
                                    detail="符号链接、目录联接或其他重解析点：未跟随，也未计入候选大小。",
                                ),
                                on_issue,
                            )
                            continue
                        mode = info.st_mode
                        if stat.S_ISDIR(mode):
                            pattern = self.rules.match_folder(entry.name)
                            if pattern is None:
                                stack.append(path)
                                continue
                            measured = self._measure_folder(
                                path,
                                root,
                                info,
                                f"文件夹名匹配规则 {pattern!r}",
                                result,
                                cancel_event,
                                on_issue,
                                on_progress,
                            )
                            if measured is None:
                                result.cancelled = True
                                return
                            candidate = measured
                        elif stat.S_ISREG(mode):
                            extension = self.rules.match_archive(entry.name)
                            if extension is None:
                                continue
                            candidate = BackupCandidate(
                                path=path,
                                name=entry.name,
                                kind=kind_for_extension(extension),
                                size_bytes=max(0, int(info.st_size)),
                                size_complete=True,
                                created_at=_creation_timestamp(info),
                                modified_at=_timestamp(info, "st_mtime"),
                                matched_rule=f"扩展名 {extension}",
                                root=root,
                                contains_links=False,
                                file_id=(int(info.st_dev), int(info.st_ino)),
                            )
                        else:
                            # 设备、管道等特殊条目不是备份。
                            continue
                        if _event_is_set(cancel_event):
                            result.cancelled = True
                            return
                        result.candidates.append(candidate)
                        if on_candidate is not None:
                            on_candidate(candidate)
            except OSError as exc:
                self._report(result, _issue_for_oserror(exc, current), on_issue)

    def _measure_folder(
        self,
        path: str,
        root: str,
        folder_info: os.stat_result,
        matched_rule: str,
        result: ScanResult,
        cancel_event: threading.Event | None,
        on_issue: IssueCallback | None,
        on_progress: ProgressCallback | None,
    ) -> BackupCandidate | None:
        """递归汇总文件夹大小。返回 None 表示扫描被取消。"""

        size = 0
        complete = True
        contains_links = False
        stack = [path]
        while stack:
            if _event_is_set(cancel_event):
                return None
            current = stack.pop()
            try:
                iterator = self._scandir(current)
            except OSError as exc:
                complete = False
                self._report(result, _issue_for_oserror(exc, current, while_measuring=True), on_issue)
                continue
            try:
                with iterator:
                    for entry in iterator:
                        if _event_is_set(cancel_event):
                            return None
                        item_path = entry.path
                        result.scanned_entries += 1
                        try:
                            info = self._lstat(item_path)
                        except OSError as exc:
                            complete = False
                            self._report(
                                result,
                                _issue_for_oserror(exc, item_path, while_measuring=True),
                                on_issue,
                            )
                            self._progress(result, on_progress)
                            continue
                        self._progress(result, on_progress)
                        if (
                            stat.S_ISLNK(info.st_mode)
                            or bool(getattr(info, "st_file_attributes", 0) & REPARSE_POINT_ATTRIBUTE)
                        ):
                            contains_links = True
                            self._report(
                                result,
                                ScanIssue(
                                    path=item_path,
                                    code="skipped_link",
                                    detail="备份内部含符号链接、目录联接或其他重解析点：未跟随，也未计入大小。",
                                ),
                                on_issue,
                            )
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            stack.append(item_path)
                        elif stat.S_ISREG(info.st_mode):
                            size += max(0, int(info.st_size))
            except OSError as exc:
                complete = False
                self._report(result, _issue_for_oserror(exc, current, while_measuring=True), on_issue)
        if _event_is_set(cancel_event):
            return None
        return BackupCandidate(
            path=path,
            name=os.path.basename(path),
            kind=ItemKind.FOLDER,
            size_bytes=size,
            size_complete=complete,
            created_at=_creation_timestamp(folder_info),
            modified_at=_timestamp(folder_info, "st_mtime"),
            matched_rule=matched_rule,
            root=root,
            contains_links=contains_links,
            file_id=(int(folder_info.st_dev), int(folder_info.st_ino)),
        )
