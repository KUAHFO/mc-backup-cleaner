from __future__ import annotations

import unittest

from mc_backup_cleaner import recycle_bin


class RecycleGateTests(unittest.TestCase):
    """不接触真实回收站的闸门测试；原生集成测试单独按需运行。"""

    def _state(self, pointer: int, flags: list[int] | None = None):
        state = recycle_bin._SinkState()
        if flags is not None:
            state.predelete_flags = list(flags)
        recycle_bin._SINK_STATES[pointer] = state
        self.addCleanup(recycle_bin._SINK_STATES.pop, pointer, None)
        return state

    def test_flags_request_recycle_only_and_never_disable_the_gate(self) -> None:
        flags = recycle_bin._OPERATION_FLAGS
        self.assertTrue(flags & recycle_bin._FOFX_RECYCLEONDELETE)
        self.assertTrue(flags & recycle_bin._FOF_ALLOWUNDO)
        self.assertTrue(flags & recycle_bin._FOF_NOERRORUI)
        self.assertTrue(flags & recycle_bin._FOF_NOCONFIRMATION)
        self.assertEqual(recycle_bin._TSF_DELETE_RECYCLE_IF_POSSIBLE, 0x80)
        self.assertEqual(recycle_bin._FOFX_RECYCLEONDELETE, 0x00080000)

    def test_pre_delete_aborts_if_shell_would_delete_permanently(self) -> None:
        pointer = 987654
        state = self._state(pointer)
        # 当前低权限/不可回收位置的真实探测会给出 0x202：没有 0x80。
        result = recycle_bin._pre_delete(pointer, 0x202, None)
        self.assertEqual(result, recycle_bin.E_ABORT)
        self.assertTrue(state.recycle_refused)
        self.assertEqual(state.predelete_flags, [0x202])

    def test_pre_delete_allows_only_when_recycle_flag_is_present(self) -> None:
        pointer = 987655
        state = self._state(pointer)
        result = recycle_bin._pre_delete(pointer, 0x282, None)
        self.assertEqual(result, recycle_bin.S_OK)
        self.assertFalse(state.recycle_refused)
        self.assertEqual(state.predelete_flags, [0x282])

    def test_unknown_sink_instance_fails_closed(self) -> None:
        self.assertEqual(recycle_bin._pre_delete(123456789, 0x282, None), recycle_bin.E_ABORT)
        self.assertIsNone(recycle_bin._state_for(123456789))


if __name__ == "__main__":
    unittest.main()

