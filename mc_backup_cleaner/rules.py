"""可配置的候选备份识别规则与本地规则文件读写。

识别只做文件名、所在目录与归档扩展名的启发式匹配，不读取或解压归档内容。
"""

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

# 名称像“某一个备份”的文件夹。backups、backup 等常见存储目录在下面的
# backup_container_names 中单独处理，不再作为单个文件夹候选。
DEFAULT_FOLDER_PATTERNS: tuple[str, ...] = (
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
    "备份 *",
    "备份-*",
    "备份_*",
    "备份[0-9]*",
)

# 默认 ZIP/7z 之外，还覆盖 FTB Backups 2、Simple Backups、Textile Backup
# 的可选归档格式。复合扩展名在前，避免较短的 .tar 抢先匹配 .tar.gz。
DEFAULT_ARCHIVE_EXTENSIONS: tuple[str, ...] = (
    ".zip",
    ".7z",
    ".tar.zst",
    ".tar.gz",
    ".tar.bz2",
    ".tar.xz",
    ".sbk",
    ".tar",
)

# 只用于不在已知备份存储目录里的归档；在这些目录里位置本身就是依据。
DEFAULT_ARCHIVE_NAME_PATTERNS: tuple[str, ...] = (
    "*backup*",
    "*back-up*",
    "*备份*",
    "*備份*",
)

# 已知“存放很多备份的容器目录”。这些目录本身不列为候选，而是继续检查
# 内部具体的备份文件/整组备份。simplebackups 与 bkups 有专门的内部规则。
DEFAULT_BACKUP_CONTAINER_NAMES: tuple[str, ...] = (
    "backup",
    "backups",
    "simplebackups",
    "bkups",
    "备份",
)

# 这些目录里放的是模组 jar、资源包、着色器、缓存等，不是本工具要清理的
# 备份归档。命中的子目录整棵跳过，避免把普通压缩文件当成备份。
# versions 不在此列：Forge/NeoForge 等版本隔离会让整个游戏目录位于
# versions/<实例名>/，备份容器（如 versions/<实例名>/backups）必须在其中可见。
DEFAULT_EXCLUDED_DIRECTORY_NAMES: tuple[str, ...] = (
    "mods",
    "resourcepacks",
    "shaderpacks",
    "datapacks",
    "libraries",
    "assets",
    "screenshots",
    "logs",
    "crash-reports",
    ".git",
    "cache",
    ".cache",
)

CONFIG_VERSION = 3
SUPPORTED_CONFIG_VERSIONS = frozenset({1, 2, 3})

# 用于识别“日期/时间命名”的归档或目录，例如：
# 2025-05-06.zip、World_2025-05-06_17-01-02.zip、2025.05.06_17.01.02.zip
TIMESTAMPED_NAME_PATTERN = re.compile(
    r"(?<!\d)(?:19|20)\d{2}(?:[-._]\d{1,2}){2}"
    r"(?:[ _T-](?:[01]?\d|2[0-3])[-._][0-5]?\d(?:[-._][0-5]?\d)?)?(?!\d)"
)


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


def _normalize_name_pattern(value: str, label: str) -> str:
    pattern = value.strip()
    if not pattern:
        raise RuleError(f"{label}不能为空行；请删除多余空行。")
    if pattern in {".", ".."} or any(char in pattern for char in '/\\:"<>|\0'):
        raise RuleError(f"{label}只能写名称或通配符，不能包含路径分隔符：{pattern!r}")
    if _has_unmatched_bracket(pattern):
        raise RuleError(f"{label}的方括号通配符没有配对：{pattern!r}")
    return pattern


def normalize_folder_pattern(value: str) -> str:
    return _normalize_name_pattern(value, "文件夹规则")


def normalize_archive_name_pattern(value: str) -> str:
    return _normalize_name_pattern(value, "归档文件名规则")


