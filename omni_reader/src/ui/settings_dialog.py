"""OmniReader Lite - 设置对话框

功能：
- 字体选择（系统字体列表 + 导入字体文件）
- 字号调节（滑块 10-36pt，点击即跳到指定位置）
- 裁边模式切换（全书统一 / 逐页独立）
- 护眼模式（白/黑/暖黄三主题）
"""

from PyQt6.QtCore import Qt, QPoint
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QGroupBox, QComboBox, QSlider, QLabel, QPushButton,
    QDialogButtonBox, QRadioButton, QButtonGroup, QFileDialog,
)

from src.constants import (
    FONT_SIZE_MIN, FONT_SIZE_MAX, DEFAULT_FONT_SIZE, DEFAULT_FONT_FAMILY,
    THEME_LIGHT, THEME_DARK, THEME_SEPIA, CROP_MODE_GLOBAL, CROP_MODE_PER_PAGE,
)


class JumpSlider(QSlider):
    """点击即跳到指定位置的滑块（替代 QSlider 默认的 pageStep 行为）。

    QSlider 默认点击滑槽只移动 pageStep 量，不会跳到点击位置。
    此子类重写 mousePressEvent 使点击直接跳到对应值。
    """

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            # 计算点击位置对应的值
            if self.orientation() == Qt.Orientation.Horizontal:
                # 水平滑块
                if self.isRightToLeft():
                    pos = self.width() - event.position().x()
                else:
                    pos = event.position().x()
                ratio = pos / self.width()
            else:
                # 垂直滑块
                pos = self.height() - event.position().y()
                ratio = pos / self.height()

            value = int(self.minimum() + ratio * (self.maximum() - self.minimum()))
            value = max(self.minimum(), min(value, self.maximum()))
            self.setValue(value)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        """拖动时也实时跟随鼠标位置。"""
        if self.orientation() == Qt.Orientation.Horizontal:
            if self.isRightToLeft():
                pos = self.width() - event.position().x()
            else:
                pos = event.position().x()
            ratio = pos / self.width()
        else:
            pos = self.height() - event.position().y()
            ratio = pos / self.height()

        value = int(self.minimum() + ratio * (self.maximum() - self.minimum()))
        value = max(self.minimum(), min(value, self.maximum()))
        self.setValue(value)
        event.accept()


