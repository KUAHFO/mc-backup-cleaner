"""通过 Windows Shell 的 IFileOperation 将路径移入回收站。

只在 Windows 10/11 上使用。没有永久删除后备路径：如果 Shell 不把操作
标记为可回收，进度回调会在真正删除之前中止整个操作。
"""

from __future__ import annotations

import ctypes
import os
import threading
import uuid
from dataclasses import dataclass, field
from ctypes import wintypes
from typing import Protocol

from .safety import is_reparse_stat


class RecycleError(RuntimeError):
    """Windows 没有完成“移到回收站”；调用方不得把它当成成功。"""


class RecycleBackend(Protocol):
    def move_to_recycle(self, path: str) -> str | None: ...


def _hresult(code: int) -> int:
    return ctypes.c_long(code).value


S_OK = 0
S_FALSE = 1
E_ABORT = _hresult(0x80004004)
E_FAIL = _hresult(0x80004005)
E_NOINTERFACE = _hresult(0x80004002)
E_POINTER = _hresult(0x80004003)
RPC_E_CHANGED_MODE = _hresult(0x80010106)

_HRESULT = ctypes.c_long
_DWORD = wintypes.DWORD
_UINT = ctypes.c_uint
_ULONG = ctypes.c_ulong
_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_ALL = 0x17

_FOF_ALLOWUNDO = 0x0040
_FOF_NOCONFIRMATION = 0x0010
_FOF_SILENT = 0x0004
_FOF_NOERRORUI = 0x0400
_FOFX_RECYCLEONDELETE = 0x00080000
_TSF_DELETE_RECYCLE_IF_POSSIBLE = 0x80
_SIGDN_FILESYSPATH = 0x80058000

# 只请求“回收站”，不提供永久删除的 CoCreateInstance / 删除操作。
_OPERATION_FLAGS = (
    _FOF_ALLOWUNDO
    | _FOFX_RECYCLEONDELETE
    | _FOF_NOCONFIRMATION
    | _FOF_SILENT
    | _FOF_NOERRORUI
)

# IFileOperation 的虚表顺序（IUnknown 占 0..2）：
# 3 Advise, 4 Unadvise, 5 SetOperationFlags, 6 SetProgressMessage,
# 7 SetProgressDialog, 8 SetProperties, 9 SetOwnerWindow,
# 10 ApplyPropertiesToItem, 11 ApplyPropertiesToItems, 12 RenameItem,
# 13 RenameItems, 14 MoveItem, 15 MoveItems, 16 CopyItem, 17 CopyItems,
# 18 DeleteItem, 19 DeleteItems, 20 NewItem, 21 PerformOperations,
# 22 GetAnyOperationsAborted.
_VTBL_SET_OPERATION_FLAGS = 5
_VTBL_DELETE_ITEM = 18
_VTBL_PERFORM_OPERATIONS = 21
_VTBL_GET_ANY_OPERATIONS_ABORTED = 22
_ISHELLITEM_GET_DISPLAY_NAME = 5


class _GUID(ctypes.Structure):
    _fields_ = (
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    )


def _guid(text: str) -> _GUID:
    return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


_IID_IUNKNOWN = _guid("00000000-0000-0000-C000-000000000046")
_IID_IUNKNOWN_BYTES = bytes(_IID_IUNKNOWN)
_IID_IFILEOPERATION = _guid("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8")
_IID_ISHELLITEM = _guid("43826d1e-e718-42ee-bc55-a1e261c37bfe")
_IID_IFILEOPERATIONPROGRESSSINK = _guid("04b0f1a7-9490-44bc-96e1-4296a31252e2")
_IID_PROGRESSSINK_BYTES = bytes(_IID_IFILEOPERATIONPROGRESSSINK)
_CLSID_FILEOPERATION = _guid("3ad05575-8857-4850-9277-11b85bdb8e09")

