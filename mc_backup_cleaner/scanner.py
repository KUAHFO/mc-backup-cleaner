"""只读、可取消、不跟随链接的候选备份扫描器。"""

from __future__ import annotations

import math
import os
import re
import stat
import threading
from collections.abc import Callable, Iterable
from typing import Any

from .models import BackupCandidate, ItemKind, ScanIssue, ScanResult
from .rules import BackupRules, is_timestamped_name, kind_for_extension
from .safety import REPARSE_POINT_ATTRIBUTE, RootRejected, normalize_scan_root

CandidateCallback = Callable[[BackupCandidate], None]
IssueCallback = Callable[[ScanIssue], None]
ProgressCallback = Callable[[int], None]

# 扫描上下文。已知备份存储目录本身是容器，不作为单个候选；内部具体备份
# 才逐项列出。Simple Backups 的新版链目录和 Bkups 的分类目录有专门处理。
CTX_NONE = "none"
CTX_BACKUPS = "backups"
CTX_SIMPLE = "simplebackups"
CTX_BKUPS_ROOT = "bkups_root"
CTX_BKUPS_TYPE = "bkups_type"
CTX_ARCHIVE_CONTAINERS = {CTX_BACKUPS, CTX_SIMPLE, CTX_BKUPS_TYPE}
_SIMPLE_CHAIN_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")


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


def modpack_from_path(path: str) -> str | None:
    """从完整路径的 versions/<名称>/ 片段识别来源整合包，不读取其他文件。"""

    try:
        parts = os.path.normpath(path).split(os.sep)
    except (TypeError, ValueError):
        return None
    # 需要 versions 后面至少还有“实例名”和候选自身的路径分量。
    for index in range(len(parts) - 2):
        part = parts[index]
        if part.casefold() == "versions":
            name = parts[index + 1]
            if name and name not in {".", ".."}:
                return name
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

    扫描根目录本身不会成为候选。默认只有以下情况列为候选：

    * 位于已知备份存储目录内的已配置归档文件；
    * 位于已知备份目录内、名称为日期/时间的目录格式备份；
    * 普通位置的文件名命中备份词或日期/时间命名规则的归档；
    * 名称匹配备份规则的普通文件夹（整个文件夹作为一项）。

    排除目录内的普通归档默认不列为候选。``include_all_archives`` 可恢复旧的
    “所有已配置扩展名的归档都列出”行为，供确实想全量查看的用户显式开启。
    ``scandir_func`` 和 ``lstat_func`` 仅用于测试故障注入。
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
        all_mode = self.rules.include_all_archives
        root_kind = None if all_mode else self.rules.container_kind(os.path.basename(root))
        root_context = CTX_NONE
        root_label = ""
        if root_kind is not None:
            root_context = CTX_BKUPS_ROOT if root_kind == "bkups" else root_kind
            root_label = os.path.basename(root)
        stack: list[tuple[str, str, str]] = [(root, root_context, root_label)]
        while stack:
            if _event_is_set(cancel_event):
                result.cancelled = True
                return
            current, context, context_label = stack.pop()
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
                            name = entry.name
                            if context == CTX_BKUPS_ROOT:
                                if name.casefold() in {"manual", "auto", "exit"}:
                                    stack.append((path, CTX_BKUPS_TYPE, name))
                                continue

                            if context == CTX_NONE:
                                if not all_mode and self.rules.is_excluded_directory(name):
                                    # mods、resourcepacks、libraries、.git 等整棵跳过。
                                    continue
                                if not all_mode:
                                    kind = self.rules.container_kind(name)
                                    if kind is not None:
                                        child_context = (
                                            CTX_BKUPS_ROOT if kind == "bkups" else kind
                                        )
                                        stack.append((path, child_context, name))
                                        continue
                                rule_basis: str | None = None
                                pattern = self.rules.match_folder(name)
                                if pattern is not None:
                                    rule_basis = f"文件夹名匹配规则 {pattern!r}"
                                else:
                                    stack.append((path, context, context_label))
                                    continue
                            elif context == CTX_SIMPLE:
                                if _SIMPLE_CHAIN_DIR_RE.fullmatch(name):
                                    rule_basis = (
                                        f"位于 Simple Backups 目录 {context_label!r} 内的"
                                        "时间戳备份链目录（整组，不拆散分片）"
                                    )
                                else:
                                    stack.append((path, context, context_label))
                                    continue
                            elif context == CTX_BACKUPS:
                                pattern = self.rules.match_folder(name)
                                if pattern is not None:
                                    rule_basis = f"文件夹名匹配规则 {pattern!r}"
                                elif is_timestamped_name(name):
                                    rule_basis = (
                                        f"位于备份目录 {context_label!r} 内的日期/时间命名目录"
                                        "（可能是目录格式备份）"
                                    )
                                else:
                                    stack.append((path, context, context_label))
                                    continue
                            elif context == CTX_BKUPS_TYPE:
                                pattern = self.rules.match_folder(name)
                                if pattern is not None:
                                    rule_basis = f"文件夹名匹配规则 {pattern!r}"
                                elif is_timestamped_name(name):
                                    rule_basis = (
                                        f"位于 Bkups 的 {context_label} 备份目录内的"
                                        "日期/时间命名目录（可能是目录格式备份）"
                                    )
                                else:
                                    stack.append((path, context, context_label))
                                    continue
                            else:
                                stack.append((path, context, context_label))
                                continue
                            assert rule_basis is not None
                            measured = self._measure_folder(
                                path,
                                root,
                                info,
                                rule_basis,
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
                            if context == CTX_BKUPS_ROOT and not all_mode:
                                # Bkups 只把 Manual / Auto / Exit 作为备份区域；
                                # bkups 根下的其他文件不是本工具的候选项。
                                continue
                            if all_mode:
                                basis = f"已开启“列出所有归档文件” · 扩展名 {extension}"
                            elif context == CTX_BACKUPS:
                                basis = f"位于备份目录 {context_label!r} 内（按位置）"
                                path_parts = {
                                    part.casefold()
                                    for part in os.path.normpath(current).split(os.sep)
                                }
                                if path_parts & {"differential", "incremental"}:
                                    basis += "；差分/增量集合可能依赖同组其他文件"
                            elif context == CTX_SIMPLE:
                                basis = (
                                    f"位于 Simple Backups 目录 {context_label!r} 内（按位置）"
                                )
                            elif context == CTX_BKUPS_TYPE:
                                basis = (
                                    f"位于 Bkups 的 {context_label} 备份目录内（按位置）"
                                    "；差分备份可能依赖同组其他文件"
                                )
                            else:
                                name_match = self.rules.match_archive_name(entry.name)
                                if name_match is None:
                                    continue
                                if name_match == "日期/时间命名":
                                    basis = "文件名符合日期/时间命名（按名称）"
                                else:
                                    basis = f"文件名匹配备份规则 {name_match!r}"
                            candidate = BackupCandidate(
                                path=path,
                                name=entry.name,
                                kind=kind_for_extension(extension),
                                size_bytes=max(0, int(info.st_size)),
                                size_complete=True,
                                created_at=_creation_timestamp(info),
                                modified_at=_timestamp(info, "st_mtime"),
                                matched_rule=basis,
                                root=root,
                                contains_links=False,
                                file_id=(int(info.st_dev), int(info.st_ino)),
                                modpack=modpack_from_path(path),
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
            modpack=modpack_from_path(path),
        )
