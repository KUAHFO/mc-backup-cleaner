"""轻量的 Tk 视觉主题：柔和底色、留白和低对比卡片。

这里只负责外观辅助与少量纯 Tk 绘制，不依赖 Pillow、ttkbootstrap 等第三方库。
业务状态、键盘操作和安全确认逻辑仍保留在 app.py。
"""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Any

FONT_FAMILY = "Microsoft YaHei UI"

COLORS: dict[str, str] = {
    "page": "#F3F5F9",
    "surface": "#FFFFFF",
    "surface_alt": "#F7F9FC",
    "surface_hover": "#EEF3FA",
    "border": "#E1E7F0",
    "border_soft": "#ECF0F5",
    "text": "#1D2939",
    "text_secondary": "#5F6B7A",
    "text_muted": "#7A8698",
    "accent": "#3F6FC4",
    "accent_hover": "#315CA8",
    "accent_pressed": "#294B8A",
    "accent_soft": "#EAF1FE",
    "accent_soft_hover": "#DDEAFD",
    "accent_text": "#29529C",
    "warning_bg": "#FFF8E7",
    "warning_border": "#F0D8A8",
    "warning_text": "#75510F",
    "danger": "#B85C38",
    "danger_hover": "#97482A",
    "danger_pressed": "#7C3A20",
    "danger_soft": "#FDF1EC",
    "success": "#237A57",
    "success_bg": "#EDF8F2",
    "row_alt": "#F8FAFD",
    "row_checked": "#EDF4FF",
    "row_selected": "#DDEBFF",
    "disabled_bg": "#E9EDF3",
    "disabled_text": "#8490A1",
    "scroll_trough": "#F4F6FA",
}


def font(size: int = 10, weight: str = "normal") -> tuple[str, int, str]:
    return (FONT_FAMILY, size, weight)


def _rgb(color: str) -> tuple[int, int, int]:
    value = color.lstrip("#")
    if len(value) == 3:
        value = "".join(character * 2 for character in value)
    if len(value) != 6:
        raise ValueError(f"不支持的十六进制颜色：{color}")
    return tuple(int(value[index : index + 2], 16) for index in (0, 2, 4))  # type: ignore[return-value]


