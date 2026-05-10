from __future__ import annotations

import ctypes
import winreg


def apply_windows_11_backdrop(widget) -> None:
    if not hasattr(widget, "winId"):
        return
    try:
        hwnd = int(widget.winId())
        value = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(value), ctypes.sizeof(value))
        dark_value = ctypes.c_int(1 if windows_prefers_dark() else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_value), ctypes.sizeof(dark_value))
    except Exception:
        return


def windows_prefers_dark() -> bool:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
    except Exception:
        return False


def build_stylesheet(theme: str = "system") -> str:
    dark = windows_prefers_dark() if theme == "system" else theme == "dark"
    if dark:
        colors = {
            "window": "#000000",
            "panel": "rgba(16, 16, 16, 236)",
            "panel2": "rgba(24, 24, 24, 240)",
            "text": "#e4ebe3",
            "muted": "#95a295",
            "accent": "#5f7a65",
            "accent_text": "#f4f8f4",
            "border": "#2c2c2c",
            "input": "#111111",
            "hover": "#1b1b1b",
        }
    else:
        colors = {
            "window": "#f4f0e6",
            "panel": "rgba(252, 248, 239, 232)",
            "panel2": "rgba(255, 252, 245, 242)",
            "text": "#283126",
            "muted": "#6b7568",
            "accent": "#4e6954",
            "accent_text": "#f7fbf6",
            "border": "#d4cfc1",
            "input": "#fffdf7",
            "hover": "#f1ecdf",
        }
    return f"""
    * {{
        font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
        font-size: 14px;
        letter-spacing: 0px;
    }}
    QMainWindow, QWidget#Root {{
        background: {colors["window"]};
        color: {colors["text"]};
    }}
    QWidget#Sidebar, QWidget#Card, QWidget#ReaderToolbar, QWidget#SettingsPanel, QWidget#DrawerPanel, QWidget#CenterMenu {{
        background: {colors["panel"]};
        border: 1px solid {colors["border"]};
        border-radius: 14px;
    }}
    QWidget#ReaderSurface {{
        background: {colors["panel2"]};
        border: 1px solid {colors["border"]};
        border-radius: 16px;
    }}
    QWidget#ReaderCenter, QWidget#ReaderCanvas, QStackedWidget#ReaderStack {{
        background: transparent;
        border: none;
        border-radius: 0px;
    }}
    QListWidget#ShelfList {{
        border: none;
        background: transparent;
        padding: 2px;
    }}
    QListWidget#ShelfList::item {{
        border-radius: 8px;
        padding: 8px 6px;
        margin: 2px 4px;
    }}
    QListWidget#ShelfList::item:selected {{
        background: {colors["hover"]};
    }}
    QLabel#AppTitle {{
        font-size: 22px;
        font-weight: 700;
    }}
    QLabel#Muted, QLabel#BookMeta, QLabel#SmallText {{
        color: {colors["muted"]};
    }}
    QLabel#BookTitle {{
        font-size: 15px;
        font-weight: 700;
    }}
    QLabel#TotalTime {{
        font-size: 22px;
        font-weight: 700;
        color: {colors["accent"]};
    }}
    QPushButton, QToolButton {{
        background: {colors["input"]};
        color: {colors["text"]};
        border: 1px solid {colors["border"]};
        border-radius: 8px;
        padding: 8px 12px;
    }}
    QPushButton:hover, QToolButton:hover {{
        background: {colors["hover"]};
    }}
    QPushButton#PrimaryButton {{
        background: {colors["accent"]};
        color: {colors["accent_text"]};
        border: 1px solid {colors["accent"]};
        font-weight: 700;
    }}
    QPushButton#DangerButton {{
        color: #b42318;
        border: 1px solid rgba(180, 35, 24, 90);
    }}
    QPushButton#DangerButton:hover {{
        background: rgba(180, 35, 24, 22);
    }}
    QLineEdit, QComboBox, QSpinBox, QFontComboBox, QTextEdit, QTextBrowser, QListWidget {{
        background: {colors["input"]};
        color: {colors["text"]};
        border: 1px solid {colors["border"]};
        border-radius: 8px;
        padding: 7px;
        selection-background-color: {colors["accent"]};
        selection-color: {colors["accent_text"]};
    }}
    QComboBox QAbstractItemView {{
        background: {colors["input"]};
        color: {colors["text"]};
        border: 1px solid {colors["border"]};
        border-radius: 0px;
        padding: 4px;
        outline: 0px;
        selection-background-color: {colors["accent"]};
        selection-color: {colors["accent_text"]};
    }}
    QComboBox QAbstractItemView::item {{
        min-height: 30px;
        padding: 6px 10px;
        color: {colors["text"]};
        background: {colors["input"]};
    }}
    QComboBox QAbstractItemView::item:hover {{
        background: {colors["hover"]};
        color: {colors["text"]};
    }}
    QComboBox QAbstractItemView::item:selected {{
        background: {colors["accent"]};
        color: {colors["accent_text"]};
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 0px;
        margin: 4px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 0px;
    }}
    QScrollBar::handle:vertical {{
        background: {colors["border"]};
        border-radius: 6px;
        min-height: 30px;
    }}
    QSplitter::handle {{
        background: transparent;
    }}
    """


def reading_background(mode: str, dark: bool) -> tuple[str, str]:
    if mode == "night" or dark:
        return "#000000", "#e3e7e3"
    if mode == "eye":
        return "#edf3e5", "#2f3a2e"
    if mode == "sepia":
        return "#efe6d1", "#2f2a1f"
    if mode == "clear_green":
        return "#d9eee0", "#24372b"
    if mode == "stone_white":
        return "#f7f7f3", "#303735"
    if mode == "light_orange":
        return "#f6e5c2", "#352b1d"
    if mode == "peach":
        return "#fff2f4", "#3b2826"
    if mode == "moon":
        return "#050909", "#d7ddd6"
    if mode == "desert":
        return "#f3c88b", "#3b2a1a"
    if mode == "snow":
        return "#f7fbff", "#26333a"
    if mode == "parchment":
        return "#f0dfb8", "#3c2f20"
    return "#fcf8ee", "#243126"