_ole32 = ctypes.WinDLL("ole32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)

_ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, _DWORD]
_ole32.CoInitializeEx.restype = _HRESULT
_ole32.CoUninitialize.argtypes = []
_ole32.CoUninitialize.restype = None
_ole32.CoCreateInstance.argtypes = [
    ctypes.POINTER(_GUID),
    ctypes.c_void_p,
    _DWORD,
    ctypes.POINTER(_GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
_ole32.CoCreateInstance.restype = _HRESULT
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_ole32.CoTaskMemFree.restype = None
_shell32.SHCreateItemFromParsingName.argtypes = [
    wintypes.LPCWSTR,
    ctypes.c_void_p,
    ctypes.POINTER(_GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
_shell32.SHCreateItemFromParsingName.restype = _HRESULT


def _vtbl_call(ptr: int, index: int, restype, argtypes: list, *args):
    """按虚表索引调用一个 COM 方法。ptr 是接口指针值。"""

    if not ptr:
        raise RecycleError("Windows Shell 返回了空接口指针。")
    table = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    address = table[index]
    prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return prototype(address)(ptr, *args)


def _release(ptr: int | None) -> None:
    if ptr:
        try:
            _vtbl_call(ptr, 2, _ULONG, [])
        except Exception:
            pass


@dataclass
class _SinkState:
    """一次操作的进度状态，由 COM 回调写入。"""

    refs: int = 1
    predelete_flags: list[int] = field(default_factory=list)
    postdelete_flags: list[int] = field(default_factory=list)
    postdelete_hr: int | None = None
    new_path: str | None = None
    display_hr: int | None = None
    recycle_refused: bool = False
    postdelete_calls: int = 0


_QI_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
)
_REF_CALLBACK = ctypes.WINFUNCTYPE(_ULONG, ctypes.c_void_p)
_START_CALLBACK = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p)
_FINISH_CALLBACK = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p, _HRESULT)
_PRE_RENAME_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT, ctypes.c_void_p, _DWORD, ctypes.c_void_p, ctypes.c_void_p
)
_POST_RENAME_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT,
    ctypes.c_void_p,
    _DWORD,
    ctypes.c_void_p,
    ctypes.c_void_p,
    _HRESULT,
    ctypes.c_void_p,
)
_PRE_MOVE_COPY_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT, ctypes.c_void_p, _DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
)
_POST_MOVE_COPY_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT,
    ctypes.c_void_p,
    _DWORD,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    _HRESULT,
    ctypes.c_void_p,
)
_PRE_DELETE_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT, ctypes.c_void_p, _DWORD, ctypes.c_void_p
)
_POST_DELETE_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT, ctypes.c_void_p, _DWORD, ctypes.c_void_p, _HRESULT, ctypes.c_void_p
)
_PRE_NEW_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT,
    ctypes.c_void_p,
    _DWORD,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
)
_POST_NEW_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT,
    ctypes.c_void_p,
    _DWORD,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    _DWORD,
    _HRESULT,
    ctypes.c_void_p,
)
_PROGRESS_CALLBACK = ctypes.WINFUNCTYPE(
    _HRESULT, ctypes.c_void_p, _UINT, _UINT
)
_TIMER_CALLBACK = ctypes.WINFUNCTYPE(_HRESULT, ctypes.c_void_p)


