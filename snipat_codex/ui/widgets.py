"""现代化自绘 UI 控件：阴影工具、iOS 风格滑动开关、带矢量勾选钩的复选框、发光状态灯、渐变额度进度条。"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)


def apply_card_shadow(
    widget: QWidget,
    *,
    blur: float = 22.0,
    y_offset: float = 5.0,
    alpha: int = 18,
    color_rgb: tuple[int, int, int] = (15, 23, 42),
) -> None:
    """为卡片或容器添加柔和自然的现代环境光投影。"""
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(blur)
    shadow.setOffset(0.0, y_offset)
    shadow.setColor(QColor(color_rgb[0], color_rgb[1], color_rgb[2], alpha))
    widget.setGraphicsEffect(shadow)


class GlowingStatusDot(QWidget):
    """带柔和外圈光晕的现代状态指示灯。"""

    def __init__(self, color_hex: str = "#10b981", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(color_hex)
        self.setFixedSize(26, 26)

    def set_color(self, color_hex: str) -> None:
        self._color = QColor(color_hex)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx = self.width() / 2.0
        cy = self.height() / 2.0

        # 外圈柔和光晕
        halo = QColor(self._color)
        halo.setAlpha(48)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(cx, cy), 11.5, 11.5)

        # 中圈高亮过渡
        mid = QColor(self._color)
        mid.setAlpha(95)
        painter.setBrush(mid)
        painter.drawEllipse(QPointF(cx, cy), 8.0, 8.0)

        # 核心实心圆点
        painter.setBrush(self._color)
        painter.drawEllipse(QPointF(cx, cy), 5.2, 5.2)
        painter.end()


class ToggleSwitch(QCheckBox):
    """现代胶囊式滑动开关（带文字标签与立体圆球）。"""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._track_w = 40
        self._track_h = 22
        self._gap = 10

    def sizeHint(self) -> QSize:  # noqa: N802
        base = super().sizeHint()
        text_w = self.fontMetrics().horizontalAdvance(self.text()) if self.text() else 0
        w = self._track_w + (self._gap + text_w + 6 if text_w else 2)
        h = max(base.height(), self._track_h + 6)
        return QSize(w, h)

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        y_off = (self.height() - self._track_h) / 2.0
        track_rect = QRectF(1.0, y_off, self._track_w, self._track_h)
        radius = self._track_h / 2.0

        # 轨道底色
        if not self.isEnabled():
            track_brush = QColor("#e2e8f0")
        elif self.isChecked():
            grad = QLinearGradient(track_rect.topLeft(), track_rect.topRight())
            grad.setColorAt(0.0, QColor("#2563eb"))
            grad.setColorAt(1.0, QColor("#4f46e5"))
            track_brush = grad
        else:
            track_brush = QColor("#cbd5e1")

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_brush)
        painter.drawRoundedRect(track_rect, radius, radius)

        # 滑块圆球 + 微投影
        knob_d = self._track_h - 4.0
        knob_x = track_rect.right() - knob_d - 2.0 if self.isChecked() else track_rect.left() + 2.0
        knob_y = track_rect.top() + 2.0

        painter.setBrush(QColor(15, 23, 42, 30))
        painter.drawEllipse(QRectF(knob_x, knob_y + 1.0, knob_d, knob_d))

        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(knob_x, knob_y, knob_d, knob_d))

        # 右侧标签文字
        if self.text():
            text_rect = QRectF(
                self._track_w + self._gap,
                0.0,
                self.width() - self._track_w - self._gap,
                self.height(),
            )
            painter.setPen(QColor("#94a3b8") if not self.isEnabled() else self.palette().text().color())
            painter.setFont(self.font())
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())

        painter.end()


class ModernCheckBox(QCheckBox):
    """带清晰矢量白色勾选钩（✓）的现代圆角复选框。"""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._box_size = 18
        self._gap = 9

    def sizeHint(self) -> QSize:  # noqa: N802
        base = super().sizeHint()
        text_w = self.fontMetrics().horizontalAdvance(self.text()) if self.text() else 0
        w = self._box_size + (self._gap + text_w + 8 if text_w else 4)
        h = max(base.height(), self._box_size + 6)
        return QSize(w, h)

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        y_off = (self.height() - self._box_size) / 2.0
        box = QRectF(1.0, y_off, self._box_size, self._box_size)

        if self.isChecked():
            grad = QLinearGradient(box.topLeft(), box.bottomRight())
            grad.setColorAt(0.0, QColor("#2563eb"))
            grad.setColorAt(1.0, QColor("#4f46e5"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(grad if self.isEnabled() else QColor("#94a3b8"))
            painter.drawRoundedRect(box, 5.0, 5.0)

            # 绘制清晰白色矢量勾选钩
            pen = QPen(QColor("#ffffff"), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            path = QPainterPath()
            path.moveTo(box.left() + 4.3, box.top() + 9.2)
            path.lineTo(box.left() + 7.6, box.top() + 12.6)
            path.lineTo(box.left() + 13.8, box.top() + 5.6)
            painter.drawPath(path)
        else:
            border_c = QColor("#3b82f6") if self.underMouse() else QColor("#cbd5e1")
            painter.setPen(QPen(border_c, 1.5))
            painter.setBrush(QColor("#ffffff"))
            painter.drawRoundedRect(box, 5.0, 5.0)

        if self.text():
            text_rect = QRectF(
                self._box_size + self._gap,
                0.0,
                self.width() - self._box_size - self._gap,
                self.height(),
            )
            painter.setPen(QColor("#94a3b8") if not self.isEnabled() else self.palette().text().color())
            painter.setFont(self.font())
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())

        painter.end()


def make_meta_chip(text: str, parent: QWidget | None = None) -> QLabel:
    """创建精致圆角信息胶囊标签。"""
    lbl = QLabel(text, parent)
    lbl.setStyleSheet(
        "background-color: #f1f5f9; color: #475569; border: 1px solid #e2e8f0; "
        "border-radius: 7px; padding: 3px 9px; font-size: 11.5px; font-weight: 500;"
    )
    return lbl


class QuotaMeterWidget(QFrame):
    """可视化额度仪表卡片：双窗口进度条 + 精准重置倒计时 + 刷新按钮。"""

    def __init__(self, on_refresh, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        apply_card_shadow(self, blur=20, y_offset=4, alpha=14)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 13, 16, 13)
        root.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.headline_lbl = QLabel("⏳ 正在读取 Codex 账号额度状态…")
        self.headline_lbl.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #0f172a;")
        top.addWidget(self.headline_lbl, 1)

        from PySide6.QtWidgets import QPushButton

        self.refresh_btn = QPushButton("🔄 刷新状态")
        self.refresh_btn.setObjectName("GhostBtn")
        self.refresh_btn.clicked.connect(on_refresh)
        top.addWidget(self.refresh_btn)
        root.addLayout(top)

        bars_row = QHBoxLayout()
        bars_row.setSpacing(16)

        self._p_lbl, self._p_bar = self._make_bar_col("5 小时窗口")
        self._s_lbl, self._s_bar = self._make_bar_col("周窗口")
        bars_row.addLayout(self._p_lbl, 1)
        bars_row.addLayout(self._s_lbl, 1)
        root.addLayout(bars_row)

    def _make_bar_col(self, title: str) -> tuple[QVBoxLayout, QProgressBar]:
        col = QVBoxLayout()
        col.setSpacing(4)
        row = QHBoxLayout()
        name = QLabel(title)
        name.setStyleSheet("color: #64748b; font-size: 11.5px; font-weight: 600;")
        pct = QLabel("--%")
        pct.setObjectName("PctLabel")
        pct.setStyleSheet("color: #334155; font-size: 11.5px; font-weight: 700;")
        row.addWidget(name)
        row.addStretch(1)
        row.addWidget(pct)
        col.addLayout(row)

        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(0)
        bar.setTextVisible(False)
        bar.setFixedHeight(7)
        bar.setProperty("pct_label", pct)
        self._style_bar(bar, 0.0)
        col.addWidget(bar)
        return col, bar

    def _style_bar(self, bar: QProgressBar, percent: float) -> None:
        if percent >= 95.0:
            chunk = "qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #f97316, stop:1 #ef4444)"
        elif percent >= 75.0:
            chunk = "qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #f59e0b, stop:1 #f97316)"
        else:
            chunk = "qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #10b981, stop:1 #3b82f6)"
        bar.setStyleSheet(
            f"""
            QProgressBar {{
                background-color: #e2e8f0;
                border: none;
                border-radius: 3.5px;
            }}
            QProgressBar::chunk {{
                background: {chunk};
                border-radius: 3.5px;
            }}
            """
        )

    def update_quota(self, headline: str, primary_pct: float | None, secondary_pct: float | None) -> None:
        self.headline_lbl.setText(headline)
        for bar, val in ((self._p_bar, primary_pct), (self._s_bar, secondary_pct)):
            pct_lbl: QLabel = bar.property("pct_label")
            if val is None:
                bar.setValue(0)
                pct_lbl.setText("--")
                self._style_bar(bar, 0.0)
            else:
                clamped = max(0.0, min(100.0, float(val)))
                bar.setValue(int(round(clamped)))
                pct_lbl.setText(f"已用 {clamped:.0f}%")
                self._style_bar(bar, clamped)
