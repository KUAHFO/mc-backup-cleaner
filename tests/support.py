"""所有测试临时文件都限制在工作区的 .test-tmp 内。"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_TMP = PROJECT_ROOT / ".test-tmp"


def make_test_dir(prefix: str = "case-") -> Path:
    TEST_TMP.mkdir(parents=True, exist_ok=True)
    path = TEST_TMP / f"{prefix}{uuid.uuid4().hex[:10]}"
    path.mkdir()
    return path


def cleanup_test_dir(path: Path) -> None:
    """只清理本测试创建、且明确位于 .test-tmp 下的目录。"""

    resolved = path.resolve()
    allowed = TEST_TMP.resolve()
    if resolved == allowed or allowed not in resolved.parents:
        raise RuntimeError(f"拒绝清理测试目录之外的路径：{path}")
    if resolved.exists():
        shutil.rmtree(resolved)


def temp_workdir(prefix: str = "case-") -> tempfile.TemporaryDirectory[str]:
    TEST_TMP.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix=prefix, dir=TEST_TMP)


def create_junction(link: Path, target: Path) -> None:
    """在测试目录中创建目录联接；它只是假数据，不涉及真实备份。"""

    completed = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0 or not link.exists():
        output = completed.stdout + completed.stderr
        raise RuntimeError(f"无法创建测试用目录联接：{output!r}")


def remove_junction(link: Path) -> None:
    """只移除联接本身；目标目录由 cleanup_test_dir 单独清理。"""

    if os.path.lexists(link):
        os.rmdir(link)
