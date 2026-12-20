from __future__ import annotations

import unittest

from mc_backup_cleaner.ui_theme import COLORS, contrast_ratio, font


class UiThemeTests(unittest.TestCase):
    def test_body_text_and_key_actions_meet_wcag_aa_contrast(self) -> None:
        pairs = [
            ("text", "surface"),
            ("text", "page"),
            ("text", "surface_alt"),
            ("text_secondary", "surface"),
            ("text_secondary", "page"),
            ("text_secondary", "surface_alt"),
            ("accent_text", "accent_soft"),
            ("text", "row_checked"),
            ("warning_text", "warning_bg"),
        ]
        for foreground, background in pairs:
            with self.subTest(foreground=foreground, background=background):
                self.assertGreaterEqual(
                    contrast_ratio(COLORS[foreground], COLORS[background]), 4.5
                )
        for button_background in ("accent", "accent_hover", "danger", "danger_hover"):
            with self.subTest(button_background=button_background):
                self.assertGreaterEqual(
                    contrast_ratio("#FFFFFF", COLORS[button_background]), 4.5
                )

    def test_font_helper_uses_windows_chinese_ui_family(self) -> None:
        self.assertEqual(font(), ("Microsoft YaHei UI", 10, "normal"))
        self.assertEqual(font(12, "bold"), ("Microsoft YaHei UI", 12, "bold"))


if __name__ == "__main__":
    unittest.main()
