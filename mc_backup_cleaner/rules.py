"""可配置的候选备份识别规则与本地规则文件读写。"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .models import ItemKind

DEFAULT_FOLDER_PATTERNS: tuple[str, ...] = (
    "backup",
    "backups",
    "backup-*",
    "backup_*",
    "backup[0-9]*",
    "backups-*",
    "backups_*",
    "*-backup",
    "*-backups",
    "*_backup",
    "*_backups",
    "*-backup-*",
    "*_backup_*",
    "mc-backup",
    "mc-backups",
    "mcbackup",
    "mcbackups",
    "minecraft-backup",
    "minecraft-backups",
    "minecraft_backup",
    "minecraft_backups",
    "world-backup",
    "world-backups",
    "world_backup",
    "world_backups",
    "saves-backup",
    "saves-backups",
    "saves_backup",
    "saves_backups",
    "modpack-backup",
    "modpack-backups",
    "modpack_backup",
    "modpack_backups",
    "备份",
    "备份*",
)

DEFAULT_ARCHIVE_EXTENSIONS: tuple[str, ...] = (".zip", ".7z")
CONFIG_VERSION = 1


class RuleError(ValueError):
    """规则内容不合法。"""


def _dedupe(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = value.casefold()
        if key not in seen:
            seen.add(key)
            result.append(value)
    return tuple(result)


def normalize_folder_pattern(value: str) -> str:
    pattern = value.strip()
    if not pattern:
        raise RuleError("文件夹规则不能为空行；请删除多余空行。")
    if pattern in {".", ".."} or any(char in pattern for char in '/\\:"<>|\0'):
        raise RuleError(f"文件夹规则只能写名称或通配符，不能包含路径分隔符：{pattern!r}")
    if _has_unmatched_bracket(pattern):
        raise RuleError(f"文件夹通配符的方括号没有配对：{pattern!r}")
    return pattern


def _has_unmatched_bracket(pattern: str) -> bool:
    """拒绝明显写坏的方括号通配符，避免用户误以为规则生效。"""

    stripped = pattern
    while "[" in stripped:
        start = stripped.index("[")
        end = stripped.find("]", start + 1)
        if end < 0:
            return True
        stripped = stripped[end + 1 :]
    return "]" in stripped


def normalize_archive_extension(value: str) -> str:
    extension = value.strip().casefold()
    if not extension:
        raise RuleError("压缩包扩展名不能为空。")
    if not extension.startswith("."):
        extension = "." + extension
    if len(extension) < 2 or any(char in extension for char in '/\\:*?"<>|\0 \t\r\n'):
        raise RuleError(f"压缩包扩展名格式不正确：{value!r}")
    if extension == "." * len(extension):
        raise RuleError(f"压缩包扩展名格式不正确：{value!r}")
    return extension


def kind_for_extension(extension: str) -> ItemKind:
    normalized = extension.casefold()
    if normalized == ".zip":
        return ItemKind.ZIP
    if normalized == ".7z":
        return ItemKind.SEVEN_ZIP
    return ItemKind.ARCHIVE


def rules_from_text(patterns_text: str, extensions_text: str) -> BackupRules:
    """解析规则编辑框文字；空行忽略，扩展名可用空白、逗号或分号分隔。"""

    patterns = tuple(line.strip() for line in patterns_text.splitlines() if line.strip())
    extensions = tuple(
        piece
        for piece in re.split(r"[\s,;，；]+", extensions_text.strip())
        if piece
    )
    if not patterns and not extensions:
        raise RuleError("请至少保留一条文件夹规则或一个压缩包扩展名。")
    return BackupRules(patterns, extensions)


@dataclass(frozen=True, slots=True)
class BackupRules:
    """默认只按文件夹名称/通配符和归档扩展名识别候选备份。"""

    folder_patterns: tuple[str, ...] = DEFAULT_FOLDER_PATTERNS
    archive_extensions: tuple[str, ...] = DEFAULT_ARCHIVE_EXTENSIONS

    def __post_init__(self) -> None:
        patterns = _dedupe(normalize_folder_pattern(value) for value in self.folder_patterns)
        extensions = _dedupe(
            normalize_archive_extension(value) for value in self.archive_extensions
        )
        if not patterns and not extensions:
            raise RuleError("至少保留一条文件夹规则或一个压缩包扩展名。")
        object.__setattr__(self, "folder_patterns", patterns)
        object.__setattr__(self, "archive_extensions", extensions)

    def match_folder(self, name: str) -> str | None:
        candidate_name = name.casefold()
        for pattern in self.folder_patterns:
            if fnmatch.fnmatchcase(candidate_name, pattern.casefold()):
                return pattern
        return None

    def match_archive(self, name: str) -> str | None:
        candidate_name = name.casefold()
        for extension in self.archive_extensions:
            if len(candidate_name) > len(extension) and candidate_name.endswith(extension):
                return extension
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CONFIG_VERSION,
            "folder_patterns": list(self.folder_patterns),
            "archive_extensions": list(self.archive_extensions),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "BackupRules":
        if not isinstance(data, dict):
            raise RuleError("规则文件的顶层必须是 JSON 对象。")
        if "version" in data and data["version"] != CONFIG_VERSION:
            raise RuleError("规则文件版本不受支持。")
        raw_patterns = data.get("folder_patterns", list(DEFAULT_FOLDER_PATTERNS))
        raw_extensions = data.get("archive_extensions", list(DEFAULT_ARCHIVE_EXTENSIONS))
        if not isinstance(raw_patterns, list) or not all(
            isinstance(value, str) for value in raw_patterns
        ):
            raise RuleError("folder_patterns 必须是字符串数组。")
        if not isinstance(raw_extensions, list) or not all(
            isinstance(value, str) for value in raw_extensions
        ):
            raise RuleError("archive_extensions 必须是字符串数组。")
        return cls(tuple(raw_patterns), tuple(raw_extensions))


def default_config_path() -> Path:
    """用户保存规则时的默认位置；只在用户保存规则时创建。"""

    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".config"
    return base / "MCBackupCleaner" / "settings.json"


def load_rules(path: os.PathLike[str] | str) -> BackupRules:
    config_path = Path(path)
    if not config_path.exists():
        return BackupRules()
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuleError(f"无法读取规则文件 {config_path}：{exc}") from exc
    return BackupRules.from_dict(raw)


def save_rules(path: os.PathLike[str] | str, rules: BackupRules) -> None:
    """在规则文件所在目录写临时文件后原子替换；不会保存扫描根目录。"""

    config_path = Path(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(rules.to_dict(), ensure_ascii=False, indent=2) + "\n"
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=config_path.parent,
            prefix=f".{config_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, config_path)
        temp_name = None
    except OSError as exc:
        raise RuleError(f"无法保存规则文件 {config_path}：{exc}") from exc
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
