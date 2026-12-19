"""扫描根目录与受保护路径的只读检查。

这里只回答“这个路径能否作为扫描根目录”。删除前的重新校验在
``deletion`` 模块中完成，二者使用同一套受保护位置定义。
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass

REPARSE_POINT_ATTRIBUTE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_SYSTEM_COMPONENT_NAMES = frozenset(
    {"$recycle.bin", "system volume information", "windows.old"}
)


class RootRejected(ValueError):
    """不能把给定路径用作扫描根目录。"""

    def __init__(self, message: str, code: str = "root_invalid") -> None:
        super().__init__(message)
        self.code = code


def is_reparse_stat(stat_result: os.stat_result) -> bool:
    """符号链接、目录联接或其他重解析点都不应被跟随。"""

    return stat.S_ISLNK(stat_result.st_mode) or bool(
        getattr(stat_result, "st_file_attributes", 0) & REPARSE_POINT_ATTRIBUTE
    )


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _is_within(path: str, base: str) -> bool:
    try:
        return os.path.commonpath((_norm(path), _norm(base))) == _norm(base)
    except ValueError:
        # 不同盘符或 UNC 路径无法比较。
        return False


@dataclass(frozen=True)
class ProtectedLocations:
    """宽泛或系统位置；Windows / Program Files 的整棵子树都不允许操作。"""

    trees: tuple[str, ...]
    profile_parent: str
    home: str


def protected_locations() -> ProtectedLocations:
    system_drive = os.environ.get("SystemDrive", "").strip() or "C:"
    system_drive = system_drive.rstrip("\\/")
    windows_dir = (
        os.environ.get("SystemRoot")
        or os.environ.get("WINDIR")
        or os.path.join(system_drive + os.sep, "Windows")
    )
    program_dirs = {
        value
        for value in (
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("ProgramW6432"),
            os.path.join(system_drive + os.sep, "Program Files"),
            os.path.join(system_drive + os.sep, "Program Files (x86)"),
        )
        if value
    }
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return ProtectedLocations(
        trees=tuple(sorted({os.path.normpath(windows_dir), *map(os.path.normpath, program_dirs)}, key=str.casefold)),
        profile_parent=os.path.dirname(os.path.normpath(home)),
        home=os.path.normpath(home),
    )


def is_protected_broad_path(
    path: str, locations: ProtectedLocations | None = None
) -> bool:
    """判断路径是否本身属于宽泛/系统位置，供扫描和删除共同使用。

    用户主目录的后代（例如其 AppData 下的 Minecraft 备份）是允许操作的；
    但主目录本身、其他用户配置目录本身、Windows 与 Program Files 的
    任何后代都会被拒绝。
    """

    try:
        absolute = os.path.normpath(os.path.abspath(path))
    except (OSError, ValueError):
        return True
    locations = locations or protected_locations()
    normalized = _norm(absolute)
    drive, tail = os.path.splitdrive(absolute)
    if not drive and not tail:
        return True
    # 盘符根目录、UNC 共享根目录，以及其上的“我的电脑”类根路径。
    root = drive + os.sep
    if normalized == _norm(root):
        return True
    if not tail.strip("\\/"):
        return True
    parts = [part.casefold() for part in absolute.replace("/", "\\").split("\\") if part]
    if any(part in _SYSTEM_COMPONENT_NAMES for part in parts[1:]):
        return True
    for tree in locations.trees:
        if _is_within(absolute, tree):
            return True
    profile_parent = os.path.normpath(locations.profile_parent)
    parent = os.path.dirname(absolute)
    if normalized == _norm(locations.home):
        return True
    if normalized == _norm(profile_parent):
        return True
    # C:\Users 或当前用户配置目录的直接子项（当前用户、Public、Default 等）。
    if os.path.normcase(os.path.dirname(os.path.normpath(absolute))) == os.path.normcase(profile_parent):
        return True
    if os.path.normcase(os.path.dirname(absolute)) == os.path.normcase(profile_parent):
        return True
    # 不是系统盘上的标准 Windows 目录时，profile 的上级也应被保护。
    if parent == os.path.dirname(profile_parent) and normalized == _norm(profile_parent):
        return True
    return False


def ensure_no_reparse_chain(absolute: str) -> None:
    """逐级检查从盘符根到给定绝对路径的每一层，不跟随重解析点。"""

    drive, tail = os.path.splitdrive(absolute)
    current = drive + os.sep if drive else os.sep
    for part in [item for item in tail.replace("/", "\\").split("\\") if item]:
        current = os.path.join(current, part)
        try:
            info = os.lstat(current)
        except FileNotFoundError as exc:
            raise RootRejected(f"路径不存在：{current}", "root_not_found") from exc
        except PermissionError as exc:
            raise RootRejected(f"权限不足，无法检查路径：{current}", "permission_denied") from exc
        except OSError as exc:
            raise RootRejected(f"无法检查路径 {current}：{exc.strerror or exc}", "root_invalid") from exc
        if is_reparse_stat(info):
            raise RootRejected(
                f"路径包含符号链接、目录联接或其他重解析点，已拒绝：{current}",
                "root_reparse",
            )


def normalize_scan_root(raw_path: str) -> str:
    """验证并规范化一个用户选择的扫描根目录，不读取目录内容。"""

    if not isinstance(raw_path, str) or not raw_path.strip():
        raise RootRejected("请先选择扫描根目录。", "root_invalid")
    try:
        absolute = os.path.normpath(os.path.abspath(os.path.expandvars(os.path.expanduser(raw_path.strip()))))
    except (OSError, ValueError) as exc:
        raise RootRejected(f"路径格式不正确：{exc}", "root_invalid") from exc
    if is_protected_broad_path(absolute):
        raise RootRejected(
            "为降低误操作风险，不能选择盘符根目录、Windows、Program Files、"
            "用户主目录或回收站等宽泛路径作为扫描根目录。请选择更具体的文件夹。",
            "protected_path",
        )
    try:
        info = os.lstat(absolute)
    except FileNotFoundError as exc:
        raise RootRejected(f"路径不存在：{absolute}", "root_not_found") from exc
    except PermissionError as exc:
        raise RootRejected(f"权限不足，无法访问：{absolute}", "permission_denied") from exc
    except OSError as exc:
        raise RootRejected(f"无法访问 {absolute}：{exc.strerror or exc}", "root_unreadable") from exc
    if is_reparse_stat(info):
        raise RootRejected(
            f"不能选择符号链接、目录联接或其他重解析点：{absolute}", "root_reparse"
        )
    if not stat.S_ISDIR(info.st_mode):
        raise RootRejected(f"所选路径不是文件夹：{absolute}", "root_not_directory")
    ensure_no_reparse_chain(absolute)
    return absolute
