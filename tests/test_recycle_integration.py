"""可选的 Windows 原生回收站集成测试：只在显式设置环境变量时运行。

它只操作工作区 .test-tmp 里新建的假文件/假文件夹，并在结束后从回收站
还原这些假项、移除仅属于这些假项的元数据。不会清理或改动已有回收站内容。
"""

from __future__ import annotations

import ctypes
import os
import struct
import unittest
from ctypes import wintypes
from pathlib import Path

from mc_backup_cleaner.deletion import (
    OutcomeStatus,
    build_delete_plan,
    move_to_recycle_bin,
)
from mc_backup_cleaner.recycle_bin import WindowsRecycleBin
from mc_backup_cleaner.scanner import BackupScanner

from tests.support import cleanup_test_dir, make_test_dir

ENABLE_NATIVE = os.environ.get("MC_BACKUP_CLEANER_RECYCLE_INTEGRATION") == "1"


def _current_user_sid() -> str:
    """仅用于定位当前用户自己的回收站目录，不读取其他用户的目录。"""

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        needed = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, 1, buffer, needed.value, ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid_pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        sid_text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid_pointer, ctypes.byref(sid_text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return str(sid_text.value)
        finally:
            kernel32.LocalFree(sid_text)
    finally:
        kernel32.CloseHandle(token)


def _parse_metadata_file(meta: Path) -> tuple[str, int] | None:
    """解析 Windows 10/11 的 $I 文件；只返回原始路径与字节数。"""

    data = meta.read_bytes()
    if len(data) < 28:
        return None
    version, size, _deleted_at = struct.unpack_from("<QQQ", data, 0)
    if version < 2:
        return None
    chars = struct.unpack_from("<I", data, 24)[0]
    if 28 + chars * 2 > len(data):
        return None
    original = data[28 : 28 + chars * 2].decode("utf-16le", "replace").rstrip("\0")
    return original, int(size)


@unittest.skipUnless(
    ENABLE_NATIVE,
    "需要显式设置 MC_BACKUP_CLEANER_RECYCLE_INTEGRATION=1，并在允许写入用户回收站的普通会话运行",
)
class NativeRecycleIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = make_test_dir("recycle-live-")
        self.addCleanup(cleanup_test_dir, self.workdir)
        self.root = self.workdir / "扫描根 假数据"
        self.root.mkdir()
        self.archive = self.root / "中文 空格 假备份.ZIP"
        self.archive.write_bytes(b"fake zip bytes for recycle integration " * 8)
        # 以“备份”开头，命中默认的“备份*”文件夹规则；它和 ZIP 都是工作区假数据。
        self.folder = self.root / "备份 假文件夹"
        (self.folder / "子目录 假").mkdir(parents=True)
        (self.folder / "假世界.dat").write_bytes(b"fake folder data " * 20)
        (self.folder / "子目录 假" / "区块 数据.bin").write_bytes(b"nested fake " * 13)
        self.unselected = self.root / "不要移动-备份.7z"
        self.unselected.write_bytes(b"leave this fake item alone")
        self.own_bin = Path(os.path.splitdrive(str(self.workdir))[0] + "\\$Recycle.Bin") / _current_user_sid()

    def _find_own_recycled(self) -> dict[str, tuple[Path, Path, Path]]:
        """只返回元数据原路径位于本测试唯一工作目录下的项：键 -> ($R, $I, 原始路径)。"""

        prefix = os.path.normcase(str(self.workdir)) + os.sep
        found: dict[str, tuple[Path, Path, Path]] = {}
        if not self.own_bin.is_dir():
            return found
        for meta in self.own_bin.glob("$I*"):
            try:
                parsed = _parse_metadata_file(meta)
            except OSError:
                continue
            if parsed is None:
                continue
            original_text, _size = parsed
            if not os.path.normcase(original_text).startswith(prefix):
                continue
            payload = meta.with_name("$R" + meta.name[2:])
            if not payload.exists():
                continue
            original = Path(original_text)
            # 只可能出现本次新建的两个假项；若有意外项，拒绝操作并把测试标为失败。
            self.assertIn(original.name, {self.archive.name, self.folder.name})
            found[os.path.normcase(str(original))] = (payload, meta, original)
        return found

    def _restore_own_fakes(self, found: dict[str, tuple[Path, Path, Path]]) -> None:
        prefix = os.path.normcase(str(self.workdir)) + os.sep
        for payload, meta, original in found.values():
            self.assertEqual(payload.parent, self.own_bin)
            self.assertTrue(payload.name.startswith("$R"))
            self.assertEqual(meta.with_name("$R" + meta.name[2:]), payload)
            self.assertTrue(os.path.normcase(str(original)).startswith(prefix))
            if payload.exists():
                if original.exists():
                    raise RuntimeError("测试原路径已存在，拒绝覆盖；未自动清理此项")
                original.parent.mkdir(parents=True, exist_ok=True)
                os.replace(payload, original)
            if meta.exists():
                os.unlink(meta)

    def test_selected_archive_and_folder_move_to_windows_recycle_bin_and_restore(self) -> None:
        scan = BackupScanner().scan([str(self.root)])
        self.assertFalse(scan.cancelled)
        self.assertEqual(
            {item.name for item in scan.candidates},
            {self.archive.name, self.folder.name, self.unselected.name},
        )
        plan = build_delete_plan(scan, [str(self.archive), str(self.folder)])
        archive_bytes = self.archive.read_bytes()
        nested = self.folder / "子目录 假" / "区块 数据.bin"
        nested_bytes = nested.read_bytes()
        result = None
        found: dict[str, tuple[Path, Path, Path]] = {}
        try:
            result = move_to_recycle_bin(plan, backend=WindowsRecycleBin())
            found = self._find_own_recycled()
            self.assertFalse(result.cancelled)
            self.assertEqual(
                [outcome.status for outcome in result.outcomes],
                [OutcomeStatus.MOVED, OutcomeStatus.MOVED],
                [outcome.detail for outcome in result.outcomes],
            )
            self.assertEqual(result.moved_count, 2)
            self.assertEqual(result.failed_count, 0)
            # 原路径已消失；未勾选的假项保持不动；两个假项都能在本用户回收站中定位到。
            self.assertFalse(self.archive.exists())
            self.assertFalse(self.folder.exists())
            self.assertTrue(self.unselected.exists())
            archive_key = os.path.normcase(str(self.archive))
            folder_key = os.path.normcase(str(self.folder))
            self.assertEqual(set(found), {archive_key, folder_key})
            archive_recycled = found[archive_key][0]
            folder_recycled = found[folder_key][0]
            self.assertEqual(archive_recycled.read_bytes(), archive_bytes)
            self.assertEqual(
                (folder_recycled / "子目录 假" / "区块 数据.bin").read_bytes(),
                nested_bytes,
            )
            # 后端若取得回收站位置，应在同一用户回收站中；干净环境外仍由 $I 元数据独立核对。
            for outcome in result.outcomes:
                if outcome.recycle_path:
                    recycled = Path(outcome.recycle_path)
                    self.assertEqual(recycled.parent, self.own_bin)
                    self.assertTrue(recycled.name.startswith("$R"))
        finally:
            if not found:
                found = self._find_own_recycled()
            self._restore_own_fakes(found)
        # 还原成功，假项又回到工作区；随后由 cleanup_test_dir 只清理这个测试根。
        self.assertEqual(self.archive.read_bytes(), archive_bytes)
        self.assertEqual(nested.read_bytes(), nested_bytes)
        self.assertTrue(self.unselected.exists())
        self.assertEqual(self._find_own_recycled(), {})


if __name__ == "__main__":
    unittest.main()
