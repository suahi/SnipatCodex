"""SnipatCodex 程序主入口（支持 Windows 单实例互斥锁与 --minimized 静默启动）。"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from snipat_codex import APP_DISPLAY_NAME


def _acquire_single_instance_mutex() -> object | None:
    """防止在 Windows 上重复双击打开两个冲突的后台守护进程。"""
    if sys.platform != "win32":
        return object()
    kernel32 = ctypes.windll.kernel32
    mutex = kernel32.CreateMutexW(None, False, "Global\\SnipatCodex_SingleInstance_Mutex_v1")
    ERROR_ALREADY_EXISTS = 183
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return None
    return mutex


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("SnipatCodex")
    app.setQuitOnLastWindowClosed(False)

    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        QMessageBox.information(
            None,
            APP_DISPLAY_NAME,
            "SnipatCodex 已经在后台运行中！\n请查看桌面右下角系统托盘图标并双击打开主界面。",
        )
        return 0

    from snipat_codex.ui.main_window import MainWindow

    start_minimized = "--minimized" in sys.argv
    window = MainWindow(start_minimized=start_minimized)
    # 保持引用直到事件循环退出
    app._snipat_window = window  # type: ignore[attr-defined]
    app._snipat_mutex = mutex  # type: ignore[attr-defined]
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
