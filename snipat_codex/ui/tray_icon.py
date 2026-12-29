"""系统托盘图标与动态状态徽章绘制（无需外部图片资源，单文件打包零丢失）。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from snipat_codex import APP_DISPLAY_NAME


def make_status_icon(bg_hex: str = "#16a34a", letter: str = "S") -> QIcon:
    """动态绘制高清圆角状态图标。"""
    size = 64
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(bg_hex))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, size - 8, size - 8, 16, 16)

    painter.setPen(QColor("#ffffff"))
    font = QFont("Segoe UI", 30, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, letter)
    painter.end()
    return QIcon(pix)


class AppTrayIcon(QSystemTrayIcon):
    """右下角托盘图标与右键快捷菜单。"""

    open_requested = Signal()
    toggle_monitoring_requested = Signal()
    test_email_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._icons = {
            "active": make_status_icon("#16a34a", "S"),
            "paused": make_status_icon("#6b7280", "S"),
            "quota": make_status_icon("#d97706", "S"),
            "alert": make_status_icon("#dc2626", "!"),
        }
        self.setIcon(self._icons["active"])
        self.setToolTip(APP_DISPLAY_NAME)

        menu = QMenu()
        self.act_open = QAction("打开主界面", menu)
        self.act_toggle = QAction("暂停后台守护", menu)
        self.act_test_mail = QAction("发送测试邮件", menu)
        self.act_quit = QAction("彻底退出程序", menu)

        self.act_open.triggered.connect(self.open_requested.emit)
        self.act_toggle.triggered.connect(self.toggle_monitoring_requested.emit)
        self.act_test_mail.triggered.connect(self.test_email_requested.emit)
        self.act_quit.triggered.connect(self.quit_requested.emit)

        menu.addAction(self.act_open)
        menu.addAction(self.act_toggle)
        menu.addSeparator()
        menu.addAction(self.act_test_mail)
        menu.addSeparator()
        menu.addAction(self.act_quit)
        self.setContextMenu(menu)

        self.activated.connect(self._on_activated)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_requested.emit()

    def set_state(self, state: str, tooltip: str, monitoring_enabled: bool) -> None:
        self.setIcon(self._icons.get(state, self._icons["active"]))
        self.setToolTip(tooltip)
        self.act_toggle.setText("暂停后台守护" if monitoring_enabled else "开启后台守护")

    def notify(self, title: str, message: str, level: str = "info") -> None:
        icon_map = {
            "info": QSystemTrayIcon.MessageIcon.Information,
            "warn": QSystemTrayIcon.MessageIcon.Warning,
            "alert": QSystemTrayIcon.MessageIcon.Critical,
        }
        self.showMessage(title, message, icon_map.get(level, QSystemTrayIcon.MessageIcon.Information), 7000)