class SettingsDialog(QDialog):
    """设置对话框。"""

    def __init__(
        self,
        parent=None,
        current_theme: str = THEME_LIGHT,
        current_font_size: int = DEFAULT_FONT_SIZE,
        current_font_family: str = DEFAULT_FONT_FAMILY,
        current_crop_mode: str = CROP_MODE_PER_PAGE,
        current_enhance: int = 0,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setFixedSize(440, 590)

        self._theme = current_theme
        self._font_size = current_font_size
        self._font_family = current_font_family
        self._crop_mode = current_crop_mode
        self._enhance = current_enhance

        self._init_ui()

    def _init_ui(self) -> None:
        """初始化 UI。"""
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # ============================================================
        # 外观设置
        # ============================================================
        appearance_group = QGroupBox("外观")
        appearance_layout = QFormLayout()

        # 主题选择
        self._theme_combo = QComboBox()
        self._theme_combo.addItem("浅色主题", THEME_LIGHT)
        self._theme_combo.addItem("深色主题", THEME_DARK)
        self._theme_combo.addItem("护眼主题", THEME_SEPIA)

        # 设置当前选中
        for i in range(self._theme_combo.count()):
            if self._theme_combo.itemData(i) == self._theme:
                self._theme_combo.setCurrentIndex(i)
                break

        appearance_layout.addRow("主题:", self._theme_combo)

        appearance_group.setLayout(appearance_layout)
        layout.addWidget(appearance_group)

        # ============================================================
        # 字体设置
        # ============================================================
        font_group = QGroupBox("字体")
        font_layout = QFormLayout()

        # 字体选择
        font_layout_h = QHBoxLayout()
        self._font_combo = QComboBox()
        self._load_system_fonts()
        # 设置当前选中
        idx = self._font_combo.findText(self._font_family)
        if idx >= 0:
            self._font_combo.setCurrentIndex(idx)
        font_layout_h.addWidget(self._font_combo)

        # 导入字体按钮
        import_font_btn = QPushButton("导入字体...")
        import_font_btn.clicked.connect(self._on_import_font)
        font_layout_h.addWidget(import_font_btn)

        font_layout.addRow("字体:", font_layout_h)

        # 字号滑块（使用 JumpSlider，点击即跳到指定位置）
        font_size_layout = QHBoxLayout()
        self._font_slider = JumpSlider(Qt.Orientation.Horizontal)
        self._font_slider.setRange(FONT_SIZE_MIN, FONT_SIZE_MAX)
        self._font_slider.setValue(self._font_size)
        self._font_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self._font_slider.setTickInterval(2)

        self._font_size_label = QLabel(f"{self._font_size}pt")
        self._font_size_label.setFixedWidth(40)

        self._font_slider.valueChanged.connect(
            lambda v: self._font_size_label.setText(f"{v}pt")
        )

        font_size_layout.addWidget(self._font_slider)
        font_size_layout.addWidget(self._font_size_label)

        font_layout.addRow("字号:", font_size_layout)

        font_group.setLayout(font_layout)
        layout.addWidget(font_group)

        # ============================================================
        # PDF 裁边设置
        # ============================================================
        crop_group = QGroupBox("PDF 裁边")
        crop_layout = QVBoxLayout()

        self._crop_btn_group = QButtonGroup(self)

        self._per_page_crop_radio = QRadioButton("逐页独立裁边（推荐）")
        self._per_page_crop_radio.setChecked(self._crop_mode == CROP_MODE_PER_PAGE)
        self._crop_btn_group.addButton(self._per_page_crop_radio)

        self._global_crop_radio = QRadioButton("全书统一裁边")
        self._global_crop_radio.setChecked(self._crop_mode == CROP_MODE_GLOBAL)
        self._crop_btn_group.addButton(self._global_crop_radio)

        crop_layout.addWidget(self._per_page_crop_radio)
        crop_layout.addWidget(self._global_crop_radio)

        # 裁边说明
        crop_note = QLabel(
            "逐页独立：每页单独裁边，裁边效果最强，扫描书可去掉绝大部分白边；"
            "个别无白边页（封面/跨页图）会略宽，翻页时可能轻微跳动。\n"
            "全书统一：取所有页面裁边矩形的并集，保证不裁掉任何内容，但会被"
            "个别无白边页拉平，导致多数页白边裁不掉。"
        )
        crop_note.setStyleSheet("color: gray; font-size: 11px;")
        crop_note.setWordWrap(True)
        crop_layout.addWidget(crop_note)

        crop_group.setLayout(crop_layout)
        layout.addWidget(crop_group)

        # ============================================================
        # 扫描件文字加深
        # ============================================================
        enhance_group = QGroupBox("扫描件文字加深（PDF）")
        enhance_layout = QVBoxLayout()

        enhance_row = QHBoxLayout()
        self._enhance_slider = JumpSlider(Qt.Orientation.Horizontal)
        self._enhance_slider.setRange(0, 100)
        self._enhance_slider.setSingleStep(5)
        self._enhance_slider.setPageStep(10)
        self._enhance_slider.setValue(int(self._enhance))
        self._enhance_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self._enhance_slider.setTickInterval(10)

        self._enhance_label = QLabel(
            "关闭" if self._enhance <= 0 else f"{self._enhance}%"
        )
        self._enhance_label.setFixedWidth(44)

        self._enhance_slider.valueChanged.connect(self._on_enhance_changed)

        enhance_row.addWidget(self._enhance_slider)
        enhance_row.addWidget(self._enhance_label)
        enhance_layout.addLayout(enhance_row)

        enhance_note = QLabel(
            "针对扫描发虚、墨色偏浅的 PDF：按页自适应拉深文字、提亮纸面。\n"
            "仅对低对比度的灰度页生效；正常文字页与彩色页（封面、图表）自动跳过。\n"
            "0 = 关闭；建议从 50% 起试，原件越淡可越高。"
        )
        enhance_note.setStyleSheet("color: gray; font-size: 11px;")
        enhance_note.setWordWrap(True)
        enhance_layout.addWidget(enhance_note)

        enhance_group.setLayout(enhance_layout)
        layout.addWidget(enhance_group)

        # ============================================================
        # 对话框按钮
        # ============================================================
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def _load_system_fonts(self) -> None:
        """加载系统字体列表到下拉框。"""
        families = QFontDatabase.families()
        self._font_combo.clear()

        # 推荐字体放在前面
        recommended = [
            "Microsoft YaHei", "SimSun", "SimHei", "KaiTi",
            "FangSong", "Noto Sans SC", "Noto Serif SC",
            "Source Han Sans SC", "Source Han Serif SC",
            "WenQuanYi Micro Hei",
        ]

        for font in recommended:
            if font in families:
                self._font_combo.addItem(font)

        self._font_combo.insertSeparator(self._font_combo.count())

        # 其他字体
        for font in sorted(families):
            if font not in recommended:
                self._font_combo.addItem(font)

    def _on_import_font(self) -> None:
        """导入外部字体文件。"""
        file_filter = "字体文件 (*.ttf *.otf *.ttc);;所有文件 (*.*)"
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择字体文件", "", file_filter
        )
        if file_path:
            font_id = QFontDatabase.addApplicationFont(file_path)
            if font_id >= 0:
                families = QFontDatabase.applicationFontFamilies(font_id)
                if families:
                    self._font_combo.addItem(families[0])
                    idx = self._font_combo.findText(families[0])
                    self._font_combo.setCurrentIndex(idx)

    def get_selected_theme(self) -> str:
        """获取选择的主题。"""
        return self._theme_combo.currentData()

    def get_font_size(self) -> int:
        """获取选择的字号。"""
        return self._font_slider.value()

    def get_font_family(self) -> str:
        """获取选择的字体族。"""
        return self._font_combo.currentText()

    def get_crop_mode(self) -> str:
        """获取选择的裁边模式。"""
        if self._per_page_crop_radio.isChecked():
            return CROP_MODE_PER_PAGE
        return CROP_MODE_GLOBAL

    def _on_enhance_changed(self, value: int) -> None:
        """更新加深强度标签。"""
        self._enhance_label.setText("关闭" if value <= 0 else f"{value}%")

    def get_enhance_strength(self) -> int:
        """获取扫描件文字加深强度（0~100）。"""
        return int(self._enhance_slider.value())