def _normalize_directory_name(value: str, label: str) -> str:
    name = value.strip()
    if not name or name in {".", ".."}:
        raise RuleError(f"{label}不能为空或使用相对路径。")
    if any(char in name for char in '/\\:*?"<>|\0') or any(
        char in name for char in "*?[]"
    ):
        raise RuleError(f"{label}只能写单个目录名称，不能包含路径分隔符或通配符：{name!r}")
    return name


def normalize_backup_container_name(value: str) -> str:
    return _normalize_directory_name(value, "备份存储目录名")


def normalize_excluded_directory_name(value: str) -> str:
    return _normalize_directory_name(value, "排除目录名")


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


def is_timestamped_name(name: str) -> bool:
    """只判断名称里是否含日期（可带时间），不判断文件内容。"""

    return TIMESTAMPED_NAME_PATTERN.search(name) is not None


def _split_names(text: str) -> tuple[str, ...]:
    return tuple(piece for piece in re.split(r"[\s,;，；]+", text.strip()) if piece)


def _lines(text: str) -> tuple[str, ...]:
    return tuple(line.strip() for line in text.splitlines() if line.strip())


def rules_from_fields(
    folder_patterns_text: str,
    archive_extensions_text: str,
    *,
    archive_name_patterns_text: str | None = None,
    backup_container_names_text: str | None = None,
    excluded_directory_names_text: str | None = None,
    include_all_archives: bool = False,
) -> BackupRules:
    """从编辑框文本构造规则。可选字段传 None 时沿用默认列表，传空串表示清空。"""

    archive_patterns_text = (
        "\n".join(DEFAULT_ARCHIVE_NAME_PATTERNS)
        if archive_name_patterns_text is None
        else archive_name_patterns_text
    )
    containers_text = (
        ", ".join(DEFAULT_BACKUP_CONTAINER_NAMES)
        if backup_container_names_text is None
        else backup_container_names_text
    )
    excluded_text = (
        ", ".join(DEFAULT_EXCLUDED_DIRECTORY_NAMES)
        if excluded_directory_names_text is None
        else excluded_directory_names_text
    )
    return BackupRules(
        folder_patterns=_lines(folder_patterns_text),
        archive_extensions=_split_names(archive_extensions_text),
        archive_name_patterns=_lines(archive_patterns_text),
        backup_container_names=_split_names(containers_text),
        excluded_directory_names=_split_names(excluded_text),
        include_all_archives=include_all_archives,
    )


def rules_from_text(patterns_text: str, extensions_text: str) -> BackupRules:
    """兼容旧调用；未编辑的新增字段使用默认值。"""

    return rules_from_fields(patterns_text, extensions_text)


