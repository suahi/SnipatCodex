"""现代化浅色圆角卡片 QSS 主题样式（小白友好、清晰高对比）。"""

APP_STYLESHEET = """
QMainWindow {
    background-color: #f4f6fa;
    color: #1f2937;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #1f2937;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QWidget#PageRoot, QWidget#ScrollContent {
    background-color: #f4f6fa;
}

QLabel, QCheckBox {
    background-color: transparent;
}

QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border-radius: 4px;
    border: 1.5px solid #9ca3af;
    background-color: #ffffff;
}

QCheckBox::indicator:hover {
    border-color: #2563eb;
}

QCheckBox::indicator:checked {
    background-color: #2563eb;
    border: 1.5px solid #2563eb;
}

QFrame#BannerCard {
    background-color: #ffffff;
    border: 1px solid #e5e7eb;
    border-radius: 14px;
}

QFrame#Card {
    background-color: #ffffff;
    border: 1px solid #e5e7eb;
    border-radius: 12px;
}

QFrame#AlertBox {
    background-color: #fef2f2;
    border: 1px solid #fecaca;
    border-radius: 8px;
}

QFrame#QuotaBox {
    background-color: #fffbeb;
    border: 1px solid #fde68a;
    border-radius: 8px;
}

QFrame#InfoBox {
    background-color: #eff6ff;
    border: 1px solid #bfdbfe;
    border-radius: 8px;
}

QTabWidget::pane {
    border: none;
    background: transparent;
}

QTabBar::tab {
    background: transparent;
    color: #6b7280;
    padding: 9px 18px;
    margin-right: 4px;
    border-bottom: 2px solid transparent;
    font-size: 14px;
    font-weight: 600;
}

QTabBar::tab:selected {
    color: #2563eb;
    border-bottom: 2px solid #2563eb;
}

QTabBar::tab:hover:!selected {
    color: #111827;
}

QPushButton {
    background-color: #ffffff;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 600;
    color: #374151;
}

QPushButton:hover {
    background-color: #f9fafb;
    border-color: #9ca3af;
}

QPushButton:pressed {
    background-color: #f3f4f6;
}

QPushButton:disabled {
    background-color: #f3f4f6;
    color: #9ca3af;
    border-color: #e5e7eb;
}

QPushButton#PrimaryBtn {
    background-color: #2563eb;
    border: 1px solid #2563eb;
    color: #ffffff;
}

QPushButton#PrimaryBtn:hover {
    background-color: #1d4ed8;
    border-color: #1d4ed8;
}

QPushButton#SuccessBtn {
    background-color: #16a34a;
    border: 1px solid #16a34a;
    color: #ffffff;
}

QPushButton#SuccessBtn:hover {
    background-color: #15803d;
}

QPushButton#WarningBtn {
    background-color: #d97706;
    border: 1px solid #d97706;
    color: #ffffff;
}

QPushButton#WarningBtn:hover {
    background-color: #b45309;
}

QPushButton#LinkBtn {
    background: transparent;
    border: none;
    color: #2563eb;
    padding: 2px 4px;
    text-align: left;
}

QPushButton#LinkBtn:hover {
    text-decoration: underline;
    background: transparent;
}

QLineEdit, QComboBox, QSpinBox {
    background-color: #ffffff;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    padding: 7px 10px;
    min-height: 20px;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1.5px solid #2563eb;
}

QPlainTextEdit#LogViewer {
    background-color: #111827;
    color: #e5e7eb;
    border-radius: 10px;
    padding: 10px;
    font-family: "Consolas", "Microsoft YaHei UI", monospace;
    font-size: 12px;
}

QCheckBox {
    spacing: 8px;
    font-size: 13px;
}

QScrollArea {
    border: none;
    background: transparent;
}

QLabel#SectionTitle {
    font-size: 15px;
    font-weight: 700;
    color: #111827;
}

QLabel#SubtleText {
    color: #6b7280;
    font-size: 12px;
}
"""