def _relative_luminance(color: str) -> float:
    channels = []
    for channel in _rgb(color):
        srgb = channel / 255
        channels.append(
            srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4
        )
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG 相对亮度对比度，用于测试主题可读性。"""

    light, dark = sorted(
        (_relative_luminance(foreground), _relative_luminance(background)),
        reverse=True,
    )
    return (light + 0.05) / (dark + 0.05)


def _rounded_points(
    x1: float, y1: float, x2: float, y2: float, radius: float
) -> list[float]:
    radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    return [
        x1 + radius, y1,
        x2 - radius, y1,
        x2, y1,
        x2, y1 + radius,
        x2, y2 - radius,
        x2, y2,
        x2 - radius, y2,
        x1 + radius, y2,
        x1, y2,
        x1, y2 - radius,
        x1, y1 + radius,
        x1, y1,
    ]


class RoundedCard(tk.Canvas):
    """带轻圆角的表面容器；实际内容放在 ``body`` 中继续用 grid 布局。

    只负责背景外观，不截获点击/键盘焦点。Canvas 的请求尺寸随 body 的自然尺寸
    更新；若父布局把更多空间分给本卡片，内部 body 也会跟随扩展。
    """

    def __init__(
        self,
        parent: tk.Misc,
        *,
        outer_bg: str,
        surface: str,
        border: str | None = None,
        radius: int = 16,
        padding: tuple[int, int] = (18, 16),
        min_width: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            parent,
            bg=outer_bg,
            highlightthickness=0,
            bd=0,
            relief="flat",
            takefocus=False,
            **kwargs,
        )
        self._outer_bg = outer_bg
        self._surface = surface
        self._border = border or surface
        self._radius = radius
        self._min_width = min_width
        self._padx, self._pady = padding
        self._shape: int | None = None
        self._requested: tuple[int, int] | None = None
        self.body = tk.Frame(self, bg=surface, borderwidth=0, highlightthickness=0)
        self._window = self.create_window(
            self._padx, self._pady, anchor="nw", window=self.body
        )
        self.bind("<Configure>", self._on_configure)
        self.body.bind("<Configure>", self._on_body_configure)

    def _on_body_configure(self, _event: tk.Event) -> None:
        self.refresh_layout()

    def refresh_layout(self) -> None:
        """内容显隐或换行变化后，按 body 的自然尺寸重新申请空间。"""

        requested = (
            max(self.body.winfo_reqwidth() + self._padx * 2, self._min_width or 0),
            self.body.winfo_reqheight() + self._pady * 2,
        )
        if requested != self._requested and requested[0] > 1 and requested[1] > 1:
            self._requested = requested
            self.configure(width=requested[0], height=requested[1])

    def _on_configure(self, event: tk.Event) -> None:
        width = max(int(event.width), self._padx * 2 + 2)
        height = max(int(event.height), self._pady * 2 + 2)
        if self._shape is not None:
            self.delete(self._shape)
        self._shape = self.create_polygon(
            _rounded_points(0.5, 0.5, width - 0.5, height - 0.5, self._radius),
            smooth=True,
            splinesteps=32,
            fill=self._surface,
            outline=self._border,
            width=1,
        )
        self.tag_lower(self._shape)
        self.coords(self._window, self._padx, self._pady)
        self.itemconfigure(
            self._window,
            width=max(1, width - self._padx * 2),
            height=max(1, height - self._pady * 2),
        )


def _button(
    style: ttk.Style,
    name: str,
    *,
    background: str,
    foreground: str,
    border: str,
    active_background: str,
    active_foreground: str | None = None,
    disabled_background: str | None = None,
    disabled_foreground: str | None = None,
    padding: tuple[int, int] = (14, 8),
    bold: bool = False,
    font_size: int = 10,
) -> None:
    options: dict[str, Any] = {
        "background": background,
        "foreground": foreground,
        "bordercolor": border,
        "lightcolor": background,
        "darkcolor": background,
        "focuscolor": COLORS["accent_soft"],
        "relief": "flat",
        "borderwidth": 0,
        "padding": padding,
        "font": font(font_size, "bold" if bold else "normal"),
        "anchor": "center",
    }
    style.configure(name, **options)
    style.map(
        name,
        background=[
            ("disabled", disabled_background or COLORS["disabled_bg"]),
            ("pressed", active_background),
            ("active", active_background),
        ],
        foreground=[
            ("disabled", disabled_foreground or COLORS["disabled_text"]),
            ("pressed", active_foreground or foreground),
            ("active", active_foreground or foreground),
        ],
        bordercolor=[("disabled", border), ("active", border)],
        lightcolor=[
            ("disabled", disabled_background or COLORS["disabled_bg"]),
            ("active", active_background),
        ],
        darkcolor=[
            ("disabled", disabled_background or COLORS["disabled_bg"]),
            ("active", active_background),
        ],
    )


def apply_theme(root: tk.Misc) -> ttk.Style:
    """为每个 Tk 解释器应用统一主题；只需在窗口构建前调用一次。"""

    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(family=FONT_FAMILY, size=10)
        except tk.TclError:
            pass
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    style.configure(".", font=font(10), background=COLORS["page"], foreground=COLORS["text"])
    style.configure("TFrame", background=COLORS["page"])
    style.configure("TLabel", background=COLORS["page"], foreground=COLORS["text"])
    style.configure(
        "TNotebook",
        background=COLORS["page"],
        bordercolor=COLORS["page"],
        lightcolor=COLORS["page"],
        darkcolor=COLORS["page"],
        borderwidth=0,
        relief="flat",
        tabmargins=(0, 0, 0, 0),
    )
    style.configure(
        "TNotebook.Tab",
        background=COLORS["surface_alt"],
        foreground=COLORS["text_secondary"],
        padding=(18, 9),
        borderwidth=0,
        lightcolor=COLORS["surface_alt"],
        darkcolor=COLORS["surface_alt"],
        font=font(10),
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", COLORS["surface"]), ("active", COLORS["surface_hover"])],
        foreground=[("selected", COLORS["text"]), ("active", COLORS["text"])],
        lightcolor=[("selected", COLORS["surface"]), ("active", COLORS["surface_hover"])],
        darkcolor=[("selected", COLORS["surface"]), ("active", COLORS["surface_hover"])],
        expand=[("selected", (0, 0, 0, 0))],
    )

    _button(
        style,
        "Primary.TButton",
        background=COLORS["accent"],
        foreground="#FFFFFF",
        border=COLORS["accent"],
        active_background=COLORS["accent_hover"],
        disabled_background=COLORS["disabled_bg"],
        disabled_foreground=COLORS["disabled_text"],
        padding=(17, 9),
        bold=True,
    )
    _button(
        style,
        "Surface.Secondary.TButton",
        background=COLORS["surface"],
        foreground=COLORS["text"],
        border=COLORS["border"],
        active_background=COLORS["surface_hover"],
    )
    _button(
        style,
        "Secondary.TButton",
        background=COLORS["surface_alt"],
        foreground=COLORS["text"],
        border=COLORS["border"],
        active_background=COLORS["surface_hover"],
        padding=(12, 7),
    )
    _button(
        style,
        "Ghost.TButton",
        background=COLORS["page"],
        foreground=COLORS["text_secondary"],
        border=COLORS["page"],
        active_background=COLORS["surface_hover"],
        active_foreground=COLORS["accent_text"],
        padding=(11, 7),
    )
    _button(
        style,
        "Surface.Ghost.TButton",
        background=COLORS["surface"],
        foreground=COLORS["text_secondary"],
        border=COLORS["surface"],
        active_background=COLORS["surface_hover"],
        active_foreground=COLORS["accent_text"],
        padding=(10, 7),
    )
    _button(
        style,
        "Alt.Ghost.TButton",
        background=COLORS["surface_alt"],
        foreground=COLORS["text_secondary"],
        border=COLORS["surface_alt"],
        active_background=COLORS["accent_soft"],
        active_foreground=COLORS["accent_text"],
        padding=(10, 6),
        font_size=9,
    )
    _button(
        style,
        "Small.Ghost.TButton",
        background=COLORS["surface"],
        foreground=COLORS["accent_text"],
        border=COLORS["surface"],
        active_background=COLORS["accent_soft"],
        active_foreground=COLORS["accent_text"],
        padding=(8, 5),
        font_size=9,
    )
    _button(
        style,
        "Danger.TButton",
        background=COLORS["danger"],
        foreground="#FFFFFF",
        border=COLORS["danger"],
        active_background=COLORS["danger_hover"],
        disabled_background=COLORS["disabled_bg"],
        disabled_foreground=COLORS["disabled_text"],
        padding=(17, 9),
        bold=True,
    )
    _button(
        style,
        "Surface.Danger.TButton",
        background=COLORS["danger"],
        foreground="#FFFFFF",
        border=COLORS["danger"],
        active_background=COLORS["danger_hover"],
        disabled_background=COLORS["disabled_bg"],
        disabled_foreground=COLORS["disabled_text"],
        padding=(17, 9),
        bold=True,
    )

    style.configure(
        "Treeview",
        background=COLORS["surface"],
        fieldbackground=COLORS["surface"],
        foreground=COLORS["text"],
        bordercolor=COLORS["surface"],
        lightcolor=COLORS["surface"],
        darkcolor=COLORS["surface"],
        borderwidth=0,
        relief="flat",
        rowheight=38,
        font=font(10),
    )
    style.configure(
        "Treeview.Heading",
        background=COLORS["surface_alt"],
        foreground=COLORS["text_secondary"],
        relief="flat",
        borderwidth=0,
        padding=(9, 10),
        font=font(9, "bold"),
    )
    style.map(
        "Treeview",
        background=[("selected", COLORS["row_selected"])],
        foreground=[("selected", COLORS["text"])],
    )
    style.map(
        "Treeview.Heading",
        background=[("active", COLORS["surface_hover"])],
        foreground=[("active", COLORS["text"])],
    )
    style.configure(
        "TEntry",
        fieldbackground=COLORS["surface_alt"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["surface_alt"],
        darkcolor=COLORS["surface_alt"],
        insertcolor=COLORS["text"],
        padding=(9, 7),
        relheight=1,
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", COLORS["surface_alt"]), ("focus", COLORS["surface"])],
        bordercolor=[("focus", COLORS["accent"])],
        foreground=[("disabled", COLORS["text_muted"])],
    )
    style.configure(
        "TCombobox",
        fieldbackground=COLORS["surface_alt"],
        background=COLORS["surface_alt"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["surface_alt"],
        darkcolor=COLORS["surface_alt"],
        arrowcolor=COLORS["text_secondary"],
        padding=(8, 6),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", COLORS["surface_alt"]), ("disabled", COLORS["surface_alt"])],
        selectbackground=[("readonly", COLORS["surface_alt"])],
        selectforeground=[("readonly", COLORS["text"])],
        foreground=[("disabled", COLORS["text_muted"])],
        bordercolor=[("focus", COLORS["accent"])],
        arrowcolor=[("disabled", COLORS["text_muted"])],
    )
    style.configure(
        "Surface.TCheckbutton",
        background=COLORS["surface"],
        foreground=COLORS["text"],
        indicatorcolor=COLORS["surface"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["surface"],
        darkcolor=COLORS["surface"],
        focuscolor=COLORS["accent_soft"],
        font=font(9),
        padding=(2, 3),
    )
    style.map(
        "Surface.TCheckbutton",
        background=[("active", COLORS["surface"])],
        indicatorcolor=[
            ("selected", COLORS["accent"]),
            ("disabled", COLORS["disabled_bg"]),
        ],
        foreground=[("disabled", COLORS["text_muted"])],
    )
    style.configure(
        "Page.TCheckbutton",
        background=COLORS["page"],
        foreground=COLORS["text"],
        indicatorcolor=COLORS["surface"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["surface"],
        darkcolor=COLORS["surface"],
        focuscolor=COLORS["accent_soft"],
        font=font(10),
        padding=(2, 3),
    )
    style.map(
        "Page.TCheckbutton",
        background=[("active", COLORS["page"])],
        indicatorcolor=[
            ("selected", COLORS["accent"]),
            ("disabled", COLORS["disabled_bg"]),
        ],
        foreground=[("disabled", COLORS["text_muted"])],
    )
    style.configure(
        "Soft.Horizontal.TProgressbar",
        troughcolor=COLORS["surface_alt"],
        background=COLORS["accent"],
        bordercolor=COLORS["surface_alt"],
        lightcolor=COLORS["accent"],
        darkcolor=COLORS["accent"],
        thickness=7,
        borderwidth=0,
    )
    for orient in ("Vertical", "Horizontal"):
        style.configure(
            f"{orient}.TScrollbar",
            troughcolor=COLORS["scroll_trough"],
            background=COLORS["border"],
            bordercolor=COLORS["scroll_trough"],
            arrowcolor=COLORS["text_secondary"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            gripcount=0,
            relief="flat",
        )
        style.map(
            f"{orient}.TScrollbar",
            background=[("active", COLORS["text_muted"])],
        )
    return style