@dataclass(frozen=True, slots=True)
class BackupRules:
    """候选备份规则。

    归档是否成为候选取决于所在目录（已知备份容器）、文件名（备份词或日期）
    以及是否开启 ``include_all_archives``。默认不把所有压缩包列为候选。
    """

    folder_patterns: tuple[str, ...] = DEFAULT_FOLDER_PATTERNS
    archive_extensions: tuple[str, ...] = DEFAULT_ARCHIVE_EXTENSIONS
    archive_name_patterns: tuple[str, ...] = DEFAULT_ARCHIVE_NAME_PATTERNS
    backup_container_names: tuple[str, ...] = DEFAULT_BACKUP_CONTAINER_NAMES
    excluded_directory_names: tuple[str, ...] = DEFAULT_EXCLUDED_DIRECTORY_NAMES
    include_all_archives: bool = False

    def __post_init__(self) -> None:
        patterns = _dedupe(normalize_folder_pattern(value) for value in self.folder_patterns)
        extensions = _dedupe(
            normalize_archive_extension(value) for value in self.archive_extensions
        )
        archive_patterns = _dedupe(
            normalize_archive_name_pattern(value) for value in self.archive_name_patterns
        )
        containers = _dedupe(
            normalize_backup_container_name(value) for value in self.backup_container_names
        )
        excluded = _dedupe(
            normalize_excluded_directory_name(value)
            for value in self.excluded_directory_names
        )
        if not isinstance(self.include_all_archives, bool):
            raise RuleError("include_all_archives 必须是 true 或 false。")
        if not patterns and not extensions:
            raise RuleError("至少保留一条文件夹规则或一个压缩包扩展名。")
        object.__setattr__(self, "folder_patterns", patterns)
        object.__setattr__(self, "archive_extensions", extensions)
        object.__setattr__(self, "archive_name_patterns", archive_patterns)
        object.__setattr__(self, "backup_container_names", containers)
        object.__setattr__(self, "excluded_directory_names", excluded)

    def match_folder(self, name: str) -> str | None:
        candidate_name = name.casefold()
        for pattern in self.folder_patterns:
            if fnmatch.fnmatchcase(candidate_name, pattern.casefold()):
                return pattern
        return None

    def match_archive(self, name: str) -> str | None:
        """返回命中的最长归档扩展名；文件夹不经过此方法。"""

        candidate_name = name.casefold()
        for extension in sorted(self.archive_extensions, key=len, reverse=True):
            if len(candidate_name) > len(extension) and candidate_name.endswith(extension):
                return extension
        return None

    def match_archive_name(self, name: str) -> str | None:
        """不在已知备份目录内的归档，必须有备份词或日期命名依据。"""

        candidate_name = name.casefold()
        for pattern in self.archive_name_patterns:
            if fnmatch.fnmatchcase(candidate_name, pattern.casefold()):
                return pattern
        if is_timestamped_name(name):
            return "日期/时间命名"
        return None

    def container_kind(self, name: str) -> str | None:
        """已知备份存储目录的种类：backups（通用）、simplebackups、bkups。"""

        folded = name.casefold()
        if folded not in {value.casefold() for value in self.backup_container_names}:
            return None
        if folded == "simplebackups":
            return "simplebackups"
        if folded == "bkups":
            return "bkups"
        return "backups"

    def is_excluded_directory(self, name: str) -> bool:
        folded = name.casefold()
        return folded in {value.casefold() for value in self.excluded_directory_names}

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CONFIG_VERSION,
            "folder_patterns": list(self.folder_patterns),
            "archive_extensions": list(self.archive_extensions),
            "archive_name_patterns": list(self.archive_name_patterns),
            "backup_container_names": list(self.backup_container_names),
            "excluded_directory_names": list(self.excluded_directory_names),
            "include_all_archives": self.include_all_archives,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "BackupRules":
        if not isinstance(data, dict):
            raise RuleError("规则文件的顶层必须是 JSON 对象。")
        version = data.get("version", CONFIG_VERSION)
        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version not in SUPPORTED_CONFIG_VERSIONS
        ):
            raise RuleError("规则文件版本不受支持。")

        def string_list(key: str, default: tuple[str, ...]) -> list[str]:
            raw = data.get(key, list(default))
            if not isinstance(raw, list) or not all(isinstance(value, str) for value in raw):
                raise RuleError(f"{key} 必须是字符串数组。")
            return raw

        raw_include_all = data.get("include_all_archives", False)
        if not isinstance(raw_include_all, bool):
            raise RuleError("include_all_archives 必须是 true 或 false。")
        raw_excluded = string_list(
            "excluded_directory_names", DEFAULT_EXCLUDED_DIRECTORY_NAMES
        )
        if version < 3:
            # v1.1.0 的默认规则误把 versions 整棵跳过，保存的 v2 配置也带上了它。
            # 升级时移除该默认排除项；v3 起用户显式写回的 versions 会保留。
            raw_excluded = [
                value for value in raw_excluded if value.casefold() != "versions"
            ]
        return cls(
            tuple(string_list("folder_patterns", DEFAULT_FOLDER_PATTERNS)),
            tuple(string_list("archive_extensions", DEFAULT_ARCHIVE_EXTENSIONS)),
            tuple(string_list("archive_name_patterns", DEFAULT_ARCHIVE_NAME_PATTERNS)),
            tuple(string_list("backup_container_names", DEFAULT_BACKUP_CONTAINER_NAMES)),
            tuple(raw_excluded),
            raw_include_all,
        )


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
