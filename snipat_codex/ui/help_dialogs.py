"""小白邮箱授权码 3 步获取指引弹窗。"""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

from snipat_codex.core.email_notifier import EMAIL_PROVIDER_PRESETS


class EmailAuthGuideDialog(QDialog):
    """根据当前选中的邮箱品牌展示清晰 3 步授权码获取指南。"""

    def __init__(self, provider_key: str, parent=None) -> None:
        super().__init__(parent)
        preset = EMAIL_PROVIDER_PRESETS.get(provider_key) or EMAIL_PROVIDER_PRESETS["qq"]
        self.setWindowTitle(preset.guide_title)
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(22, 20, 22, 20)

        header = QLabel(preset.guide_title)
        header.setStyleSheet("font-size: 16px; font-weight: 700; color: #111827;")
        layout.addWidget(header)

        for step in preset.guide_steps:
            lbl = QLabel(step)
            lbl.setWordWrap(True)
            lbl.setStyleSheet(
                "background: #f9fafb; border: 1px solid #e5e7eb; border-radius: 8px; "
                "padding: 10px 12px; line-height: 1.5; color: #374151;"
            )
            layout.addWidget(lbl)

        tip = QLabel("安全说明：你的授权码仅使用 Windows 系统原生 DPAPI 加密保存在本机，不会上传到任何第三方服务器。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #2563eb; font-size: 12px;")
        layout.addWidget(tip)

        ok_btn = QPushButton("我明白了")
        ok_btn.setObjectName("PrimaryBtn")
        ok_btn.clicked.connect(self.accept)
        layout.addWidget(ok_btn)
