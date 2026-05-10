from __future__ import annotations

import json
import shutil
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFontComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QDockWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from qingdu_reader.core.backup import BackupService
from qingdu_reader.core.backgrounds import ensure_default_backgrounds
from qingdu_reader.core.database import DatabaseService
from qingdu_reader.core.importers import (
    BookImporter,
    ImportErrorWithHint,
    UNSUPPORTED_READ_FORMATS,
    cover_extraction_fingerprint,
    cover_extraction_setting_key,
    cover_source_setting_key,
    epub_parse_setting_key,
    save_cover_image_file,
    strip_images_from_html,
)
from qingdu_reader.core.notifier import Notifier
from qingdu_reader.core.paths import AppPaths
from qingdu_reader.core.timefmt import compact_seconds, format_seconds

from .styles import apply_windows_11_backdrop, build_stylesheet, reading_background, windows_prefers_dark


IMAGE_BACKGROUND_MODES = {"custom_image"}


def readable_text_color(background: str, dark_fallback: bool = False) -> str:
    value = (background or "").strip().lstrip("#")
    if len(value) != 6:
        return "#e3e7e3" if dark_fallback else "#243126"
    try:
        red = int(value[0:2], 16)
        green = int(value[2:4], 16)
        blue = int(value[4:6], 16)
    except ValueError:
        return "#e3e7e3" if dark_fallback else "#243126"
    luminance = (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255
    return "#f0f4ef" if luminance < 0.42 else "#243126"


class BookCard(QFrame):
    def __init__(self, book: Any, open_callback, reset_callback, delete_callback):
        super().__init__()
        self.book = book
        self.setObjectName("Card")
        self.setMinimumWidth(250)
        self.setMaximumWidth(290)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        cover = QLabel()
        cover.setFixedSize(128, 178)
        cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cover.setStyleSheet("border-radius: 8px; background: rgba(125, 145, 170, 40);")
        cover_path = book["cover_path"]
        pixmap = QPixmap(cover_path) if cover_path and Path(cover_path).exists() else QPixmap()
        if not pixmap.isNull():
            cover.setPixmap(pixmap.scaled(128, 178, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
        else:
            cover.setText("无封面")
        layout.addWidget(cover, alignment=Qt.AlignmentFlag.AlignHCenter)

        title = QLabel(book["title"])
        title.setObjectName("BookTitle")
        title.setWordWrap(True)
        layout.addWidget(title)

        author = QLabel(book["author"] or "未知作者")
        author.setObjectName("BookMeta")
        author.setWordWrap(True)
        layout.addWidget(author)

        meta = QLabel(f"{book['format']} · 加入 {book['added_at'][:10]}")
        meta.setObjectName("BookMeta")
        layout.addWidget(meta)

        progress = QLabel(f"进度 {book['progress_percent']:.1f}% · {compact_seconds(book['total_seconds'])}")
        progress.setObjectName("BookMeta")
        layout.addWidget(progress)

        buttons = QHBoxLayout()
        open_button = QPushButton("打开")
        open_button.setObjectName("PrimaryButton")
        open_button.clicked.connect(lambda: open_callback(int(book["id"])))
        reset_button = QPushButton("重置时长")
        reset_button.clicked.connect(lambda: reset_callback(int(book["id"])))
        delete_button = QPushButton("删除")
        delete_button.setObjectName("DangerButton")
        delete_button.clicked.connect(lambda: delete_callback(int(book["id"])))
        buttons.addWidget(open_button)
        buttons.addWidget(reset_button)
        buttons.addWidget(delete_button)
        layout.addLayout(buttons)


class ShelfItemWidget(QWidget):
    def __init__(self, book: Any):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(10)

        cover = QLabel()
        cover.setFixedSize(44, 62)
        cover.setStyleSheet("border-radius: 6px; background: rgba(96,120,92,45);")
        cover_path = book["cover_path"]
        pixmap = QPixmap(cover_path) if cover_path and Path(cover_path).exists() else QPixmap()
        if not pixmap.isNull():
            cover.setPixmap(pixmap.scaled(44, 62, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
        else:
            cover.setText("书")
            cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(cover)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        title = QLabel(str(book["title"]))
        title.setObjectName("BookTitle")
        title.setMaximumHeight(24)
        title.setWordWrap(False)
        title.setText(title.text()[:20] + ("…" if len(title.text()) > 20 else ""))
        meta = QLabel(f"{book['author'] or '未知作者'} · {compact_seconds(book['total_seconds'])}")
        meta.setObjectName("BookMeta")
        meta.setMaximumHeight(20)
        text_col.addWidget(title)
        text_col.addWidget(meta)
        layout.addLayout(text_col, 1)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("清读 Reader")
        self.paths = AppPaths.create()
        self.database = DatabaseService(self.paths.database)
        self.importer = BookImporter(self.paths, self.database)
        self.backup = BackupService(self.paths, self.database)
        self.notifier = Notifier()
        self.background_images = ensure_default_backgrounds(self.paths.backgrounds)

        self.settings = self.database.get_settings()
        self.current_book: Any | None = None
        self.current_chapters: list[Any] = []
        self.current_chapter_index = 0
        self.pdf_page_index = 0
        self.pdf_zoom = 1.4
        self.pdf_doc = None
        self.reading_seconds_since_refresh = 0
        self._ignore_chapter_signal = False
        self.toolbar_pinned = False
        self.selected_shelf_book_id: int | None = None
        self.bookshelf_books: list[Any] = []
        self.pending_scroll_ratio = 0.0
        self.last_page_wheel_at = 0.0
        self.last_auto_chapter_at = 0.0

        self.root = QWidget()
        self.root.setObjectName("Root")
        self.setCentralWidget(self.root)
        self.main_layout = QHBoxLayout(self.root)
        self.main_layout.setContentsMargins(18, 18, 18, 18)
        self.main_layout.setSpacing(16)

        self._build_sidebar()
        self._build_stack()
        self._build_settings_drawer()
        self._apply_theme()
        apply_windows_11_backdrop(self)
        self._auto_extract_missing_covers()
        self.refresh_bookshelf()
        self._refresh_timer_text()

        self.read_timer = QTimer(self)
        self.read_timer.setInterval(1000)
        self.read_timer.timeout.connect(self._tick_reading)
        self.read_timer.start()

        self.reminder_timer = QTimer(self)
        self.reminder_timer.setInterval(1000)
        self.reminder_timer.timeout.connect(self._tick_custom_reminder)
        self.reminder_timer.start()

        self.theme_timer = QTimer(self)
        self.theme_timer.setInterval(60000)
        self.theme_timer.timeout.connect(self._apply_theme)
        self.theme_timer.start()

        self.toolbar_hide_timer = QTimer(self)
        self.toolbar_hide_timer.setSingleShot(True)
        self.toolbar_hide_timer.setInterval(1500)
        self.toolbar_hide_timer.timeout.connect(self._auto_hide_toolbar)

        self.progress_save_timer = QTimer(self)
        self.progress_save_timer.setSingleShot(True)
        self.progress_save_timer.setInterval(350)
        self.progress_save_timer.timeout.connect(self.save_current_progress)

    def _build_sidebar(self) -> None:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(278)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        title = QLabel("清读 Reader")
        title.setObjectName("AppTitle")
        layout.addWidget(title)

        subtitle = QLabel("安静一点，读久一点，也记得休息。")
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        layout.addSpacing(8)
        layout.addWidget(QLabel("总阅读时长"))
        self.total_time_label = QLabel("0秒")
        self.total_time_label.setObjectName("TotalTime")
        layout.addWidget(self.total_time_label)

        self.today_time_label = QLabel("今日 0秒")
        self.today_time_label.setObjectName("Muted")
        layout.addWidget(self.today_time_label)

        import_button = QPushButton("导入书籍")
        import_button.setObjectName("PrimaryButton")
        import_button.clicked.connect(self.import_books)
        layout.addWidget(import_button)

        shelf_button = QPushButton("返回书架")
        shelf_button.clicked.connect(self.show_bookshelf)
        layout.addWidget(shelf_button)

        layout.addSpacing(8)
        timer_label = QLabel("自定义护眼提醒")
        timer_label.setObjectName("BookTitle")
        layout.addWidget(timer_label)
        timer_row = QHBoxLayout()
        self.timer_minutes = QSpinBox()
        self.timer_minutes.setRange(1, 480)
        self.timer_minutes.setValue(int(self.settings.get("custom_timer_minutes", "30")))
        self.timer_minutes.setSuffix(" 分钟")
        timer_row.addWidget(self.timer_minutes)
        self.start_timer_button = QPushButton("开始")
        self.start_timer_button.clicked.connect(self.start_custom_timer)
        timer_row.addWidget(self.start_timer_button)
        layout.addLayout(timer_row)
        self.cancel_timer_button = QPushButton("取消当前定时")
        self.cancel_timer_button.clicked.connect(self.cancel_custom_timer)
        layout.addWidget(self.cancel_timer_button)
        self.custom_timer_label = QLabel("未设置")
        self.custom_timer_label.setObjectName("Muted")
        self.custom_timer_label.setWordWrap(True)
        layout.addWidget(self.custom_timer_label)

        layout.addSpacing(8)
        settings_label = QLabel("阅读设置")
        settings_label.setObjectName("BookTitle")
        layout.addWidget(settings_label)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("跟随系统", "system")
        self.theme_combo.addItem("白天", "light")
        self.theme_combo.addItem("黑夜", "dark")
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(self.settings.get("theme", "system"))))
        self.theme_combo.currentIndexChanged.connect(self.save_settings_from_controls)

        theme_quick_row = QHBoxLayout()
        day_button = QPushButton("白天")
        day_button.clicked.connect(lambda: self.set_theme_quick("light"))
        night_button = QPushButton("黑夜")
        night_button.clicked.connect(lambda: self.set_theme_quick("dark"))
        theme_quick_row.addWidget(day_button)
        theme_quick_row.addWidget(night_button)
        layout.addLayout(theme_quick_row)

        self.daily_limit_spin = QSpinBox()
        self.daily_limit_spin.setRange(10, 600)
        self.daily_limit_spin.setSuffix(" 分钟每日提醒")
        self.daily_limit_spin.setValue(max(10, int(int(self.settings.get("daily_limit_seconds", "7200")) / 60)))
        self.daily_limit_spin.valueChanged.connect(self.save_settings_from_controls)
        layout.addWidget(self.daily_limit_spin)

        backup_row = QHBoxLayout()
        export_button = QPushButton("导出备份")
        export_button.clicked.connect(self.export_backup)
        import_backup_button = QPushButton("恢复备份")
        import_backup_button.clicked.connect(self.restore_backup)
        backup_row.addWidget(export_button)
        backup_row.addWidget(import_backup_button)
        layout.addLayout(backup_row)

        layout.addStretch(1)
        data_label = QLabel(f"数据目录：\n{self.paths.root}")
        data_label.setObjectName("SmallText")
        data_label.setWordWrap(True)
        layout.addWidget(data_label)

        self.main_layout.addWidget(sidebar)
        self.sidebar = sidebar

    def _build_stack(self) -> None:
        self.stack = QStackedWidget()
        self.main_layout.addWidget(self.stack, 1)
        self._build_bookshelf()
        self._build_reader()

    def _build_settings_drawer(self) -> None:
        self.settings_drawer = QDockWidget("阅读设置", self)
        self.settings_drawer.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea)
        self.settings_drawer.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.settings_drawer.setFloating(False)
        self.settings_drawer.setObjectName("ReaderDrawer")
        self.settings_drawer.setMinimumWidth(300)
        self.settings_drawer.setMaximumWidth(360)

        drawer_widget = QFrame()
        drawer_widget.setObjectName("DrawerPanel")
        drawer_layout = QVBoxLayout(drawer_widget)
        drawer_layout.setContentsMargins(14, 14, 14, 14)
        drawer_layout.setSpacing(10)

        drawer_title = QLabel("阅读设置")
        drawer_title.setObjectName("BookTitle")
        drawer_layout.addWidget(drawer_title)
        drawer_layout.addWidget(self.theme_combo)
        drawer_layout.addWidget(self.font_combo if hasattr(self, "font_combo") else QLabel(""))
        drawer_layout.addWidget(self.font_size_spin if hasattr(self, "font_size_spin") else QLabel(""))
        drawer_layout.addWidget(self.background_combo if hasattr(self, "background_combo") else QLabel(""))
        drawer_layout.addWidget(self.custom_color_button if hasattr(self, "custom_color_button") else QLabel(""))
        drawer_layout.addWidget(self.custom_image_button if hasattr(self, "custom_image_button") else QLabel(""))
        drawer_layout.addWidget(self.epub_images_check if hasattr(self, "epub_images_check") else QLabel(""))
        drawer_layout.addWidget(self.turn_combo if hasattr(self, "turn_combo") else QLabel(""))
        drawer_layout.addWidget(self.wheel_combo if hasattr(self, "wheel_combo") else QLabel(""))
        drawer_layout.addStretch(1)

        close_drawer = QPushButton("关闭")
        close_drawer.clicked.connect(self.settings_drawer.hide)
        drawer_layout.addWidget(close_drawer)

        self.settings_drawer.setWidget(drawer_widget)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.settings_drawer)
        self.settings_drawer.hide()

    def _build_bookshelf(self) -> None:
        self.bookshelf_page = QWidget()
        layout = QVBoxLayout(self.bookshelf_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        top = QHBoxLayout()
        heading = QLabel("书架")
        heading.setObjectName("AppTitle")
        top.addWidget(heading)
        top.addStretch(1)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索书名或作者")
        self.search_input.textChanged.connect(self.refresh_bookshelf)
        self.search_input.setMinimumWidth(280)
        top.addWidget(self.search_input)
        self.sort_combo = QComboBox()
        self.sort_combo.addItem("按导入时间（新到旧）", "added_desc")
        self.sort_combo.addItem("按导入时间（旧到新）", "added_asc")
        self.sort_combo.addItem("按书名 A-Z", "title_asc")
        self.sort_combo.addItem("按书名 Z-A", "title_desc")
        self.sort_combo.addItem("按阅读时长（高到低）", "time_desc")
        self.sort_combo.addItem("按阅读时长（低到高）", "time_asc")
        self.sort_combo.currentIndexChanged.connect(self.refresh_bookshelf)
        top.addWidget(self.sort_combo)
        layout.addLayout(top)

        body_splitter = QSplitter()
        body_splitter.setOrientation(Qt.Orientation.Horizontal)

        left_panel = QFrame()
        left_panel.setObjectName("SettingsPanel")
        left_panel.setMinimumWidth(280)
        left_panel.setMaximumWidth(360)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(10, 10, 10, 10)
        left_layout.setSpacing(8)
        left_layout.addWidget(QLabel("书籍库"))
        self.shelf_list = QListWidget()
        self.shelf_list.setObjectName("ShelfList")
        self.shelf_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.shelf_list.currentRowChanged.connect(self.on_shelf_row_changed)
        self.shelf_list.itemDoubleClicked.connect(lambda _: self.open_selected_shelf_book())
        left_layout.addWidget(self.shelf_list, 1)
        body_splitter.addWidget(left_panel)

        right_panel = QFrame()
        right_panel.setObjectName("ReaderSurface")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(20, 20, 20, 20)
        right_layout.setSpacing(14)
        self.preview_cover = QLabel()
        self.preview_cover.setFixedSize(220, 300)
        self.preview_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_cover.setStyleSheet("border-radius: 10px; background: rgba(93, 120, 90, 45);")
        right_layout.addWidget(self.preview_cover, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.preview_title = QLabel("从左侧选择一本书")
        self.preview_title.setObjectName("AppTitle")
        self.preview_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right_layout.addWidget(self.preview_title)
        self.preview_meta = QLabel("书名、作者、进度会显示在这里")
        self.preview_meta.setObjectName("BookMeta")
        self.preview_meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_meta.setWordWrap(True)
        right_layout.addWidget(self.preview_meta)
        preview_buttons = QHBoxLayout()
        self.open_selected_button = QPushButton("开始阅读")
        self.open_selected_button.setObjectName("PrimaryButton")
        self.open_selected_button.clicked.connect(self.open_selected_shelf_book)
        self.reset_selected_button = QPushButton("重置时长")
        self.reset_selected_button.clicked.connect(self.reset_selected_shelf_book)
        self.delete_selected_button = QPushButton("删除书籍")
        self.delete_selected_button.setObjectName("DangerButton")
        self.delete_selected_button.clicked.connect(self.delete_selected_shelf_book)
        preview_buttons.addWidget(self.open_selected_button)
        preview_buttons.addWidget(self.reset_selected_button)
        preview_buttons.addWidget(self.delete_selected_button)
        right_layout.addLayout(preview_buttons)
        self.set_cover_button = QPushButton("设置封面")
        self.set_cover_button.clicked.connect(self.set_selected_shelf_cover)
        right_layout.addWidget(self.set_cover_button)
        right_layout.addStretch(1)
        body_splitter.addWidget(right_panel)
        body_splitter.setStretchFactor(1, 1)

        layout.addWidget(body_splitter, 1)
        self.stack.addWidget(self.bookshelf_page)

    def _build_reader(self) -> None:
        self.reader_page = QWidget()
        layout = QVBoxLayout(self.reader_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        toolbar = QFrame()
        toolbar.setObjectName("ReaderToolbar")
        toolbar.setMaximumHeight(56)
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(12, 10, 12, 10)
        toolbar_layout.setSpacing(8)
        self.reader_toolbar = toolbar

        back = QPushButton("返回")
        back.clicked.connect(self.show_bookshelf)
        toolbar_layout.addWidget(back)

        self.reader_title = QLabel("未打开书籍")
        self.reader_title.setObjectName("BookTitle")
        self.reader_title.setMinimumWidth(180)
        toolbar_layout.addWidget(self.reader_title, 1)

        self.font_combo = QFontComboBox()
        self.font_combo.setCurrentText(self.settings.get("font_family", "Microsoft YaHei UI"))
        self.font_combo.currentFontChanged.connect(self.save_settings_from_controls)

        self.font_size_spin = QSpinBox()
        self.font_size_spin.setRange(12, 42)
        self.font_size_spin.setValue(int(self.settings.get("font_size", "20")))
        self.font_size_spin.valueChanged.connect(self.save_settings_from_controls)

        self.background_combo = QComboBox()
        self.background_combo.addItem("米白", "paper")
        self.background_combo.addItem("护眼绿", "eye")
        self.background_combo.addItem("黑夜", "night")
        self.background_combo.addItem("暖米", "sepia")
        self.background_combo.addItem("清晰绿", "clear_green")
        self.background_combo.addItem("泥石白", "stone_white")
        self.background_combo.addItem("浅桔黄", "light_orange")
        self.background_combo.addItem("自定义颜色", "custom_color")
        self.background_combo.addItem("自定义图片", "custom_image")
        self.background_combo.setCurrentIndex(max(0, self.background_combo.findData(self.settings.get("background_mode", "paper"))))
        self.background_combo.currentIndexChanged.connect(self.save_settings_from_controls)

        self.custom_color_button = QPushButton("选择背景颜色")
        self.custom_color_button.clicked.connect(self.choose_custom_background_color)
        self.custom_image_button = QPushButton("选择背景图片")
        self.custom_image_button.clicked.connect(self.choose_custom_background_image)

        self.epub_images_check = QCheckBox("加载 EPUB 图片")
        self.epub_images_check.setChecked(self.settings.get("load_epub_images", "1") == "1")
        self.epub_images_check.toggled.connect(self.save_settings_from_controls)

        self.turn_combo = QComboBox()
        self.turn_combo.addItem("点击翻页", "click")
        self.turn_combo.addItem("按钮翻页", "button")
        self.turn_combo.setCurrentIndex(max(0, self.turn_combo.findData(self.settings.get("page_turn_mode", "click"))))
        self.turn_combo.currentIndexChanged.connect(self.save_settings_from_controls)

        self.wheel_combo = QComboBox()
        self.wheel_combo.addItem("滚轮滚动", "scroll")
        self.wheel_combo.addItem("滚轮翻页", "page")
        self.wheel_combo.setCurrentIndex(max(0, self.wheel_combo.findData(self.settings.get("wheel_mode", "scroll"))))
        self.wheel_combo.currentIndexChanged.connect(self.save_settings_from_controls)

        self.pdf_mode_combo = QComboBox()
        self.pdf_mode_combo.addItem("PDF 原版", "page")
        self.pdf_mode_combo.addItem("PDF 文本", "text")
        self.pdf_mode_combo.setCurrentIndex(max(0, self.pdf_mode_combo.findData(self.settings.get("pdf_mode", "page"))))
        self.pdf_mode_combo.currentIndexChanged.connect(self.change_pdf_mode)
        toolbar_layout.addWidget(self.pdf_mode_combo)

        bookmark_button = QPushButton("书签")
        bookmark_button.clicked.connect(self.add_bookmark)
        toolbar_layout.addWidget(bookmark_button)

        menu_button = QPushButton("菜单")
        menu_button.clicked.connect(self.toggle_center_menu)
        toolbar_layout.addWidget(menu_button)

        setting_button = QPushButton("设置")
        setting_button.clicked.connect(self.toggle_settings_drawer)
        toolbar_layout.addWidget(setting_button)

        self.reader_center = QWidget()
        self.reader_center.setObjectName("ReaderCenter")
        center_layout = QVBoxLayout(self.reader_center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)

        splitter = QSplitter()
        splitter.setOrientation(Qt.Orientation.Horizontal)

        nav_panel = QFrame()
        nav_panel.setObjectName("SettingsPanel")
        nav_panel.setMinimumWidth(260)
        nav_panel.setMaximumWidth(280)
        nav_layout = QVBoxLayout(nav_panel)
        nav_layout.addWidget(QLabel("目录"))
        self.chapter_list = QListWidget()
        self.chapter_list.currentRowChanged.connect(self.select_chapter)
        nav_layout.addWidget(self.chapter_list, 2)
        nav_layout.addWidget(QLabel("书签笔记"))
        self.bookmark_list = QListWidget()
        self.bookmark_list.itemDoubleClicked.connect(self.open_bookmark_item)
        nav_layout.addWidget(self.bookmark_list, 1)
        self.nav_panel = nav_panel
        splitter.addWidget(self.nav_panel)

        surface = QFrame()
        surface.setObjectName("ReaderCanvas")
        surface_layout = QVBoxLayout(surface)
        surface_layout.setContentsMargins(0, 0, 0, 0)
        surface_layout.setSpacing(0)

        self.reader_stack = QStackedWidget()
        self.reader_stack.setObjectName("ReaderStack")

        self.text_view = QTextBrowser()
        self.text_view.setReadOnly(True)
        self.text_view.setOpenExternalLinks(False)
        self.text_view.setFrameShape(QFrame.Shape.NoFrame)
        self.text_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.text_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.text_view.viewport().setMouseTracking(True)
        self.text_view.viewport().installEventFilter(self)
        self.reader_stack.addWidget(self.text_view)

        self.pdf_scroll = QScrollArea()
        self.pdf_scroll.setWidgetResizable(True)
        self.pdf_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.pdf_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.pdf_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.pdf_label = QLabel()
        self.pdf_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pdf_label.setMinimumSize(QSize(400, 500))
        self.pdf_scroll.setWidget(self.pdf_label)
        self.pdf_scroll.viewport().setMouseTracking(True)
        self.pdf_scroll.viewport().installEventFilter(self)
        self.reader_stack.addWidget(self.pdf_scroll)
        surface_layout.addWidget(self.reader_stack, 1)

        self.prev_button = QPushButton("上一页/章")
        self.prev_button.clicked.connect(self.previous_unit)
        self.next_button = QPushButton("下一页/章")
        self.next_button.clicked.connect(self.next_unit)
        self.progress_label = QLabel("0%")
        self.progress_label.setObjectName("Muted")
        self.prev_button.hide()
        self.next_button.hide()
        self.progress_label.hide()

        splitter.addWidget(surface)
        splitter.setStretchFactor(1, 1)
        center_layout.addWidget(splitter, 1)
        layout.addWidget(self.reader_center, 1)

        self.center_menu = QFrame(self.reader_center)
        self.center_menu.setObjectName("CenterMenu")
        self.center_menu.hide()
        menu_layout = QHBoxLayout(self.center_menu)
        menu_layout.setContentsMargins(10, 8, 10, 8)
        menu_layout.setSpacing(8)
        menu_prev = QPushButton("上一章")
        menu_prev.clicked.connect(self.previous_chapter)
        menu_next = QPushButton("下一章")
        menu_next.clicked.connect(self.next_chapter)
        menu_catalog = QPushButton("目录")
        menu_catalog.clicked.connect(self.toggle_catalog_panel)
        menu_setting = QPushButton("设置")
        menu_setting.clicked.connect(self.toggle_settings_drawer)
        menu_theme = QPushButton("白天/黑夜")
        menu_theme.clicked.connect(self.toggle_day_night)
        menu_back = QPushButton("返回")
        menu_back.clicked.connect(self.show_bookshelf)
        menu_layout.addWidget(menu_prev)
        menu_layout.addWidget(menu_next)
        menu_layout.addWidget(menu_catalog)
        menu_layout.addWidget(menu_setting)
        menu_layout.addWidget(menu_theme)
        menu_layout.addWidget(menu_back)

        self.reader_toolbar.setParent(self.reader_center)
        self.reader_toolbar.raise_()

        self.nav_panel.hide()
        self.reader_toolbar.hide()
        self.stack.addWidget(self.reader_page)

    def eventFilter(self, watched, event) -> bool:
        if hasattr(self, "text_view") and hasattr(self, "pdf_scroll") and watched in (self.text_view.viewport(), self.pdf_scroll.viewport()):
            if event.type() == QEvent.Type.Wheel:
                delta = event.angleDelta().y()
                if self.settings.get("wheel_mode", "scroll") == "page":
                    now = time.monotonic()
                    if now - self.last_page_wheel_at < 0.28:
                        return True
                    self.last_page_wheel_at = now
                    if delta < 0:
                        self.next_unit()
                        return True
                    if delta > 0:
                        self.previous_unit()
                        return True
                if watched == self.text_view.viewport() and self.reader_stack.currentWidget() == self.text_view:
                    self._smooth_text_wheel(delta)
                    return True
        if event.type() == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                width = watched.width()
                center_left = width * 0.38
                center_right = width * 0.62
                if center_left <= event.position().x() <= center_right:
                    self.toggle_center_menu()
                    return True
                if self.settings.get("page_turn_mode") == "click":
                    if event.position().x() > width * 0.72:
                        self.next_unit()
                        return True
                    if event.position().x() < width * 0.28:
                        self.previous_unit()
                        return True
        return super().eventFilter(watched, event)

    def _apply_theme(self) -> None:
        self.settings = self.database.get_settings()
        if self.settings.get("background_mode") in {"peach", "moon", "desert", "snow", "parchment"}:
            self.database.set_setting("background_mode", "paper")
            self.settings = self.database.get_settings()
        QApplication.instance().setStyleSheet(build_stylesheet(self.settings.get("theme", "system")))
        self.apply_reading_style()
        if hasattr(self, "reader_center"):
            self._position_center_menu()

    def apply_reading_style(self) -> None:
        dark = windows_prefers_dark() if self.settings.get("theme") == "system" else self.settings.get("theme") == "dark"
        bg, fg = self._current_reading_colors(dark)
        background_css = self._qt_background_css(bg)
        font_family = self.settings.get("font_family", "Microsoft YaHei UI")
        size = int(self.settings.get("font_size", "20"))
        self.text_view.setStyleSheet(
            f"""
            QTextBrowser {{
                {background_css}
                color: {fg};
                border: none;
                border-radius: 0px;
                padding: 42px 56px;
                font-family: "{font_family}";
                font-size: {size}px;
                line-height: 150%;
            }}
            """
        )
        self.reader_center.setStyleSheet(f"QWidget#ReaderCenter {{ {background_css} border: none; }}")
        self.pdf_scroll.setStyleSheet(f"QScrollArea {{ {background_css} border: none; border-radius: 0px; }}")
        self.pdf_label.setStyleSheet(f"background: transparent; border-radius: 0px; color: {fg};")

    def _current_reading_colors(self, dark: bool | None = None) -> tuple[str, str]:
        if dark is None:
            dark = windows_prefers_dark() if self.settings.get("theme") == "system" else self.settings.get("theme") == "dark"
        mode = self.settings.get("background_mode", "paper")
        if mode == "custom_color":
            color = self.settings.get("custom_background_color", "#f4e8c4")
            return color, readable_text_color(color, dark)
        return reading_background(mode, dark)

    def _current_background_image(self) -> Path | None:
        mode = self.settings.get("background_mode", "paper")
        if mode == "custom_image":
            path_text = self.settings.get("custom_background_image", "")
            path = self.paths.resolve_resource(path_text)
            return path if path and path.exists() else None
        path = self.background_images.get(mode)
        return path if path and path.exists() else None

    def _qt_background_css(self, fallback_color: str) -> str:
        image_path = self._current_background_image()
        if not image_path:
            return f"background: {fallback_color};"
        uri = image_path.resolve().as_posix()
        return f"background-color: {fallback_color}; background-image: url({uri}); background-position: center; background-repeat: no-repeat;"

    def _html_background_css(self, fallback_color: str) -> str:
        image_path = self._current_background_image()
        if not image_path:
            return f"background: {fallback_color};"
        uri = image_path.resolve().as_uri()
        return f"background-color: {fallback_color}; background-image: url('{uri}'); background-size: cover; background-position: center; background-attachment: fixed;"

    def refresh_bookshelf(self, *_args, preferred_book_id: int | None = None) -> None:
        previous_id = preferred_book_id if preferred_book_id is not None else self.selected_shelf_book_id
        if previous_id is None and self.current_book is not None:
            previous_id = int(self.current_book["id"])
        books = self.database.list_books(
            self.search_input.text() if hasattr(self, "search_input") else "",
            self.sort_combo.currentData() if hasattr(self, "sort_combo") else "added_desc",
        )
        self.bookshelf_books = books
        self.shelf_list.clear()
        self.selected_shelf_book_id = None
        target_row = 0
        for book in books:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, int(book["id"]))
            item.setSizeHint(QSize(0, 78))
            self.shelf_list.addItem(item)
            self.shelf_list.setItemWidget(item, ShelfItemWidget(book))
            if previous_id is not None and int(book["id"]) == int(previous_id):
                target_row = self.shelf_list.count() - 1
        if books:
            self.shelf_list.setCurrentRow(target_row)
            self.shelf_list.scrollToItem(self.shelf_list.item(target_row), QAbstractItemView.ScrollHint.PositionAtCenter)
        else:
            self.preview_cover.clear()
            self.preview_cover.setText("暂无书籍")
            self.preview_title.setText("先导入一本书吧")
            self.preview_meta.setText("支持 TXT / EPUB / PDF / MOBI")
            self.open_selected_button.setEnabled(False)
            self.reset_selected_button.setEnabled(False)
            self.delete_selected_button.setEnabled(False)
            self.set_cover_button.setEnabled(False)
        self._refresh_total_time()

    def on_shelf_row_changed(self, row: int) -> None:
        if row < 0 or row >= len(self.bookshelf_books):
            self.selected_shelf_book_id = None
            self.open_selected_button.setEnabled(False)
            self.reset_selected_button.setEnabled(False)
            self.delete_selected_button.setEnabled(False)
            self.set_cover_button.setEnabled(False)
            return
        book = self.bookshelf_books[row]
        self.selected_shelf_book_id = int(book["id"])
        self.open_selected_button.setEnabled(True)
        self.reset_selected_button.setEnabled(True)
        self.delete_selected_button.setEnabled(True)
        self.set_cover_button.setEnabled(True)
        self.preview_title.setText(str(book["title"]))
        self.preview_meta.setText(
            f"{book['author'] or '未知作者'}\n{book['format']} · 加入 {book['added_at'][:10]}\n进度 {book['progress_percent']:.1f}% · {compact_seconds(book['total_seconds'])}"
        )
        pixmap = QPixmap(str(book["cover_path"])) if book["cover_path"] and Path(str(book["cover_path"])).exists() else QPixmap()
        if pixmap.isNull():
            self.preview_cover.setText("无封面")
        else:
            self.preview_cover.setPixmap(
                pixmap.scaled(
                    self.preview_cover.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def open_selected_shelf_book(self) -> None:
        if self.selected_shelf_book_id is None:
            return
        self.open_book(self.selected_shelf_book_id)

    def reset_selected_shelf_book(self) -> None:
        if self.selected_shelf_book_id is None:
            return
        self.reset_book_time(self.selected_shelf_book_id)

    def delete_selected_shelf_book(self) -> None:
        if self.selected_shelf_book_id is None:
            return
        self.delete_book(self.selected_shelf_book_id)

    def set_selected_shelf_cover(self) -> None:
        if self.selected_shelf_book_id is None:
            return
        self.set_book_cover(self.selected_shelf_book_id)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.WindowStateChange:
            self._refresh_total_time()
        super().changeEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_center_menu()

    def _position_center_menu(self) -> None:
        if not hasattr(self, "center_menu"):
            return
        w = min(560, max(450, self.reader_center.width() - 80))
        h = 52
        x = max(8, int((self.reader_center.width() - w) / 2))
        y = max(8, int((self.reader_center.height() - h) / 2))
        self.center_menu.setGeometry(x, y, w, h)

    def _position_reader_toolbar(self) -> None:
        if not hasattr(self, "reader_toolbar"):
            return
        margin = 18
        height = 56
        width = max(520, self.reader_center.width() - margin * 2)
        self.reader_toolbar.setGeometry(margin, margin, width, height)

    def _auto_hide_toolbar(self) -> None:
        if self.stack.currentWidget() != self.reader_page:
            return
        if self.toolbar_pinned:
            return
        if self.center_menu.isVisible() or self.settings_drawer.isVisible():
            return
        self.reader_toolbar.hide()

    def toggle_center_menu(self) -> None:
        if self.center_menu.isVisible():
            self.center_menu.hide()
            if not self.toolbar_pinned:
                self.toolbar_hide_timer.start()
            return
        self._position_center_menu()
        self.center_menu.show()
        self.toolbar_hide_timer.stop()

    def toggle_catalog_panel(self) -> None:
        visible = self.nav_panel.isVisible()
        self.nav_panel.setVisible(not visible)
        self.center_menu.hide()

    def toggle_settings_drawer(self) -> None:
        if self.settings_drawer.isVisible():
            self.settings_drawer.hide()
        else:
            self.settings_drawer.show()
            self.toolbar_hide_timer.stop()
        self.center_menu.hide()

    def toggle_day_night(self) -> None:
        mode = self.theme_combo.currentData()
        target = "dark" if mode != "dark" else "light"
        self.set_theme_quick(target)

    def set_theme_quick(self, mode: str) -> None:
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(mode)))
        self.save_settings_from_controls()

    def choose_custom_background_color(self) -> None:
        current = QColor(self.settings.get("custom_background_color", "#f4e8c4"))
        color = QColorDialog.getColor(current, self, "选择阅读背景颜色")
        if not color.isValid():
            return
        self.database.set_settings(
            {
                "background_mode": "custom_color",
                "custom_background_color": color.name(),
            }
        )
        self.settings = self.database.get_settings()
        self.background_combo.setCurrentIndex(max(0, self.background_combo.findData("custom_color")))
        self._apply_theme()
        if self.current_book:
            self.render_current()

    def choose_custom_background_image(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择阅读背景图片",
            str(Path.home()),
            "图片文件 (*.png *.jpg *.jpeg *.bmp *.webp);;所有文件 (*.*)",
        )
        if not file_path:
            return
        source = Path(file_path)
        suffix = source.suffix.lower() if source.suffix else ".png"
        target = self.paths.backgrounds / f"custom_{uuid.uuid4().hex}{suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        self.database.set_settings(
            {
                "background_mode": "custom_image",
                "custom_background_image": self.paths.relative_to_root(target) or str(target),
            }
        )
        self.settings = self.database.get_settings()
        self.background_combo.setCurrentIndex(max(0, self.background_combo.findData("custom_image")))
        self._apply_theme()
        if self.current_book:
            self.render_current()

    def _refresh_total_time(self) -> None:
        self.total_time_label.setText(format_seconds(self.database.total_reading_seconds()))
        today, _ = self.database.get_today_reading()
        self.today_time_label.setText(f"今日 {format_seconds(today)}")

    def import_books(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "导入书籍",
            str(Path.home()),
            "电子书 (*.txt *.epub *.pdf *.mobi *.azw *.azw3);;所有文件 (*.*)",
        )
        if not files:
            return
        errors: list[str] = []
        for file in files:
            try:
                self.importer.import_file(file)
            except ImportErrorWithHint as exc:
                errors.append(str(exc))
            except Exception as exc:
                errors.append(f"{Path(file).name}: {exc}")
        self.refresh_bookshelf()
        if errors:
            QMessageBox.warning(self, "部分导入失败", "\n".join(errors[:8]))

    def open_book(self, book_id: int) -> None:
        self.selected_shelf_book_id = book_id
        if self.pdf_doc is not None:
            self.pdf_doc.close()
            self.pdf_doc = None
        book = self.database.get_book(book_id)
        if not book:
            return
        if book["format"] == "EPUB":
            self._ensure_epub_html_chapters(book)
            book = self.database.get_book(book_id)
            if not book:
                return
        self.current_book = book
        self.current_chapters = self.database.get_chapters(book_id)
        self.database.mark_opened(book_id)
        self.reader_title.setText(book["title"])
        self.pdf_mode_combo.setVisible(book["format"] == "PDF")

        if book["format"] in UNSUPPORTED_READ_FORMATS or book["status"] == "unsupported":
            QMessageBox.information(
                self,
                "暂不支持直接阅读",
                f"{book['format']} 已加入书库，但首版不能直接解析。请先转换为 EPUB、PDF 或 TXT。",
            )
            return

        locator = self._parse_locator(book["current_locator"])
        if book["format"] == "PDF" and self.settings.get("pdf_mode", "page") == "page":
            self.pdf_page_index = int(locator.get("page", locator.get("chapter", 0)) or 0)
            self._open_pdf_document()
        else:
            self.current_chapter_index = int(locator.get("chapter", 0) or 0)
            self.pending_scroll_ratio = float(locator.get("scroll", 0) or 0)

        self.populate_chapters()
        self.populate_bookmarks()
        self.stack.setCurrentWidget(self.reader_page)
        self.showMaximized()
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)
        self.sidebar.hide()
        self.reader_toolbar.hide()
        self.nav_panel.hide()
        self.center_menu.hide()
        self.render_current()
        self._refresh_total_time()

    def _open_pdf_document(self) -> None:
        try:
            import fitz

            if self.pdf_doc is not None:
                self.pdf_doc.close()
            self.pdf_doc = fitz.open(str(self.current_book["library_path"]))
        except Exception as exc:
            QMessageBox.warning(self, "PDF 打开失败", str(exc))
            self.pdf_doc = None

    def populate_chapters(self) -> None:
        self._ignore_chapter_signal = True
        self.chapter_list.clear()
        for chapter in self.current_chapters:
            self.chapter_list.addItem(chapter["title"])
        if self.current_book and self.current_book["format"] == "PDF" and self.settings.get("pdf_mode") == "page":
            index = max(0, min(self.pdf_page_index, self.chapter_list.count() - 1))
        else:
            index = max(0, min(self.current_chapter_index, self.chapter_list.count() - 1))
        self.chapter_list.setCurrentRow(index)
        self._ignore_chapter_signal = False

    def populate_bookmarks(self) -> None:
        self.bookmark_list.clear()
        if not self.current_book:
            return
        for bookmark in self.database.get_bookmarks(int(self.current_book["id"])):
            locator = self._parse_locator(bookmark["locator"])
            label = f"{bookmark['created_at'][:16]} · {bookmark['note'] or '无备注'}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, locator)
            self.bookmark_list.addItem(item)

    def render_current(self) -> None:
        if not self.current_book:
            return
        fmt = self.current_book["format"]
        if fmt == "PDF" and self.settings.get("pdf_mode", "page") == "page":
            self.reader_stack.setCurrentWidget(self.pdf_scroll)
            self.render_pdf_page()
        else:
            self.reader_stack.setCurrentWidget(self.text_view)
            self.render_text_chapter()

    def render_text_chapter(self) -> None:
        if not self.current_chapters:
            self.text_view.setPlainText("没有可阅读内容。")
            return
        self.current_chapter_index = max(0, min(self.current_chapter_index, len(self.current_chapters) - 1))
        chapter = self.current_chapters[self.current_chapter_index]
        content = str(chapter["content"] or "")
        if self.current_book and self.current_book["format"] == "EPUB" and str(chapter["locator"] or "").startswith("html:"):
            if self.settings.get("load_epub_images", "1") == "1":
                self.text_view.setHtml(self._wrap_epub_html(chapter["title"], content))
            else:
                self.text_view.setPlainText(f"{chapter['title']}\n\n{strip_images_from_html(content)}")
        else:
            self.text_view.setPlainText(f"{chapter['title']}\n\n{content}")
        self._restore_text_scroll_later(self.pending_scroll_ratio)
        self.pending_scroll_ratio = 0.0
        self._set_chapter_row(self.current_chapter_index)

    def _restore_text_scroll_later(self, ratio: float) -> None:
        def restore() -> None:
            bar = self.text_view.verticalScrollBar()
            target = int(max(0.0, min(1.0, ratio)) * max(0, bar.maximum()))
            bar.setValue(target)
            self.save_current_progress()

        QTimer.singleShot(0, restore)
        QTimer.singleShot(120, restore)

    def _wrap_epub_html(self, title: str, body_html: str) -> str:
        dark = windows_prefers_dark() if self.settings.get("theme") == "system" else self.settings.get("theme") == "dark"
        bg, fg = self._current_reading_colors(dark)
        background_css = self._html_background_css(bg)
        font_family = self.settings.get("font_family", "Microsoft YaHei UI")
        size = int(self.settings.get("font_size", "20"))
        return f"""
        <html>
        <head>
        <meta charset="utf-8">
        <style>
            body {{ {background_css}; color: {fg}; font-family: '{font_family}', sans-serif; font-size: {size}px; line-height: 1.65; margin: 0; padding: 42px 56px; }}
            body::before {{ content: ""; position: fixed; inset: 0; background: rgba(255,255,255,0.08); pointer-events: none; }}
            h1, h2, h3 {{ color: {fg}; line-height: 1.35; }}
            img {{ max-width: 100%; height: auto; display: block; margin: 1em auto; }}
            p {{ margin: 0.8em 0; }}
        </style>
        </head>
        <body><h2>{title}</h2>{body_html}</body>
        </html>
        """

    def _ensure_epub_html_chapters(self, book: Any) -> None:
        book_id = int(book["id"])
        chapters = self.database.get_chapters(book_id)
        library_path = Path(str(book["library_path"]))
        if not library_path.exists():
            return
        fingerprint = self.importer.epub_parse_fingerprint(library_path)
        if (
            chapters
            and str(chapters[0]["locator"] or "").startswith("html:")
            and self.settings.get(epub_parse_setting_key(book_id)) == fingerprint
        ):
            return
        try:
            old_locator = self._parse_locator(book["current_locator"])
            old_chapter = int(old_locator.get("chapter", 0) or 0)
            old_scroll = float(old_locator.get("scroll", 0) or 0)
            old_chapter_locator = ""
            should_preserve_position = (
                old_chapter > 0
                or old_scroll > 0
                or float(book["progress_percent"] or 0) > 0
            )
            if should_preserve_position and 0 <= old_chapter < len(chapters):
                old_chapter_locator = str(chapters[old_chapter]["locator"] or "")
            parsed = self.importer._parse_epub(library_path, Path(str(book["source_path"] or library_path)), Path(str(book["cover_path"])))
            self.database.replace_chapters(book_id, parsed.chapters)
            if old_chapter_locator:
                for index, chapter in enumerate(parsed.chapters):
                    if str(chapter.get("locator") or "") == old_chapter_locator:
                        total = max(1, len(parsed.chapters))
                        self.database.update_progress(
                            book_id,
                            {"mode": "text", "chapter": index, "scroll": round(old_scroll, 5)},
                            ((index + old_scroll) / total) * 100,
                        )
                        break
            self.database.set_setting(epub_parse_setting_key(book_id), fingerprint)
            self.settings = self.database.get_settings()
        except Exception:
            return

    def render_pdf_page(self) -> None:
        if self.pdf_doc is None:
            self._open_pdf_document()
        if self.pdf_doc is None or self.pdf_doc.page_count == 0:
            self.pdf_label.setText("PDF 无法渲染。")
            return
        self.pdf_page_index = max(0, min(self.pdf_page_index, self.pdf_doc.page_count - 1))
        page = self.pdf_doc.load_page(self.pdf_page_index)
        matrix = page.rotation_matrix * page.derotation_matrix
        _ = matrix
        try:
            import fitz

            pixmap = page.get_pixmap(matrix=fitz.Matrix(self.pdf_zoom, self.pdf_zoom), alpha=False)
            image = QImage(pixmap.samples, pixmap.width, pixmap.height, pixmap.stride, QImage.Format.Format_RGB888).copy()
            self.pdf_label.setPixmap(QPixmap.fromImage(image))
            self.pdf_label.adjustSize()
        except Exception as exc:
            self.pdf_label.setText(f"PDF 渲染失败：{exc}")
        self._set_chapter_row(self.pdf_page_index)
        self.save_current_progress()

    def _set_chapter_row(self, index: int) -> None:
        if self.chapter_list.currentRow() == index:
            return
        self._ignore_chapter_signal = True
        self.chapter_list.setCurrentRow(index)
        self._ignore_chapter_signal = False

    def select_chapter(self, row: int) -> None:
        if self._ignore_chapter_signal or row < 0 or not self.current_book:
            return
        if self.current_book["format"] == "PDF" and self.settings.get("pdf_mode", "page") == "page":
            self.pdf_page_index = row
        else:
            self.current_chapter_index = row
        self.render_current()

    def previous_unit(self) -> None:
        if not self.current_book:
            return
        if self.current_book["format"] == "PDF" and self.settings.get("pdf_mode", "page") == "page":
            self.pdf_page_index = max(0, self.pdf_page_index - 1)
            self.render_current()
        else:
            if self._scroll_text_page(-1):
                return
            if self.current_chapter_index <= 0:
                return
            self.current_chapter_index = max(0, self.current_chapter_index - 1)
            self.pending_scroll_ratio = 1.0
            self.render_current()

    def next_unit(self) -> None:
        if not self.current_book:
            return
        if self.current_book["format"] == "PDF" and self.settings.get("pdf_mode", "page") == "page":
            max_index = max(0, (self.pdf_doc.page_count if self.pdf_doc else len(self.current_chapters)) - 1)
            self.pdf_page_index = min(max_index, self.pdf_page_index + 1)
            self.render_current()
        else:
            if self._scroll_text_page(1):
                return
            if self.current_chapter_index >= max(0, len(self.current_chapters) - 1):
                return
            self.current_chapter_index = min(max(0, len(self.current_chapters) - 1), self.current_chapter_index + 1)
            self.render_current()

    def previous_chapter(self) -> None:
        if not self.current_book:
            return
        self.center_menu.hide()
        if self.current_book["format"] == "PDF" and self.settings.get("pdf_mode", "page") == "page":
            self.pdf_page_index = max(0, self.pdf_page_index - 1)
        else:
            self.current_chapter_index = max(0, self.current_chapter_index - 1)
            self.pending_scroll_ratio = 0.0
        self.render_current()

    def next_chapter(self) -> None:
        if not self.current_book:
            return
        self.center_menu.hide()
        if self.current_book["format"] == "PDF" and self.settings.get("pdf_mode", "page") == "page":
            max_index = max(0, (self.pdf_doc.page_count if self.pdf_doc else len(self.current_chapters)) - 1)
            self.pdf_page_index = min(max_index, self.pdf_page_index + 1)
        else:
            self.current_chapter_index = min(max(0, len(self.current_chapters) - 1), self.current_chapter_index + 1)
            self.pending_scroll_ratio = 0.0
        self.render_current()

    def _scroll_text_page(self, direction: int) -> bool:
        if self.reader_stack.currentWidget() != self.text_view:
            return False
        bar = self.text_view.verticalScrollBar()
        page_step = max(80, int(bar.pageStep() * 0.82))
        if direction > 0:
            if bar.value() < bar.maximum():
                target = bar.value() + page_step
                bar.setValue(min(bar.maximum(), target))
                self.progress_save_timer.start()
                return True
            return self._auto_continue_text_chapter(1)
        if bar.value() > bar.minimum():
            target = bar.value() - page_step
            bar.setValue(max(bar.minimum(), target))
            self.progress_save_timer.start()
            return True
        return self._auto_continue_text_chapter(-1)

    def _smooth_text_wheel(self, delta: int) -> None:
        if delta == 0:
            return
        bar = self.text_view.verticalScrollBar()
        direction = 1 if delta < 0 else -1
        if bar.maximum() <= 0:
            self._auto_continue_text_chapter(direction)
            return
        notches = max(-3, min(3, delta / 120 if delta else 0))
        step = max(28, int(bar.pageStep() * 0.18))
        target = bar.value() - int(notches * step)
        edge_tolerance = 2
        if target >= bar.maximum():
            if bar.value() >= bar.maximum() - edge_tolerance and self._auto_continue_text_chapter(1):
                return
            target = bar.maximum()
        elif target <= bar.minimum():
            if bar.value() <= bar.minimum() + edge_tolerance and self._auto_continue_text_chapter(-1):
                return
            target = bar.minimum()
        bar.setValue(max(bar.minimum(), min(bar.maximum(), target)))
        self.progress_save_timer.start()

    def _auto_continue_text_chapter(self, direction: int, carry_pixels: int = 0) -> bool:
        if self.reader_stack.currentWidget() != self.text_view or not self.current_chapters:
            return False
        now = time.monotonic()
        if now - self.last_auto_chapter_at < 0.16:
            return True
        if direction > 0:
            if self.current_chapter_index >= len(self.current_chapters) - 1:
                return False
            self.current_chapter_index += 1
            self.pending_scroll_ratio = 0.0
        else:
            if self.current_chapter_index <= 0:
                return False
            self.current_chapter_index -= 1
            self.pending_scroll_ratio = 1.0
        self.last_auto_chapter_at = now
        self.render_current()
        if carry_pixels > 0:
            QTimer.singleShot(150, lambda d=direction, p=carry_pixels: self._apply_continued_text_scroll(d, p))
        self.progress_save_timer.start()
        return True

    def _apply_continued_text_scroll(self, direction: int, carry_pixels: int) -> None:
        if self.reader_stack.currentWidget() != self.text_view:
            return
        bar = self.text_view.verticalScrollBar()
        pixels = max(0, min(int(carry_pixels), max(0, bar.pageStep())))
        if direction > 0:
            bar.setValue(min(bar.maximum(), bar.minimum() + pixels))
        else:
            bar.setValue(max(bar.minimum(), bar.maximum() - pixels))
        self.progress_save_timer.start()

    def save_current_progress(self) -> None:
        if not self.current_book:
            return
        book_id = int(self.current_book["id"])
        fmt = self.current_book["format"]
        if fmt == "PDF" and self.settings.get("pdf_mode", "page") == "page":
            total = max(1, self.pdf_doc.page_count if self.pdf_doc else len(self.current_chapters))
            progress = ((self.pdf_page_index + 1) / total) * 100
            locator = {"mode": "page", "page": self.pdf_page_index}
        else:
            total = max(1, len(self.current_chapters))
            progress = ((self.current_chapter_index + 1) / total) * 100
            bar = self.text_view.verticalScrollBar()
            scroll = (bar.value() / bar.maximum()) if bar.maximum() else 0.0
            progress = ((self.current_chapter_index + scroll) / total) * 100
            locator = {"mode": "text", "chapter": self.current_chapter_index, "scroll": round(scroll, 5)}
        self.progress_label.setText(f"{progress:.1f}%")
        self.database.update_progress(book_id, locator, progress)

    def change_pdf_mode(self, *_args) -> None:
        self.save_settings_from_controls()
        if self.current_book and self.current_book["format"] == "PDF":
            if self.settings.get("pdf_mode") == "page":
                self._open_pdf_document()
            self.populate_chapters()
            self.render_current()

    def save_settings_from_controls(self) -> None:
        values = {
            "font_family": self.font_combo.currentFont().family() if hasattr(self, "font_combo") else self.settings.get("font_family", "Microsoft YaHei UI"),
            "font_size": str(self.font_size_spin.value()) if hasattr(self, "font_size_spin") else self.settings.get("font_size", "20"),
            "theme": self.theme_combo.currentData() if hasattr(self, "theme_combo") else self.settings.get("theme", "system"),
            "background_mode": self.background_combo.currentData() if hasattr(self, "background_combo") else self.settings.get("background_mode", "paper"),
            "custom_background_color": self.settings.get("custom_background_color", "#f4e8c4"),
            "custom_background_image": self.settings.get("custom_background_image", ""),
            "load_epub_images": "1" if hasattr(self, "epub_images_check") and self.epub_images_check.isChecked() else "0",
            "page_turn_mode": self.turn_combo.currentData() if hasattr(self, "turn_combo") else self.settings.get("page_turn_mode", "click"),
            "wheel_mode": self.wheel_combo.currentData() if hasattr(self, "wheel_combo") else self.settings.get("wheel_mode", "scroll"),
            "pdf_mode": self.pdf_mode_combo.currentData() if hasattr(self, "pdf_mode_combo") else self.settings.get("pdf_mode", "page"),
            "daily_limit_seconds": str(self.daily_limit_spin.value() * 60) if hasattr(self, "daily_limit_spin") else self.settings.get("daily_limit_seconds", "7200"),
            "custom_timer_due_at": self.settings.get("custom_timer_due_at", ""),
            "custom_timer_minutes": str(self.timer_minutes.value()) if hasattr(self, "timer_minutes") else self.settings.get("custom_timer_minutes", "30"),
        }
        self.database.set_settings(values)
        self.settings = self.database.get_settings()
        self._apply_theme()
        if self.current_book:
            self.render_current()

    def show_bookshelf(self) -> None:
        self.save_current_progress()
        current_id = int(self.current_book["id"]) if self.current_book is not None else self.selected_shelf_book_id
        self.stack.setCurrentWidget(self.bookshelf_page)
        self.main_layout.setContentsMargins(18, 18, 18, 18)
        self.main_layout.setSpacing(16)
        self.sidebar.show()
        self.settings_drawer.hide()
        self.center_menu.hide()
        self.reader_toolbar.hide()
        self.refresh_bookshelf(preferred_book_id=current_id)

    def reset_book_time(self, book_id: int) -> None:
        book = self.database.get_book(book_id)
        if not book:
            return
        response = QMessageBox.question(self, "重置阅读时长", f"确定重置《{book['title']}》的累计阅读时长吗？")
        if response == QMessageBox.StandardButton.Yes:
            self.database.reset_book_seconds(book_id)
            self.refresh_bookshelf(preferred_book_id=book_id)

    def set_book_cover(self, book_id: int) -> None:
        book = self.database.get_book(book_id)
        if not book:
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择书籍封面",
            str(Path.home()),
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*.*)",
        )
        if not file_path:
            return
        target = self._cover_target_for_book(book, "manual")
        if not save_cover_image_file(file_path, target):
            QMessageBox.warning(self, "设置封面失败", "这张图片无法作为封面读取，请换一张 PNG/JPG/WebP 图片。")
            return
        self._replace_book_cover(book_id, str(book["cover_path"] or ""), target)
        self.database.set_setting(cover_source_setting_key(book_id), "manual")
        self.database.set_setting(cover_extraction_setting_key(book_id), cover_extraction_fingerprint(book["library_path"]))
        self.refresh_bookshelf(preferred_book_id=book_id)

    def _cover_target_for_book(self, book: Any, source: str) -> Path:
        library_path = Path(str(book["library_path"] or f"book_{book['id']}"))
        token = f"{library_path.stem}_{source}_{uuid.uuid4().hex[:8]}"
        return self.paths.covers / f"{token}.png"

    def _replace_book_cover(self, book_id: int, old_cover: str, new_cover: Path) -> None:
        self.database.update_book_cover(book_id, str(new_cover))
        if old_cover and Path(old_cover) != new_cover:
            try:
                path = Path(old_cover)
                if path.exists() and self.paths.covers in path.resolve().parents:
                    path.unlink()
            except Exception:
                pass

    def _auto_extract_missing_covers(self) -> None:
        settings = self.database.get_settings()
        books = self.database.list_books(sort="added_desc")
        for book in books:
            if book["format"] not in {"EPUB", "PDF"}:
                continue
            book_id = int(book["id"])
            if settings.get(cover_source_setting_key(book_id)) == "manual":
                continue
            library_path = Path(str(book["library_path"] or ""))
            if not library_path.exists():
                continue
            fingerprint = cover_extraction_fingerprint(library_path)
            fingerprint_key = cover_extraction_setting_key(book_id)
            if settings.get(fingerprint_key) == fingerprint and book["cover_path"] and Path(str(book["cover_path"])).exists():
                continue
            target = self._cover_target_for_book(book, "auto")
            old_cover = str(book["cover_path"] or "")
            try:
                if self.importer.refresh_cover(library_path, target):
                    self._replace_book_cover(book_id, old_cover, target)
            except Exception:
                pass
            finally:
                self.database.set_setting(fingerprint_key, fingerprint)
                self.database.set_setting(cover_source_setting_key(book_id), "auto")

    def delete_book(self, book_id: int) -> None:
        book = self.database.get_book(book_id)
        if not book:
            return
        response = QMessageBox.warning(
            self,
            "删除书籍",
            f"确定从书架删除《{book['title']}》吗？\n\n会移除阅读进度、书签和本地书库副本，不会删除原始导入文件。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if response != QMessageBox.StandardButton.Yes:
            return

        if self.current_book and int(self.current_book["id"]) == book_id:
            self.current_book = None
            self.current_chapters = []
            if self.pdf_doc is not None:
                self.pdf_doc.close()
                self.pdf_doc = None

        for path_text in (book["library_path"], book["cover_path"]):
            if not path_text:
                continue
            try:
                path = Path(str(path_text))
                if path.exists() and self.paths.root in path.resolve().parents:
                    path.unlink()
            except Exception:
                pass

        try:
            assets_dir = self.paths.root / "epub_assets" / Path(str(book["library_path"])).stem
            if assets_dir.exists() and self.paths.root in assets_dir.resolve().parents:
                import shutil

                shutil.rmtree(assets_dir)
        except Exception:
            pass

        self.database.delete_book(book_id)
        self.selected_shelf_book_id = None
        self.refresh_bookshelf()

    def add_bookmark(self) -> None:
        if not self.current_book:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("添加书签")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("为当前位置添加书签"))
        note_box = QTextEdit()
        note_box.setPlaceholderText("写一点备注，也可以留空。")
        note_box.setFixedHeight(120)
        layout.addWidget(note_box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            locator = self._current_locator()
            self.database.add_bookmark(int(self.current_book["id"]), locator, note_box.toPlainText().strip())
            self.populate_bookmarks()

    def _current_locator(self) -> dict[str, Any]:
        if self.current_book and self.current_book["format"] == "PDF" and self.settings.get("pdf_mode") == "page":
            return {"mode": "page", "page": self.pdf_page_index}
        return {"mode": "text", "chapter": self.current_chapter_index}

    def open_bookmark_item(self, item: QListWidgetItem) -> None:
        locator = item.data(Qt.ItemDataRole.UserRole) or {}
        if locator.get("mode") == "page":
            self.settings["pdf_mode"] = "page"
            self.database.set_setting("pdf_mode", "page")
            self.pdf_mode_combo.setCurrentIndex(max(0, self.pdf_mode_combo.findData("page")))
            self.pdf_page_index = int(locator.get("page", 0))
        else:
            self.current_chapter_index = int(locator.get("chapter", 0))
        self.render_current()

    def start_custom_timer(self) -> None:
        minutes = self.timer_minutes.value()
        due = datetime.now() + timedelta(minutes=minutes)
        self.database.set_settings(
            {
                "custom_timer_due_at": due.isoformat(timespec="seconds"),
                "custom_timer_minutes": str(minutes),
            }
        )
        self.settings = self.database.get_settings()
        self._refresh_timer_text()

    def cancel_custom_timer(self) -> None:
        self.database.set_setting("custom_timer_due_at", "")
        self.settings = self.database.get_settings()
        self._refresh_timer_text()

    def _tick_custom_reminder(self) -> None:
        self._refresh_timer_text()
        due_text = self.settings.get("custom_timer_due_at", "")
        if not due_text:
            return
        try:
            due = datetime.fromisoformat(due_text)
        except ValueError:
            self.cancel_custom_timer()
            return
        if datetime.now() >= due:
            self.database.set_setting("custom_timer_due_at", "")
            self.settings = self.database.get_settings()
            message = "请注意用眼，请休息一下，看看远处。"
            self.notifier.notify("清读 Reader 护眼提醒", message)
            QMessageBox.warning(self, "护眼提醒", f"{message}\n\n定时已结束，阅读器将自动关闭。")
            self._refresh_timer_text()
            QApplication.quit()

    def _refresh_timer_text(self) -> None:
        due_text = self.settings.get("custom_timer_due_at", "")
        if not due_text:
            self.custom_timer_label.setText("未设置")
            return
        try:
            due = datetime.fromisoformat(due_text)
            remaining = max(0, int((due - datetime.now()).total_seconds()))
            self.custom_timer_label.setText(f"剩余 {format_seconds(remaining)}")
        except ValueError:
            self.custom_timer_label.setText("定时配置异常")

    def _tick_reading(self) -> None:
        if not self.current_book:
            return
        if self.stack.currentWidget() != self.reader_page:
            return
        if QApplication.applicationState() != Qt.ApplicationState.ApplicationActive or not self.isActiveWindow():
            return
        book_id = int(self.current_book["id"])
        daily_seconds, notice_shown = self.database.increment_reading(book_id, 1)
        self.reading_seconds_since_refresh += 1
        if self.reading_seconds_since_refresh >= 5:
            self.reading_seconds_since_refresh = 0
            self._refresh_total_time()
            refreshed = self.database.get_book(book_id)
            if refreshed:
                self.current_book = refreshed
        limit = int(self.settings.get("daily_limit_seconds", "7200"))
        if daily_seconds >= limit and not notice_shown:
            self.database.mark_daily_notice_shown()
            message = "今日累计阅读已达到护眼提醒阈值。建议关闭阅读器，休息一下，看看远处。"
            self.notifier.notify("清读 Reader 强制护眼提醒", message)
            QMessageBox.warning(self, "2小时护眼强制提醒", message)

    def export_backup(self) -> None:
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "导出阅读数据",
            str(self.paths.backups / f"qingdu-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"),
            "JSON 备份 (*.json)",
        )
        if not file_path:
            return
        try:
            path = self.backup.export_backup(file_path)
            QMessageBox.information(self, "导出完成", f"备份已保存：\n{path}")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))

    def restore_backup(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(self, "恢复阅读数据", str(self.paths.backups), "JSON 备份 (*.json)")
        if not file_path:
            return
        response = QMessageBox.warning(
            self,
            "确认恢复",
            "恢复会替换当前书架、阅读进度和设置。确定继续吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if response != QMessageBox.StandardButton.Yes:
            return
        try:
            self.backup.restore_backup(file_path)
            self.settings = self.database.get_settings()
            self._apply_theme()
            self._auto_extract_missing_covers()
            self.refresh_bookshelf()
            QMessageBox.information(self, "恢复完成", "阅读数据已恢复。")
        except Exception as exc:
            QMessageBox.warning(self, "恢复失败", str(exc))

    def _parse_locator(self, text: str | None) -> dict[str, Any]:
        if not text:
            return {"chapter": 0}
        try:
            return json.loads(text)
        except Exception:
            return {"chapter": 0}

    def closeEvent(self, event) -> None:
        self.save_current_progress()
        if self.pdf_doc is not None:
            self.pdf_doc.close()
            self.pdf_doc = None
        self.database.close()
        super().closeEvent(event)
