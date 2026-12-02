"""OmniReader Lite - QSS 样式表

支持三种主题：浅色（默认）、深色、护眼。
"""

from src.constants import THEME_LIGHT, THEME_DARK, THEME_SEPIA, HIGHLIGHT_COLORS
from PyQt6.QtGui import QColor


def get_stylesheet(theme: str = THEME_LIGHT) -> str:
    """获取指定主题的 QSS 样式表。

    Args:
        theme: 主题名称

    Returns:
        QSS 样式表字符串
    """
    themes = {
        THEME_LIGHT: _light_theme(),
        THEME_DARK: _dark_theme(),
        THEME_SEPIA: _sepia_theme(),
    }
    return themes.get(theme, _light_theme())


def get_reader_background_color(theme: str, for_text: bool = False) -> QColor:
    """获取阅读区背景色（用于底部半行遮罩），跟随主题。

    Args:
        theme: 主题名称（THEME_LIGHT / THEME_DARK / THEME_SEPIA）
        for_text: True 返回文本模式（QTextBrowser）背景色；
                  False 返回 PDF 模式（QGraphicsView 视口）背景色

    Returns:
        对应主题阅读区背景色的 QColor
    """
    if for_text:
        mapping = {
            THEME_LIGHT: "#FFFFFF",   # QTextBrowser 浅色
            THEME_DARK: "#1E1E1E",    # QTextBrowser 深色
            THEME_SEPIA: "#F5F0E8",   # QTextBrowser 护眼
        }
    else:
        mapping = {
            THEME_LIGHT: "#E8E8E8",   # QGraphicsView 浅色
            THEME_DARK: "#1A1A1A",    # QGraphicsView 深色
            THEME_SEPIA: "#E8E0D0",   # QGraphicsView 护眼
        }
    return QColor(mapping.get(theme, mapping[THEME_LIGHT]))


def _base_styles() -> str:
    """基础样式（跨主题共用）。"""
    return """
        /* 工具栏 */
        QToolBar {
            border: none;
            padding: 4px;
            spacing: 6px;
        }

        QToolBar QToolButton {
            padding: 6px 12px;
            border-radius: 4px;
            font-size: 13px;
        }

        QToolBar QToolButton:hover {
            border: 1px solid rgba(0, 0, 0, 0.1);
        }

        QToolBar QToolButton:pressed {
            border: 1px solid rgba(0, 0, 0, 0.2);
        }

        /* 状态栏 */
        QStatusBar {
            font-size: 12px;
            padding: 2px 8px;
        }

        /* 侧栏 */
        QDockWidget {
            font-size: 13px;
        }

        QDockWidget::title {
            padding: 6px;
            font-weight: bold;
        }

        /* 目录树 */
        QTreeWidget {
            border: none;
            font-size: 13px;
            outline: none;
        }

        QTreeWidget::item {
            padding: 4px 2px;
        }

        QTreeWidget::item:selected {
            border-radius: 3px;
        }

        /* 书签列表 */
        QListWidget {
            border: none;
            font-size: 13px;
            outline: none;
        }

        QListWidget::item {
            padding: 6px 4px;
        }

        QListWidget::item:selected {
            border-radius: 3px;
        }

        /* 搜索面板 */
        QLineEdit {
            padding: 6px 10px;
            border-radius: 4px;
            font-size: 13px;
        }

        /* 按钮 */
        QPushButton {
            padding: 6px 16px;
            border-radius: 4px;
            font-size: 13px;
        }

        QPushButton:hover {
            border: 1px solid rgba(0, 0, 0, 0.15);
        }

        /* 滑块 */
        QSlider::groove:horizontal {
            height: 6px;
            border-radius: 3px;
        }

        QSlider::handle:horizontal {
            width: 16px;
            height: 16px;
            margin: -5px 0;
            border-radius: 8px;
        }

        /* 滚动条 */
        QScrollBar:vertical {
            width: 8px;
            border: none;
        }

        QScrollBar::handle:vertical {
            border-radius: 4px;
            min-height: 30px;
        }

        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
            height: 0px;
        }

        /* Tab 标签 */
        QTabWidget::pane {
            border: none;
        }

        QTabBar::tab {
            padding: 8px 16px;
            border-top-left-radius: 4px;
            border-top-right-radius: 4px;
            font-size: 12px;
        }

        /* 进度条 */
        QProgressBar {
            border-radius: 3px;
            text-align: center;
            font-size: 11px;
            height: 16px;
        }

        QProgressBar::chunk {
            border-radius: 3px;
        }

        /* 对话框 */
        QDialog {
            font-size: 13px;
        }

        /* 浮动工具条 */
        QFrame[frameShape="6"] {
            border-radius: 6px;
            padding: 4px;
        }
    """