class _FileOperationProgressSinkVtbl(ctypes.Structure):
    _fields_ = (
        ("QueryInterface", _QI_CALLBACK),
        ("AddRef", _REF_CALLBACK),
        ("Release", _REF_CALLBACK),
        ("StartOperations", _START_CALLBACK),
        ("FinishOperations", _FINISH_CALLBACK),
        ("PreRenameItem", _PRE_RENAME_CALLBACK),
        ("PostRenameItem", _POST_RENAME_CALLBACK),
        ("PreMoveItem", _PRE_MOVE_COPY_CALLBACK),
        ("PostMoveItem", _POST_MOVE_COPY_CALLBACK),
        ("PreCopyItem", _PRE_MOVE_COPY_CALLBACK),
        ("PostCopyItem", _POST_MOVE_COPY_CALLBACK),
        ("PreDeleteItem", _PRE_DELETE_CALLBACK),
        ("PostDeleteItem", _POST_DELETE_CALLBACK),
        ("PreNewItem", _PRE_NEW_CALLBACK),
        ("PostNewItem", _POST_NEW_CALLBACK),
        ("UpdateProgress", _PROGRESS_CALLBACK),
        ("ResetTimer", _TIMER_CALLBACK),
        ("PauseTimer", _TIMER_CALLBACK),
        ("ResumeTimer", _TIMER_CALLBACK),
    )


class _SinkObject(ctypes.Structure):
    _fields_ = (("lpVtbl", ctypes.POINTER(_FileOperationProgressSinkVtbl)),)


_SINK_STATES: dict[int, _SinkState] = {}
_SINK_STATES_LOCK = threading.Lock()


def _state_for(pointer: int | None) -> _SinkState | None:
    if not pointer:
        return None
    with _SINK_STATES_LOCK:
        return _SINK_STATES.get(int(pointer))


def _query_interface(this, riid, ppv_object):
    state = _state_for(this)
    if state is None:
        return E_POINTER
    if not ppv_object:
        return E_POINTER
    ppv_object[0] = None
    if not riid:
        return E_POINTER
    iid_bytes = ctypes.string_at(riid, ctypes.sizeof(_GUID))
    if iid_bytes not in {_IID_IUNKNOWN_BYTES, _IID_PROGRESSSINK_BYTES}:
        return E_NOINTERFACE
    ppv_object[0] = int(this)
    state.refs += 1
    return S_OK


def _add_ref(this) -> int:
    state = _state_for(this)
    if state is None:
        return 0
    state.refs += 1
    return state.refs


def _release_callback(this) -> int:
    state = _state_for(this)
    if state is None:
        return 0
    state.refs = max(0, state.refs - 1)
    return state.refs


def _ok_callback(*_args) -> int:
    return S_OK


def _pre_delete(this, flags: int, _item) -> int:
    state = _state_for(this)
    if state is None:
        return E_ABORT
    state.predelete_flags.append(int(flags))
    if not (int(flags) & _TSF_DELETE_RECYCLE_IF_POSSIBLE):
        # 关键安全闸门：如果 Shell 计划永久删除，而不是送入回收站，立即中止。
        state.recycle_refused = True
        return E_ABORT
    return S_OK


def _post_delete(this, flags: int, _item, delete_hr: int, newly_created) -> int:
    state = _state_for(this)
    if state is None:
        return S_OK
    state.postdelete_calls += 1
    state.postdelete_flags.append(int(flags))
    state.postdelete_hr = int(delete_hr)
    if int(delete_hr) == S_OK and newly_created:
        name_pointer = ctypes.c_void_p(None)
        display_hr = _vtbl_call(
            int(newly_created),
            _ISHELLITEM_GET_DISPLAY_NAME,
            _HRESULT,
            [_DWORD, ctypes.POINTER(ctypes.c_void_p)],
            _DWORD(_SIGDN_FILESYSPATH),
            ctypes.byref(name_pointer),
        )
        state.display_hr = int(display_hr)
        if int(display_hr) == S_OK and name_pointer.value:
            try:
                state.new_path = ctypes.wstring_at(name_pointer.value)
            finally:
                _ole32.CoTaskMemFree(name_pointer)
    return S_OK


