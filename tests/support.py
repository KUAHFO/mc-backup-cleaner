"""所有测试临时文件都限制在工作区的 .test-tmp 内。"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from mc_backup_cleaner.recycle_bin import RecycleError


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


class FakeRecycleBackend:
    """把假测试项改名进测试目录内的“假回收站”，不调用永久删除，也不碰真实回收站。"""

    def __init__(self, trash_dir: Path, on_move=None) -> None:
        self.trash_dir = trash_dir
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        self.on_move = on_move
        self.calls: list[str] = []
        self.moved: list[tuple[str, str]] = []

    def move_to_recycle(self, path: str) -> str:
        self.calls.append(path)
        target = self.trash_dir / f"fake-trash-{len(self.calls):03d}-{Path(path).name}"
        if target.exists():
            raise RecycleError("测试目标重名")
        os.replace(path, target)
        self.moved.append((path, str(target)))
        if self.on_move is not None:
            self.on_move(path, self)
        return str(target)


class FailingFakeBackend(FakeRecycleBackend):
    def __init__(self, trash_dir: Path, fail_path: str) -> None:
        super().__init__(trash_dir)
        self.fail_path = fail_path

    def move_to_recycle(self, path: str) -> str:
        if os.path.normcase(path) == os.path.normcase(self.fail_path):
            self.calls.append(path)
            raise RecycleError("模拟回收站拒绝：回收站不可用")
        return super().move_to_recycle(path)