def _light_theme() -> str:
    """浅色主题。"""
    return _base_styles() + """
        QMainWindow {
            background-color: #FFFFFF;
        }

        QToolBar {
            background-color: #F8F9FA;
            border-bottom: 1px solid #E0E0E0;
        }

        QToolBar QToolButton {
            background: transparent;
            color: #333333;
        }

        QToolBar QToolButton:hover {
            background-color: #E8EAED;
        }

        QToolBar QToolButton:pressed {
            background-color: #DADCE0;
        }

        QStatusBar {
            background-color: #F8F9FA;
            color: #666666;
            border-top: 1px solid #E0E0E0;
        }

        QDockWidget {
            background-color: #FFFFFF;
            color: #333333;
        }

        QDockWidget::title {
            background-color: #F8F9FA;
            border-bottom: 1px solid #E0E0E0;
        }

        QTreeWidget {
            background-color: #FFFFFF;
            color: #333333;
        }

        QTreeWidget::item:selected {
            background-color: #E3F2FD;
            color: #1565C0;
        }

        QTreeWidget::item:hover {
            background-color: #F5F5F5;
        }

        QListWidget {
            background-color: #FFFFFF;
            color: #333333;
        }

        QListWidget::item:selected {
            background-color: #E3F2FD;
            color: #1565C0;
        }

        QListWidget::item:hover {
            background-color: #F5F5F5;
        }

        QLineEdit {
            background-color: #FFFFFF;
            border: 1px solid #CCCCCC;
            color: #333333;
        }

        QLineEdit:focus {
            border: 1px solid #1976D2;
        }

        QPushButton {
            background-color: #1976D2;
            color: white;
            border: none;
        }

        QPushButton:hover {
            background-color: #1565C0;
        }

        QPushButton:pressed {
            background-color: #0D47A1;
        }

        QPushButton[secondary="true"] {
            background-color: #F5F5F5;
            color: #333333;
            border: 1px solid #CCCCCC;
        }

        QPushButton[secondary="true"]:hover {
            background-color: #E0E0E0;
        }

        QSlider::groove:horizontal {
            background-color: #E0E0E0;
        }

        QSlider::handle:horizontal {
            background-color: #1976D2;
        }

        QScrollBar:vertical {
            background-color: transparent;
        }

        QScrollBar::handle:vertical {
            background-color: #C0C0C0;
        }

        QScrollBar::handle:vertical:hover {
            background-color: #A0A0A0;
        }

        QTabBar::tab {
            background-color: #F5F5F5;
            color: #666666;
            border: 1px solid #E0E0E0;
        }

        QTabBar::tab:selected {
            background-color: #FFFFFF;
            color: #1976D2;
            border-bottom: 2px solid #1976D2;
        }

        QProgressBar {
            background-color: #E0E0E0;
            color: #333333;
        }

        QProgressBar::chunk {
            background-color: #1976D2;
        }

        QGraphicsView {
            background-color: #E8E8E8;
        }

        QTextBrowser {
            background-color: #FFFFFF;
            color: #333333;
            border: none;
        }
    """


def _dark_theme() -> str:
    """深色主题。"""
    return _base_styles() + """
        QMainWindow {
            background-color: #1E1E1E;
        }

        QToolBar {
            background-color: #2D2D2D;
            border-bottom: 1px solid #3D3D3D;
        }

        QToolBar QToolButton {
            background: transparent;
            color: #CCCCCC;
        }

        QToolBar QToolButton:hover {
            background-color: #3D3D3D;
        }

        QToolBar QToolButton:pressed {
            background-color: #4D4D4D;
        }

        QStatusBar {
            background-color: #2D2D2D;
            color: #AAAAAA;
            border-top: 1px solid #3D3D3D;
        }

        QDockWidget {
            background-color: #252525;
            color: #CCCCCC;
        }

        QDockWidget::title {
            background-color: #2D2D2D;
            border-bottom: 1px solid #3D3D3D;
        }

        QTreeWidget {
            background-color: #252525;
            color: #CCCCCC;
        }

        QTreeWidget::item:selected {
            background-color: #0D47A1;
            color: #90CAF9;
        }

        QTreeWidget::item:hover {
            background-color: #333333;
        }

        QListWidget {
            background-color: #252525;
            color: #CCCCCC;
        }

        QListWidget::item:selected {
            background-color: #0D47A1;
            color: #90CAF9;
        }

        QListWidget::item:hover {
            background-color: #333333;
        }

        QLineEdit {
            background-color: #333333;
            border: 1px solid #555555;
            color: #CCCCCC;
        }

        QLineEdit:focus {
            border: 1px solid #42A5F5;
        }

        QPushButton {
            background-color: #1976D2;
            color: white;
            border: none;
        }

        QPushButton:hover {
            background-color: #1565C0;
        }

        QPushButton:pressed {
            background-color: #0D47A1;
        }

        QPushButton[secondary="true"] {
            background-color: #333333;
            color: #CCCCCC;
            border: 1px solid #555555;
        }

        QPushButton[secondary="true"]:hover {
            background-color: #444444;
        }

        QSlider::groove:horizontal {
            background-color: #555555;
        }

        QSlider::handle:horizontal {
            background-color: #42A5F5;
        }

        QScrollBar:vertical {
            background-color: transparent;
        }

        QScrollBar::handle:vertical {
            background-color: #555555;
        }

        QScrollBar::handle:vertical:hover {
            background-color: #666666;
        }

        QTabBar::tab {
            background-color: #2D2D2D;
            color: #AAAAAA;
            border: 1px solid #3D3D3D;
        }

        QTabBar::tab:selected {
            background-color: #1E1E1E;
            color: #42A5F5;
            border-bottom: 2px solid #42A5F5;
        }

        QProgressBar {
            background-color: #555555;
            color: #CCCCCC;
        }

        QProgressBar::chunk {
            background-color: #42A5F5;
        }

        QGraphicsView {
            background-color: #1A1A1A;
        }

        QTextBrowser {
            background-color: #1E1E1E;
            color: #CCCCCC;
            border: none;
        }
    """