# 这些 ctypes 回调对象必须保持存活；结构体里只保存它们的函数指针。
_QI_IMPL = _QI_CALLBACK(_query_interface)
_ADDREF_IMPL = _REF_CALLBACK(_add_ref)
_RELEASE_IMPL = _REF_CALLBACK(_release_callback)
_START_IMPL = _START_CALLBACK(_ok_callback)
_FINISH_IMPL = _FINISH_CALLBACK(_ok_callback)
_PRE_RENAME_IMPL = _PRE_RENAME_CALLBACK(_ok_callback)
_POST_RENAME_IMPL = _POST_RENAME_CALLBACK(_ok_callback)
_PRE_MOVE_COPY_IMPL = _PRE_MOVE_COPY_CALLBACK(_ok_callback)
_POST_MOVE_COPY_IMPL = _POST_MOVE_COPY_CALLBACK(_ok_callback)
_PRE_DELETE_IMPL = _PRE_DELETE_CALLBACK(_pre_delete)
_POST_DELETE_IMPL = _POST_DELETE_CALLBACK(_post_delete)
_PRE_NEW_IMPL = _PRE_NEW_CALLBACK(_ok_callback)
_POST_NEW_IMPL = _POST_NEW_CALLBACK(_ok_callback)
_PROGRESS_IMPL = _PROGRESS_CALLBACK(_ok_callback)
_TIMER_IMPL = _TIMER_CALLBACK(_ok_callback)

_SINK_CALLBACKS = (
    _QI_IMPL,
    _ADDREF_IMPL,
    _RELEASE_IMPL,
    _START_IMPL,
    _FINISH_IMPL,
    _PRE_RENAME_IMPL,
    _POST_RENAME_IMPL,
    _PRE_MOVE_COPY_IMPL,
    _POST_MOVE_COPY_IMPL,
    _PRE_MOVE_COPY_IMPL,
    _POST_MOVE_COPY_IMPL,
    _PRE_DELETE_IMPL,
    _POST_DELETE_IMPL,
    _PRE_NEW_IMPL,
    _POST_NEW_IMPL,
    _PROGRESS_IMPL,
    _TIMER_IMPL,
    _TIMER_IMPL,
    _TIMER_IMPL,
)
_SINK_VTABLE = _FileOperationProgressSinkVtbl(*_SINK_CALLBACKS)


def _make_sink() -> tuple[_SinkObject, _SinkState, int]:
    sink = _SinkObject(ctypes.pointer(_SINK_VTABLE))
    state = _SinkState()
    address = ctypes.addressof(sink)
    with _SINK_STATES_LOCK:
        _SINK_STATES[address] = state
    return sink, state, address


def _hresult_description(hr: int) -> str:
    code = hr & 0xFFFFFFFF
    hints = {
        0x80004004: "操作被中止",
        0x80004005: "未指定的错误",
        0x80070005: "访问被拒绝",
        0x80070020: "文件正被其他程序使用",
        0x80070032: "此卷或文件系统不支持回收站",
        0x80270021: "回收站不可用或文件太大，Windows 未将其移入回收站",
    }
    hint = hints.get(code)
    if hint:
        return f"{hint}（HRESULT 0x{code:08X}）"
    return f"Windows Shell 操作失败（HRESULT 0x{code:08X}）"


