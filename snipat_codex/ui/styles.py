"""现代化轻奢浅色光影 QSS 主题样式（类似 Linear / macOS Sonoma / Fluent 2 质感）。"""

APP_STYLESHEET = """
QMainWindow {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:1,
        stop:0 #eef2ff,
        stop:0.45 #f5f7fc,
        stop:1 #eef4f8
    );
    color: #0f172a;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #0f172a;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QWidget#PageRoot {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:1,
        stop:0 #eef2ff,
        stop:0.45 #f5f7fc,
        stop:1 #eef4f8
    );
}

QWidget#ScrollContent {
    background: transparent;
}

QLabel, QCheckBox {
    background-color: transparent;
}

/* 顶部光影英雄横幅 */
QFrame#BannerCard {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:0,
        stop:0 #ffffff,
        stop:0.7 #ffffff,
        stop:1 #f8faff
    );
    border: 1px solid rgba(255, 255, 255, 0.95);
    border-radius: 16px;
}

/* 标准白色立体卡片 */
QFrame#Card {
    background-color: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 14px;
}

/* 已加入守护的高亮卡片 */
QFrame#WatchedCard {
    background: qlineargradient(
        x1:0, y1:0, x2:0, y2:1,
        stop:0 #ffffff,
        stop:1 #f8fbff
    );
    border: 1.5px solid #60a5fa;
    border-radius: 14px;
}

/* 未勾选的历史/忽略卡片 */
QFrame#IgnoredCard {
    background-color: rgba(255, 255, 255, 0.78);
    border: 1px solid #e2e8f0;
    border-radius: 14px;
}

QFrame#AlertBox {
    background-color: #fef2f2;
    border: 1px solid #fecaca;
    border-left: 4px solid #ef4444;
    border-radius: 10px;
}

QFrame#QuotaBox {
    background-color: #fffbeb;
    border: 1px solid #fde68a;
    border-left: 4px solid #f59e0b;
    border-radius: 10px;
}

QFrame#InfoBox {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:0,
        stop:0 #eff6ff,
        stop:1 #f5f3ff
    );
    border: 1px solid #dbeafe;
    border-radius: 12px;
}

QFrame#ActionFooter {
    background-color: rgba(255, 255, 255, 0.95);
    border: 1px solid #e2e8f0;
    border-radius: 13px;
}

/* 现代分段胶囊导航栏（替代传统老式 Tab） */
QFrame#NavBar {
    background-color: rgba(226, 232, 240, 0.72);
    border: 1px solid rgba(203, 213, 225, 0.7);
    border-radius: 12px;
}

QPushButton#NavTabBtn {
    background: transparent;
    border: none;
    border-radius: 9px;
    padding: 8px 16px;
    color: #475569;
    font-size: 13.5px;
    font-weight: 600;
}

QPushButton#NavTabBtn:hover {
    color: #0f172a;
    background-color: rgba(255, 255, 255, 0.45);
}

QPushButton#NavTabBtn:checked {
    background-color: #ffffff;
    color: #2563eb;
    font-weight: 700;
}

/* 按钮体系 */
QPushButton {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 9px;
    padding: 7px 14px;
    font-weight: 600;
    color: #334155;
}

QPushButton:hover {
    background-color: #f8fafc;
    border-color: #94a3b8;
    color: #0f172a;
}

QPushButton:pressed {
    background-color: #f1f5f9;
}

QPushButton:disabled {
    background-color: #f1f5f9;
    color: #94a3b8;
    border-color: #e2e8f0;
}

QPushButton#GhostBtn {
    background-color: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 5px 12px;
    color: #475569;
    font-size: 12.5px;
}

QPushButton#GhostBtn:hover {
    background-color: #eef2ff;
    border-color: #bfdbfe;
    color: #1d4ed8;
}

QPushButton#PrimaryBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563eb, stop:1 #4f46e5);
    border: none;
    color: #ffffff;
    padding: 8px 18px;
}

QPushButton#PrimaryBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1d4ed8, stop:1 #4338ca);
}

QPushButton#SuccessBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10b981, stop:1 #059669);
    border: none;
    color: #ffffff;
    padding: 8px 18px;
}

QPushButton#SuccessBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #059669, stop:1 #047857);
}

QPushButton#WarningBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #f59e0b, stop:1 #ea580c);
    border: none;
    color: #ffffff;
    padding: 8px 16px;
}

QPushButton#WarningBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #d97706, stop:1 #c2410c);
}

QPushButton#LinkBtn {
    background: transparent;
    border: none;
    color: #2563eb;
    padding: 2px 6px;
    font-weight: 600;
}

QPushButton#LinkBtn:hover {
    color: #1d4ed8;
    text-decoration: underline;
    background: transparent;
}

/* 输入框与下拉框 */
QLineEdit, QComboBox, QSpinBox {
    background-color: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 9px;
    padding: 8px 12px;
    min-height: 20px;
    color: #0f172a;
}

QLineEdit:hover, QComboBox:hover, QSpinBox:hover {
    border-color: #94a3b8;
    background-color: #ffffff;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    background-color: #ffffff;
    border: 1.5px solid #3b82f6;
}

QComboBox::drop-down {
    border: none;
    width: 26px;
}

/* 深色终端日志面板 */
QFrame#ConsoleCard {
    background-color: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 14px;
}

QPlainTextEdit#LogViewer {
    background-color: transparent;
    color: #e2e8f0;
    border: none;
    padding: 6px 10px 10px 10px;
    font-family: "Cascadia Code", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: 12px;
    selection-background-color: #3b82f6;
}

/* 优雅极简滚动条 */
QScrollArea {
    border: none;
    background: transparent;
}

QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 4px 1px 4px 1px;
}

QScrollBar::handle:vertical {
    background: rgba(148, 163, 184, 0.55);
    border-radius: 3.5px;
    min-height: 36px;
}

QScrollBar::handle:vertical:hover {
    background: rgba(100, 116, 139, 0.85);
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QLabel#SectionTitle {
    font-size: 15px;
    font-weight: 700;
    color: #0f172a;
}

QLabel#SubtleText {
    color: #64748b;
    font-size: 12px;
}
"""
