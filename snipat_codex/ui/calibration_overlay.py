"""3 秒倒计时 / F8 快捷键拾取 Codex Goal Start 按钮相对坐标的小白向导。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from snipat_codex.platform_adapters.base import PlatformAdapter


class ButtonCalibrationDialog(QDialog):
    """置顶小浮窗：引导用户将鼠标放在 Codex 按钮上，自动记录相对窗口比例坐标。"""

    calibrated = Signal(float, float)  # rel_x, rel_y

    def __init__(
        self,
        adapter: PlatformAdapter,
        codex_exe: str,
        desktop_app_exe: str,
        desktop_app_aumid: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._adapter = adapter
        self._codex_exe = codex_exe
        self._desktop_app_exe = desktop_app_exe
        self._desktop_app_aumid = desktop_app_aumid
        self._seconds_left = 4

        self.setWindowTitle("拾取 Start / 恢复目标 按钮位置")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setFixedWidth(440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("🎯 3 秒拾取 Start / 恢复按钮位置（保底校准）")
        title.setStyleSheet("font-size: 15px; font-weight: 700; color: #111827;")
        layout.addWidget(title)

        desc = QLabel(
            "1. 点击下方「开始倒计时」，程序会自动把 Codex 桌面窗口提到最前。\n"
            "2. 请把鼠标指针静静停在 Goal 的「恢复目标 / Start」按钮上。\n"
            "3. 倒计时结束（或按 F8）即自动记住该按钮在窗口里的相对比例位置。"
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #4b5563; line-height: 1.5;")
        layout.addWidget(desc)

        self.status_lbl = QLabel("准备就绪：请先在 Codex 桌面端打开任意含 Goal 的对话。")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet(
            "background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; "
            "padding: 10px; color: #1d4ed8; font-weight: 600;"
        )
        layout.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        self.start_btn = QPushButton("▶ 开始 4 秒倒计时")
        self.start_btn.setObjectName("PrimaryBtn")
        self.start_btn.clicked.connect(self._begin_countdown)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)

        btn_row.addWidget(self.start_btn)
        btn_row.addWidget(self.cancel_btn)
        layout.addLayout(btn_row)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._on_tick)

        shortcut = QShortcut(QKeySequence("F8"), self)
        shortcut.activated.connect(self._capture_now)

    def _begin_countdown(self) -> None:
        self.start_btn.setEnabled(False)
        self._seconds_left = 4
        woke, msg = self._adapter.wake_codex_window(
            self._codex_exe,
            self._desktop_app_exe,
            self._desktop_app_aumid,
        )
        if not woke:
            self.status_lbl.setText(f"⚠️ {msg}，请手动点开 Codex 窗口后再试。")
            self.start_btn.setEnabled(True)
            return
        self.status_lbl.setText(f"⏳ 请把鼠标停在 Codex 的 Start / 恢复按钮上……（剩余 {self._seconds_left} 秒，或按 F8）")
        self._timer.start()

    def _on_tick(self) -> None:
        self._seconds_left -= 1
        if self._seconds_left <= 0:
            self._timer.stop()
            self._capture_now()
        else:
            self.status_lbl.setText(f"⏳ 请把鼠标停在 Codex 的 Start / 恢复按钮上……（剩余 {self._seconds_left} 秒，或按 F8）")

    def _capture_now(self) -> None:
        self._timer.stop()
        rect: Optional[tuple[int, int, int, int]] = self._adapter.get_codex_window_rect()
        if rect is None:
            self.status_lbl.setText("❌ 未检测到可见的 Codex 桌面窗口，请先打开 Codex 客户端再试。")
            self.start_btn.setEnabled(True)
            return

        left, top, right, bottom = rect
        width = right - left
        height = bottom - top
        pos = QCursor.pos()
        px, py = pos.x(), pos.y()

        if width <= 50 or height <= 50 or not (left <= px <= right and top <= py <= bottom):
            self.status_lbl.setText(
                f"❌ 当前鼠标 ({px}, {py}) 不在 Codex 窗口范围内，请将鼠标停在 Codex 窗口内的按钮上重试。"
            )
            self.start_btn.setEnabled(True)
            return

        rel_x = round((px - left) / width, 4)
        rel_y = round((py - top) / height, 4)
        self.calibrated.emit(rel_x, rel_y)
        self.accept()
