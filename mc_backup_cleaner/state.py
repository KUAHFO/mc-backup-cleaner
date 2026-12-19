"""只在本机保存的窗口状态：记住用户明确添加过的扫描根目录。

状态文件与规则文件分开，避免保存规则时意外丢掉根目录。它不保存勾选、
扫描结果或任何备份内容，也不会触发自动扫描。
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

STATE_VERSION = 1
STATE_FILENAME = "app-state.json"


class StateError(ValueError):
    """本地根目录记忆文件无法读取或保存。"""


def state_path_for_config(config_path: os.PathLike[str] | str) -> Path:
    """状态文件放在规则文件同一目录，--config 演示/测试时不会写到默认 APPDATA。"""

    return Path(config_path).parent / STATE_FILENAME


def load_scan_roots(path: os.PathLike[str] | str) -> list[str]:
    state_path = Path(path)
    if not state_path.exists():
        return []
    try:
        raw: Any = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise StateError(f"无法读取根目录记忆文件 {state_path}：{exc}") from exc
    if not isinstance(raw, dict):
        raise StateError("根目录记忆文件的顶层必须是 JSON 对象。")
    version = raw.get("version")
    if isinstance(version, bool) or version != STATE_VERSION:
        raise StateError("根目录记忆文件版本不受支持。")
    roots = raw.get("scan_roots")
    if not isinstance(roots, list) or not all(
        isinstance(value, str) and value.strip() for value in roots
    ):
        raise StateError("scan_roots 必须是字符串数组。")
    return list(roots)


def save_scan_roots(
    path: os.PathLike[str] | str, roots: Iterable[str]
) -> None:
    state_path = Path(path)
    values = list(roots)
    if not all(isinstance(value, str) and value.strip() for value in values):
        raise StateError("扫描根目录必须是非空路径文本。")
    payload = (
        json.dumps(
            {"version": STATE_VERSION, "scan_roots": values},
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    temp_name: str | None = None
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=state_path.parent,
            prefix=f".{state_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, state_path)
        temp_name = None
    except OSError as exc:
        raise StateError(f"无法保存根目录记忆文件 {state_path}：{exc}") from exc
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass

