"""OmniReader Lite - 应用入口

创建 QApplication，加载样式，创建 MainWindow，执行 app.exec()。
支持 Windows 高 DPI 缩放。
启动异常捕获：任何未处理错误都会弹窗提示，而非闪退。
"""

import sys
import traceback
from pathlib import Path

# 确保项目根目录在 Python 路径中
_project_root = Path(__file__).parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))


def _show_fatal_error(message: str) -> None:
    """在应用无法正常启动时，用 ctypes 弹出 Windows 原生错误框。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "OmniReader Lite - 启动失败", 0x10)
    except Exception:
        print(f"FATAL: {message}", file=sys.stderr)


def _ensure_single_instance() -> bool:
    """确保只有一个应用实例在运行（Windows 互斥锁）。

    Returns:
        True 表示当前是唯一实例，可以继续启动。
        False 表示已有实例在运行，应退出。
    """
    try:
        import ctypes
        # 创建全局命名互斥锁
        mutex = ctypes.windll.kernel32.CreateMutexW(
            None, False, "Global\\OmniReaderLite_SingleInstance"
        )
        # ERROR_ALREADY_EXISTS = 183
        if ctypes.windll.kernel32.GetLastError() == 183:
            # 已有实例，激活已有窗口
            import ctypes.wintypes
            hwnd = ctypes.windll.user32.FindWindowW(None, "OmniReader Lite")
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)   # SW_RESTORE
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            return False
        return True
    except Exception:
        # 无法创建互斥锁时，允许启动（不阻断）
        return True


def main() -> int:
    """应用入口函数。"""
    # 单实例检测：已有实例运行时激活已有窗口并退出
    if not _ensure_single_instance():
        return 0

    try:
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import Qt
        from src.constants import APP_NAME
        from src.ui.main_window import MainWindow
        from src.ui.styles import get_stylesheet
        from src.constants import THEME_LIGHT
        from src.utils.path_utils import get_books_dir, get_cache_dir

        # 启用高 DPI 缩放
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )

        app = QApplication(sys.argv)
        app.setApplicationName(APP_NAME)

        # 全局异常钩子：防止未捕获异常导致闪退
        def _exception_hook(exc_type, exc_value, exc_tb):
            tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            print(tb_text, file=sys.stderr)
            try:
                from PyQt6.QtWidgets import QMessageBox
                msg = QMessageBox()
                msg.setIcon(QMessageBox.Icon.Critical)
                msg.setWindowTitle("OmniReader Lite - 错误")
                msg.setText(f"发生未预期的错误：\n{exc_value}")
                msg.setDetailedText(tb_text)
                msg.exec()
            except Exception:
                _show_fatal_error(f"发生未预期的错误：\n{exc_value}\n\n{tb_text[:500]}")

        sys.excepthook = _exception_hook

        # 确保数据目录存在
        get_books_dir()
        get_cache_dir()

        # 加载样式
        app.setStyleSheet(get_stylesheet(THEME_LIGHT))

        # 创建主窗口
        window = MainWindow()
        window.show()

        return app.exec()

    except Exception as e:
        tb_text = traceback.format_exc()
        _show_fatal_error(f"应用启动失败：\n{e}\n\n{tb_text[:800]}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