def _sepia_theme() -> str:
    """护眼主题（暖黄色调）。"""
    return _base_styles() + """
        QMainWindow {
            background-color: #F5F0E8;
        }

        QToolBar {
            background-color: #EDE6D8;
            border-bottom: 1px solid #D5CCBC;
        }

        QToolBar QToolButton {
            background: transparent;
            color: #5D4E37;
        }

        QToolBar QToolButton:hover {
            background-color: #DDD4C4;
        }

        QToolBar QToolButton:pressed {
            background-color: #CFC4B0;
        }

        QStatusBar {
            background-color: #EDE6D8;
            color: #8B7D6B;
            border-top: 1px solid #D5CCBC;
        }

        QDockWidget {
            background-color: #F5F0E8;
            color: #5D4E37;
        }

        QDockWidget::title {
            background-color: #EDE6D8;
            border-bottom: 1px solid #D5CCBC;
        }

        QTreeWidget {
            background-color: #F5F0E8;
            color: #5D4E37;
        }

        QTreeWidget::item:selected {
            background-color: #E0D5C0;
            color: #795548;
        }

        QTreeWidget::item:hover {
            background-color: #EDE6D8;
        }

        QListWidget {
            background-color: #F5F0E8;
            color: #5D4E37;
        }

        QListWidget::item:selected {
            background-color: #E0D5C0;
            color: #795548;
        }

        QListWidget::item:hover {
            background-color: #EDE6D8;
        }

        QLineEdit {
            background-color: #FAF5ED;
            border: 1px solid #D5CCBC;
            color: #5D4E37;
        }

        QLineEdit:focus {
            border: 1px solid #8D6E63;
        }

        QPushButton {
            background-color: #8D6E63;
            color: #FFFFFF;
            border: none;
        }

        QPushButton:hover {
            background-color: #795548;
        }

        QPushButton:pressed {
            background-color: #6D4C41;
        }

        QPushButton[secondary="true"] {
            background-color: #EDE6D8;
            color: #5D4E37;
            border: 1px solid #D5CCBC;
        }

        QPushButton[secondary="true"]:hover {
            background-color: #DDD4C4;
        }

        QSlider::groove:horizontal {
            background-color: #D5CCBC;
        }

        QSlider::handle:horizontal {
            background-color: #8D6E63;
        }

        QScrollBar:vertical {
            background-color: transparent;
        }

        QScrollBar::handle:vertical {
            background-color: #C5BAA8;
        }

        QScrollBar::handle:vertical:hover {
            background-color: #B5AA98;
        }

        QTabBar::tab {
            background-color: #EDE6D8;
            color: #8B7D6B;
            border: 1px solid #D5CCBC;
        }

        QTabBar::tab:selected {
            background-color: #F5F0E8;
            color: #8D6E63;
            border-bottom: 2px solid #8D6E63;
        }

        QProgressBar {
            background-color: #D5CCBC;
            color: #5D4E37;
        }

        QProgressBar::chunk {
            background-color: #8D6E63;
        }

        QGraphicsView {
            background-color: #E8E0D0;
        }

        QTextBrowser {
            background-color: #F5F0E8;
            color: #5D4E37;
            border: none;
        }
    """