class WindowsRecycleBin:
    """仅通过 IFileOperation + FOFX_RECYCLEONDELETE 移入回收站。"""

    def move_to_recycle(self, path: str) -> str | None:
        if os.name != "nt":
            raise RecycleError("移到 Windows 回收站仅支持 Windows。")
        if not isinstance(path, str) or not path or not os.path.isabs(path) or "\0" in path:
            raise RecycleError("路径格式无效，未执行回收站操作。")
        try:
            before = os.lstat(path)
        except OSError as exc:
            raise RecycleError(f"执行前无法读取该项：{exc.strerror or exc}") from exc
        if is_reparse_stat(before):
            raise RecycleError("该项是符号链接、目录联接或其他重解析点，已拒绝移动。")

        com_hr = _ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        should_uninitialize = False
        if int(com_hr) in {S_OK, S_FALSE}:
            should_uninitialize = True
        elif int(com_hr) != RPC_E_CHANGED_MODE:
            raise RecycleError(f"无法初始化 Windows Shell：{_hresult_description(int(com_hr))}")

        operation = ctypes.c_void_p(None)
        shell_item = ctypes.c_void_p(None)
        sink: _SinkObject | None = None
        state: _SinkState | None = None
        sink_address = 0
        try:
            hr = int(
                _ole32.CoCreateInstance(
                    ctypes.byref(_CLSID_FILEOPERATION),
                    None,
                    _CLSCTX_ALL,
                    ctypes.byref(_IID_IFILEOPERATION),
                    ctypes.byref(operation),
                )
            )
            if hr != S_OK or not operation.value:
                raise RecycleError(f"无法创建 Windows 文件操作：{_hresult_description(hr)}")
            operation_ptr = int(operation.value)

            hr = int(
                _vtbl_call(
                    operation_ptr,
                    _VTBL_SET_OPERATION_FLAGS,
                    _HRESULT,
                    [_DWORD],
                    _DWORD(_OPERATION_FLAGS),
                )
            )
            if hr != S_OK:
                raise RecycleError(f"无法设置仅回收站标志：{_hresult_description(hr)}")

            hr = int(
                _shell32.SHCreateItemFromParsingName(
                    path,
                    None,
                    ctypes.byref(_IID_ISHELLITEM),
                    ctypes.byref(shell_item),
                )
            )
            if hr != S_OK or not shell_item.value:
                raise RecycleError(f"无法打开待移动项：{_hresult_description(hr)}")

            sink, state, sink_address = _make_sink()
            hr = int(
                _vtbl_call(
                    operation_ptr,
                    _VTBL_DELETE_ITEM,
                    _HRESULT,
                    [ctypes.c_void_p, ctypes.c_void_p],
                    shell_item.value,
                    sink_address,
                )
            )
            if hr != S_OK:
                raise RecycleError(f"Windows 拒绝排队此次移动：{_hresult_description(hr)}")

            try:
                result_hr = int(
                    _vtbl_call(operation_ptr, _VTBL_PERFORM_OPERATIONS, _HRESULT, [])
                )
            except OSError as exc:
                raise RecycleError(f"调用 Windows Shell 失败：{exc}") from exc

            aborted = wintypes.BOOL(False)
            aborted_hr = int(
                _vtbl_call(
                    operation_ptr,
                    _VTBL_GET_ANY_OPERATIONS_ABORTED,
                    _HRESULT,
                    [ctypes.POINTER(wintypes.BOOL)],
                    ctypes.byref(aborted),
                )
            )
            if state.recycle_refused:
                raise RecycleError(
                    "Windows 未将该路径标记为可回收，为避免永久删除已在执行前中止。"
                    "原路径未移动；请检查回收站设置，或改在资源管理器中手动确认。"
                    f"（Shell 删除标记：{[hex(value) for value in state.predelete_flags]}）"
                )
            if result_hr != S_OK:
                raise RecycleError(f"Windows 未完成移到回收站：{_hresult_description(result_hr)}")
            if aborted_hr != S_OK or aborted.value:
                raise RecycleError("Windows 报告回收站操作被中止，未确认该项已移动。")
            if not state.predelete_flags:
                raise RecycleError("没有收到 Windows 的可回收确认，不能把此次操作当成成功。")
            try:
                os.lstat(path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise RecycleError(f"操作后无法复核原路径：{exc.strerror or exc}") from exc
            else:
                raise RecycleError("操作结束后原路径仍然存在，未确认已移入回收站。")
            return state.new_path
        finally:
            _release(int(shell_item.value) if shell_item.value else None)
            _release(int(operation.value) if operation.value else None)
            if sink_address:
                with _SINK_STATES_LOCK:
                    _SINK_STATES.pop(sink_address, None)
            del sink
            if should_uninitialize:
                _ole32.CoUninitialize()
