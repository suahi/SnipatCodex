"""SnipatCodex 主窗口：现代光影卡片 + 胶囊分段导航 + iOS 滑动开关的小白友好界面。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from snipat_codex import APP_DISPLAY_NAME, __version__
from snipat_codex.config_manager import (
    ConfigManager,
    decrypt_secret,
    discover_environment,
    encrypt_secret,
    get_config_dir,
)
from snipat_codex.core.email_notifier import EMAIL_PROVIDER_PRESETS, EmailNotifier
from snipat_codex.core.guardian_service import GuardianService, filter_watched_goals
from snipat_codex.models import AppConfig, CodexEnvironment, EmailConfig, GoalSnapshot, GoalStatus, QuotaSnapshot
from snipat_codex.ui.calibration_overlay import ButtonCalibrationDialog
from snipat_codex.ui.help_dialogs import EmailAuthGuideDialog
from snipat_codex.ui.styles import APP_STYLESHEET
from snipat_codex.ui.tray_icon import AppTrayIcon, make_status_icon
from snipat_codex.ui.widgets import (
    GlowingStatusDot,
    ModernCheckBox,
    QuotaMeterWidget,
    ToggleSwitch,
    apply_card_shadow,
    make_meta_chip,
)


def _format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h} 小时 {m} 分"
    if m > 0:
        return f"{m} 分 {s} 秒"
    return f"{s} 秒"


def _format_countdown(target_unix: int) -> str:
    diff = int(target_unix - time.time())
    dt_str = datetime.fromtimestamp(target_unix).strftime("%H:%M:%S")
    if diff <= 0:
        return f"{dt_str}（已到重置时间，正在核验并准备自动续跑…）"
    return f"预计 {dt_str} 恢复（剩余 {_format_duration(diff)}）"


class _TestEmailWorker(QThread):
    finished_result = Signal(bool, str)

    def __init__(self, email_cfg: EmailConfig, raw_password: str) -> None:
        super().__init__()
        self._cfg = email_cfg
        self._pwd = raw_password

    def run(self) -> None:
        notifier = EmailNotifier()
        ok, msg = notifier.send_test_email(self._cfg, plaintext_password_override=self._pwd)
        self.finished_result.emit(ok, msg)


class MainWindow(QMainWindow):
    """SnipatCodex 现代化主交互窗口。"""

    def __init__(self, start_minimized: bool = False) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_DISPLAY_NAME} v{__version__}")
        self.setWindowIcon(make_status_icon("#2563eb", "S"))
        self.resize(900, 740)
        self.setMinimumSize(780, 630)
        self.setStyleSheet(APP_STYLESHEET)

        self._config_mgr = ConfigManager()
        self._config: AppConfig = self._config_mgr.load()
        self._goals: list[GoalSnapshot] = []
        self._quota: Optional[QuotaSnapshot] = None
        self._force_quit = False
        self._test_worker: Optional[_TestEmailWorker] = None

        self._service = GuardianService(self._config)
        self._tray = AppTrayIcon(self)

        self._build_ui()
        self._populate_forms_from_config()
        self._connect_signals()

        self._ui_clock = QTimer(self)
        self._ui_clock.setInterval(1000)
        self._ui_clock.timeout.connect(self._refresh_countdown_view)
        self._ui_clock.start()

        self._tray.show()
        self._service.start()

        if start_minimized:
            self.hide()
            self._tray.notify(APP_DISPLAY_NAME, "已在右下角系统托盘后台静默守护 Codex Goal。", "info")
        else:
            self.show()

    def set_current_page(self, index: int) -> None:
        """切换主界面页签（兼容脚本测试与用户点击）。"""
        self.pages.setCurrentIndex(index)
        btn = self._nav_group.button(index)
        if btn is not None:
            btn.setChecked(True)

    # ------------------------------------------------------------------
    # UI 搭建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("PageRoot")
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(22, 18, 22, 18)
        main_layout.setSpacing(14)

        # 1. 顶部光影状态横幅卡片
        banner = QFrame()
        banner.setObjectName("BannerCard")
        apply_card_shadow(banner, blur=28, y_offset=6, alpha=20)
        b_layout = QHBoxLayout(banner)
        b_layout.setContentsMargins(20, 15, 20, 15)
        b_layout.setSpacing(14)

        self.status_dot = GlowingStatusDot("#10b981")
        b_layout.addWidget(self.status_dot)

        text_col = QVBoxLayout()
        text_col.setSpacing(3)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.status_title_lbl = QLabel("正在后台守护 Codex Goal")
        self.status_title_lbl.setStyleSheet("font-size: 16.5px; font-weight: 700; color: #0f172a;")
        ver_pill = QLabel(f"v{__version__}")
        ver_pill.setStyleSheet(
            "background: #eef2ff; color: #4338ca; padding: 2px 8px; "
            "border-radius: 8px; font-size: 11px; font-weight: 700;"
        )
        title_row.addWidget(self.status_title_lbl)
        title_row.addWidget(ver_pill)
        title_row.addStretch(1)

        self.status_sub_lbl = QLabel("正在连接本机 Codex 状态库并读取账号额度…")
        self.status_sub_lbl.setObjectName("SubtleText")
        text_col.addLayout(title_row)
        text_col.addWidget(self.status_sub_lbl)
        b_layout.addLayout(text_col, 1)

        self.toggle_btn = QPushButton("⏸ 暂停守护")
        self.toggle_btn.setMinimumWidth(122)
        self.toggle_btn.clicked.connect(self._on_toggle_monitoring)
        b_layout.addWidget(self.toggle_btn)

        main_layout.addWidget(banner)

        # 2. 现代胶囊分段导航栏
        nav_wrap = QHBoxLayout()
        nav_bar = QFrame()
        nav_bar.setObjectName("NavBar")
        nav_layout = QHBoxLayout(nav_bar)
        nav_layout.setContentsMargins(4, 4, 4, 4)
        nav_layout.setSpacing(4)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        nav_items = [
            (0, "📋  任务监控"),
            (1, "📧  邮箱提醒"),
            (2, "⚙️  自动续跑与设置"),
            (3, "📝  守护日志"),
        ]
        for idx, text in nav_items:
            btn = QPushButton(text)
            btn.setObjectName("NavTabBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if idx == 0:
                btn.setChecked(True)
            self._nav_group.addButton(btn, idx)
            nav_layout.addWidget(btn)

        nav_wrap.addWidget(nav_bar)
        nav_wrap.addStretch(1)
        main_layout.addLayout(nav_wrap)

        # 3. 堆叠页面区
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_dashboard_tab())
        self.pages.addWidget(self._build_email_tab())
        self.pages.addWidget(self._build_settings_tab())
        self.pages.addWidget(self._build_logs_tab())
        self._nav_group.idClicked.connect(self.pages.setCurrentIndex)
        main_layout.addWidget(self.pages, 1)

    def _build_dashboard_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(12)

        # 额度可视化仪表卡片
        self.quota_meter = QuotaMeterWidget(on_refresh=self._service.request_immediate_refresh)
        layout.addWidget(self.quota_meter)

        # 安全守护控制条
        filter_bar = QFrame()
        filter_bar.setObjectName("InfoBox")
        fb_layout = QHBoxLayout(filter_bar)
        fb_layout.setContentsMargins(14, 10, 14, 10)
        fb_layout.setSpacing(12)

        self.watch_scope_lbl = QLabel("🛡️ 安全模式：仅守护下方你主动勾选的会话（未勾选及手动暂停会话绝不会自动启动）")
        self.watch_scope_lbl.setWordWrap(True)
        self.watch_scope_lbl.setStyleSheet("color: #1e40af; font-size: 12.5px; font-weight: 600;")
        fb_layout.addWidget(self.watch_scope_lbl, 1)

        self.hide_inactive_chk = ToggleSwitch("隐藏已暂停/已完成")
        self.hide_inactive_chk.toggled.connect(self._on_hide_inactive_toggled)
        fb_layout.addWidget(self.hide_inactive_chk)

        select_active_btn = QPushButton("勾选活跃任务")
        select_active_btn.setObjectName("GhostBtn")
        select_active_btn.clicked.connect(self._on_select_active_goals)
        fb_layout.addWidget(select_active_btn)

        clear_watch_btn = QPushButton("全部取消")
        clear_watch_btn.setObjectName("GhostBtn")
        clear_watch_btn.clicked.connect(self._on_clear_watched_goals)
        fb_layout.addWidget(clear_watch_btn)
        layout.addWidget(filter_bar)

        # Goal 卡片滚动区
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.goals_container = QWidget()
        self.goals_container.setObjectName("ScrollContent")
        self.goals_layout = QVBoxLayout(self.goals_container)
        self.goals_layout.setContentsMargins(2, 2, 8, 8)
        self.goals_layout.setSpacing(12)
        self.goals_layout.addStretch(1)
        scroll.setWidget(self.goals_container)
        layout.addWidget(scroll, 1)
        return page

    def _build_email_tab(self) -> QWidget:
        wrapper = QWidget()
        wrapper_layout = QVBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(0, 2, 0, 0)
        wrapper_layout.setSpacing(12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("ScrollContent")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 2, 8, 8)
        layout.setSpacing(14)

        # 卡片 1：邮箱账号配置
        card1 = QFrame()
        card1.setObjectName("Card")
        apply_card_shadow(card1, blur=22, y_offset=4, alpha=14)
        c1_layout = QVBoxLayout(card1)
        c1_layout.setContentsMargins(20, 18, 20, 18)
        c1_layout.setSpacing(13)

        header1 = QHBoxLayout()
        t1 = QLabel("第一步 · 填写发件与接收邮箱（30 秒搞定）")
        t1.setObjectName("SectionTitle")
        header1.addWidget(t1)
        header1.addStretch(1)
        self.email_enabled_chk = ToggleSwitch("开启邮件提醒")
        self.email_enabled_chk.setStyleSheet("font-weight: 700; color: #0f172a;")
        header1.addWidget(self.email_enabled_chk)
        c1_layout.addLayout(header1)

        form = QFormLayout()
        form.setSpacing(11)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.provider_combo = QComboBox()
        for key, preset in EMAIL_PROVIDER_PRESETS.items():
            self.provider_combo.addItem(preset.display_name, key)
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        form.addRow("邮箱类型：", self.provider_combo)

        self.sender_edit = QLineEdit()
        self.sender_edit.setPlaceholderText("例如：12345678@qq.com")
        form.addRow("发件邮箱：", self.sender_edit)

        pwd_row = QHBoxLayout()
        pwd_row.setSpacing(8)
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("填入 16 位邮箱授权码（注意：不是邮箱登录密码）")
        pwd_row.addWidget(self.password_edit, 1)

        self.show_pwd_btn = QPushButton("显示")
        self.show_pwd_btn.setObjectName("GhostBtn")
        self.show_pwd_btn.setCheckable(True)
        self.show_pwd_btn.setFixedWidth(60)
        self.show_pwd_btn.toggled.connect(
            lambda checked: self.password_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        pwd_row.addWidget(self.show_pwd_btn)

        guide_btn = QPushButton("❓ 怎么拿授权码？")
        guide_btn.setObjectName("LinkBtn")
        guide_btn.clicked.connect(self._open_auth_guide)
        pwd_row.addWidget(guide_btn)
        form.addRow("邮箱授权码：", pwd_row)

        self.recipient_edit = QLineEdit()
        self.recipient_edit.setPlaceholderText("留空则默认发到上面的发件邮箱自己")
        form.addRow("接收提醒邮箱：", self.recipient_edit)

        self.advanced_smtp_box = QWidget()
        adv_layout = QFormLayout(self.advanced_smtp_box)
        adv_layout.setContentsMargins(0, 6, 0, 0)
        adv_layout.setSpacing(8)
        self.smtp_host_edit = QLineEdit()
        self.smtp_port_spin = QSpinBox()
        self.smtp_port_spin.setRange(1, 65535)
        self.smtp_port_spin.setValue(465)
        self.smtp_ssl_chk = ModernCheckBox("使用 SSL 加密（端口 465）")
        self.smtp_tls_chk = ModernCheckBox("使用 STARTTLS 加密（端口 587）")
        adv_layout.addRow("SMTP 服务器：", self.smtp_host_edit)
        adv_layout.addRow("SMTP 端口：", self.smtp_port_spin)
        adv_layout.addRow("", self.smtp_ssl_chk)
        adv_layout.addRow("", self.smtp_tls_chk)
        form.addRow("", self.advanced_smtp_box)

        c1_layout.addLayout(form)
        layout.addWidget(card1)

        # 卡片 2：提醒规则
        card2 = QFrame()
        card2.setObjectName("Card")
        apply_card_shadow(card2, blur=22, y_offset=4, alpha=14)
        c2_layout = QVBoxLayout(card2)
        c2_layout.setContentsMargins(20, 18, 20, 18)
        c2_layout.setSpacing(11)

        t2 = QLabel("第二步 · 选择提醒触发时机")
        t2.setObjectName("SectionTitle")
        c2_layout.addWidget(t2)

        self.chk_notify_human = ModernCheckBox("需要人工介入时发邮件提醒（等待权限审批、Codex 提问、状态变为 blocked）")
        self.chk_notify_quota = ModernCheckBox("遇到额度不足暂停 / 额度恢复并自动续跑成功时也发邮件告知（可选）")
        self.chk_notify_complete = ModernCheckBox("Goal 任务顺利完成时发邮件报喜（可选）")
        c2_layout.addWidget(self.chk_notify_human)
        c2_layout.addWidget(self.chk_notify_quota)
        c2_layout.addWidget(self.chk_notify_complete)

        repeat_row = QHBoxLayout()
        repeat_row.addWidget(QLabel("未处理重复提醒频率："))
        self.repeat_combo = QComboBox()
        self.repeat_combo.addItem("同一卡点只提醒一次（推荐，不打扰）", 0)
        self.repeat_combo.addItem("若一直未处理，每 15 分钟再提醒一次", 15)
        self.repeat_combo.addItem("若一直未处理，每 30 分钟再提醒一次", 30)
        self.repeat_combo.addItem("若一直未处理，每 60 分钟再提醒一次", 60)
        repeat_row.addWidget(self.repeat_combo)
        repeat_row.addStretch(1)
        c2_layout.addLayout(repeat_row)
        layout.addWidget(card2)
        layout.addStretch(1)

        scroll.setWidget(page)
        wrapper_layout.addWidget(scroll, 1)

        # 底部悬浮操作栏
        action_bar = QFrame()
        action_bar.setObjectName("ActionFooter")
        apply_card_shadow(action_bar, blur=18, y_offset=3, alpha=14)
        action_row = QHBoxLayout(action_bar)
        action_row.setContentsMargins(16, 11, 16, 11)
        action_row.setSpacing(10)

        self.test_email_btn = QPushButton("📨 一键发送测试邮件")
        self.test_email_btn.setObjectName("SuccessBtn")
        self.test_email_btn.clicked.connect(self._on_send_test_email)

        save_email_btn = QPushButton("💾 保存邮箱配置")
        save_email_btn.setObjectName("PrimaryBtn")
        save_email_btn.clicked.connect(self._on_save_config)

        sec_note = QLabel("🔒 授权码采用 Windows DPAPI 本机加密保存")
        sec_note.setObjectName("SubtleText")

        action_row.addWidget(self.test_email_btn)
        action_row.addWidget(save_email_btn)
        action_row.addStretch(1)
        action_row.addWidget(sec_note)
        wrapper_layout.addWidget(action_bar)
        return wrapper

    def _build_settings_tab(self) -> QWidget:
        wrapper = QWidget()
        wrapper_layout = QVBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(0, 2, 0, 0)
        wrapper_layout.setSpacing(12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("ScrollContent")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 2, 8, 8)
        layout.setSpacing(14)

        # 卡片 1：守护范围与自动续跑
        card1 = QFrame()
        card1.setObjectName("Card")
        apply_card_shadow(card1, blur=22, y_offset=4, alpha=14)
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(20, 18, 20, 18)
        c1.setSpacing(12)

        hdr1 = QHBoxLayout()
        t1 = QLabel("守护范围与额度恢复自动续跑")
        t1.setObjectName("SectionTitle")
        hdr1.addWidget(t1)
        hdr1.addStretch(1)
        self.auto_resume_chk = ToggleSwitch("开启额度恢复自动续跑")
        self.auto_resume_chk.setStyleSheet("font-weight: 700; color: #0f172a;")
        hdr1.addWidget(self.auto_resume_chk)
        c1.addLayout(hdr1)

        wm_form = QFormLayout()
        wm_form.setSpacing(10)
        self.watch_mode_combo = QComboBox()
        self.watch_mode_combo.addItem("仅守护我在首页勾选的会话（推荐，最安全，绝不误触历史会话）", "selected")
        self.watch_mode_combo.addItem("自动守护全部会话（注：手动暂停的历史会话仍绝不会自动启动）", "all")
        wm_form.addRow("会话守护范围：", self.watch_mode_combo)

        self.strategy_combo = QComboBox()
        self.strategy_combo.addItem("智能混合模式（推荐：自动点击桌面按钮 + 校准坐标 + 官方协议保底）", "hybrid")
        self.strategy_combo.addItem("仅模拟桌面按钮点击（不调用官方底层协议唤醒）", "ui_only")
        wm_form.addRow("自动续跑策略：", self.strategy_combo)
        c1.addLayout(wm_form)

        self.calib_status_lbl = QLabel("按钮坐标保底：未校准（将优先通过 Windows 智能控件识别自动查找「恢复目标 / Start」按钮）")
        self.calib_status_lbl.setObjectName("SubtleText")
        self.calib_status_lbl.setWordWrap(True)
        c1.addWidget(self.calib_status_lbl)

        calib_row = QHBoxLayout()
        calib_row.setSpacing(8)
        pick_btn = QPushButton("🎯 3 秒拾取 Start 按钮位置")
        pick_btn.setObjectName("GhostBtn")
        pick_btn.clicked.connect(self._on_open_calibration)
        clear_calib_btn = QPushButton("清除校准")
        clear_calib_btn.setObjectName("GhostBtn")
        clear_calib_btn.clicked.connect(self._on_clear_calibration)
        wake_test_btn = QPushButton("🪟 测试唤醒 Codex 窗口")
        wake_test_btn.setObjectName("GhostBtn")
        wake_test_btn.clicked.connect(self._on_test_wake_window)
        calib_row.addWidget(pick_btn)
        calib_row.addWidget(clear_calib_btn)
        calib_row.addWidget(wake_test_btn)
        calib_row.addStretch(1)
        c1.addLayout(calib_row)
        layout.addWidget(card1)

        # 卡片 2：跨电脑环境自适应
        card2 = QFrame()
        card2.setObjectName("Card")
        apply_card_shadow(card2, blur=22, y_offset=4, alpha=14)
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(20, 18, 20, 18)
        c2.setSpacing(10)

        t2 = QLabel("本机 Codex 环境自动识别（换电脑即拷即用）")
        t2.setObjectName("SectionTitle")
        c2.addWidget(t2)

        self.env_status_lbl = QLabel("正在检测本机 Codex 路径…")
        self.env_status_lbl.setWordWrap(True)
        self.env_status_lbl.setStyleSheet(
            "background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; "
            "padding: 10px 12px; color: #334155; line-height: 1.55;"
        )
        c2.addWidget(self.env_status_lbl)

        path_form = QFormLayout()
        path_form.setSpacing(9)

        home_row = QHBoxLayout()
        self.codex_home_edit = QLineEdit()
        self.codex_home_edit.setPlaceholderText("留空则自动识别当前电脑的 ~/.codex 目录")
        browse_home_btn = QPushButton("浏览…")
        browse_home_btn.setObjectName("GhostBtn")
        browse_home_btn.clicked.connect(self._on_browse_codex_home)
        home_row.addWidget(self.codex_home_edit, 1)
        home_row.addWidget(browse_home_btn)
        path_form.addRow("Codex 数据目录：", home_row)

        exe_row = QHBoxLayout()
        self.codex_exe_edit = QLineEdit()
        self.codex_exe_edit.setPlaceholderText("留空则优先识别无权限限制的本地 codex.exe")
        browse_exe_btn = QPushButton("浏览…")
        browse_exe_btn.setObjectName("GhostBtn")
        browse_exe_btn.clicked.connect(self._on_browse_codex_exe)
        exe_row.addWidget(self.codex_exe_edit, 1)
        exe_row.addWidget(browse_exe_btn)
        path_form.addRow("codex.exe 路径：", exe_row)

        c2.addLayout(path_form)
        layout.addWidget(card2)

        # 卡片 3：后台常驻与系统设置
        card3 = QFrame()
        card3.setObjectName("Card")
        apply_card_shadow(card3, blur=22, y_offset=4, alpha=14)
        c3 = QVBoxLayout(card3)
        c3.setContentsMargins(20, 18, 20, 18)
        c3.setSpacing(11)

        t3 = QLabel("后台常驻与系统设置")
        t3.setObjectName("SectionTitle")
        c3.addWidget(t3)

        self.autostart_chk = ToggleSwitch("随 Windows 开机自动启动（静默最小化到系统托盘）")
        self.tray_close_chk = ToggleSwitch("点击右上角关闭按钮时最小化到右下角托盘（保持后台守护）")
        c3.addWidget(self.autostart_chk)
        c3.addWidget(self.tray_close_chk)

        poll_row = QHBoxLayout()
        poll_row.addWidget(QLabel("后台检测频率（秒）："))
        self.poll_spin = QSpinBox()
        self.poll_spin.setRange(2, 60)
        self.poll_spin.setValue(4)
        poll_row.addWidget(self.poll_spin)
        poll_row.addStretch(1)
        c3.addLayout(poll_row)
        layout.addWidget(card3)
        layout.addStretch(1)

        scroll.setWidget(page)
        wrapper_layout.addWidget(scroll, 1)

        save_bar = QFrame()
        save_bar.setObjectName("ActionFooter")
        apply_card_shadow(save_bar, blur=18, y_offset=3, alpha=14)
        sb_layout = QHBoxLayout(save_bar)
        sb_layout.setContentsMargins(16, 11, 16, 11)
        save_btn = QPushButton("💾 保存全部设置")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._on_save_config)
        sb_layout.addWidget(save_btn)
        sb_layout.addStretch(1)
        wrapper_layout.addWidget(save_bar)
        return wrapper

    def _build_logs_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(12)

        console = QFrame()
        console.setObjectName("ConsoleCard")
        apply_card_shadow(console, blur=24, y_offset=6, alpha=28)
        cl = QVBoxLayout(console)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(6)

        hdr = QHBoxLayout()
        dots = QLabel("●  ●  ●")
        dots.setStyleSheet("color: #475569; font-size: 11px; letter-spacing: 2px;")
        title = QLabel("SnipatCodex 实时守护时间线")
        title.setStyleSheet("color: #94a3b8; font-size: 12px; font-weight: 600;")
        hdr.addWidget(dots)
        hdr.addSpacing(8)
        hdr.addWidget(title)
        hdr.addStretch(1)
        cl.addLayout(hdr)

        self.log_viewer = QPlainTextEdit()
        self.log_viewer.setObjectName("LogViewer")
        self.log_viewer.setReadOnly(True)
        self.log_viewer.setMaximumBlockCount(1000)
        cl.addWidget(self.log_viewer, 1)
        layout.addWidget(console, 1)

        btn_row = QHBoxLayout()
        clear_btn = QPushButton("清空日志")
        clear_btn.setObjectName("GhostBtn")
        clear_btn.clicked.connect(self.log_viewer.clear)

        open_cfg_btn = QPushButton("📂 打开配置文件夹")
        open_cfg_btn.setObjectName("GhostBtn")
        open_cfg_btn.clicked.connect(self._on_open_config_dir)

        btn_row.addWidget(clear_btn)
        btn_row.addWidget(open_cfg_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)
        return page

    # ------------------------------------------------------------------
    # 信号绑定与配置填充
    # ------------------------------------------------------------------
    def _connect_signals(self) -> None:
        self._service.goals_updated.connect(self._on_goals_updated)
        self._service.quota_updated.connect(self._on_quota_updated)
        self._service.env_updated.connect(self._on_env_updated)
        self._service.log_message.connect(self._append_log)
        self._service.tray_notify.connect(self._tray.notify)
        self._service.manual_resume_finished.connect(self._on_manual_resume_finished)

        self._tray.open_requested.connect(self._bring_to_front)
        self._tray.toggle_monitoring_requested.connect(self._on_toggle_monitoring)
        self._tray.test_email_requested.connect(self._on_send_test_email)
        self._tray.quit_requested.connect(self._quit_completely)

    def _populate_forms_from_config(self) -> None:
        cfg = self._config
        self.email_enabled_chk.setChecked(cfg.email.enabled)
        idx = self.provider_combo.findData(cfg.email.provider)
        if idx >= 0:
            self.provider_combo.setCurrentIndex(idx)
        self.sender_edit.setText(cfg.email.sender_email)
        self.password_edit.setText(decrypt_secret(cfg.email.encrypted_password))
        self.recipient_edit.setText(cfg.email.recipient_email)
        self.smtp_host_edit.setText(cfg.email.smtp_host)
        self.smtp_port_spin.setValue(int(cfg.email.smtp_port or 465))
        self.smtp_ssl_chk.setChecked(cfg.email.use_ssl)
        self.smtp_tls_chk.setChecked(cfg.email.use_starttls)
        self.advanced_smtp_box.setVisible(cfg.email.provider == "custom")

        self.chk_notify_human.setChecked(cfg.email.notify_on_human_action)
        self.chk_notify_quota.setChecked(cfg.email.notify_on_quota_events)
        self.chk_notify_complete.setChecked(cfg.email.notify_on_complete)
        rep_idx = self.repeat_combo.findData(cfg.email.repeat_remind_minutes)
        if rep_idx >= 0:
            self.repeat_combo.setCurrentIndex(rep_idx)

        self.auto_resume_chk.setChecked(cfg.resume.auto_resume_enabled)
        wm_idx = self.watch_mode_combo.findData(cfg.watch_mode)
        if wm_idx >= 0:
            self.watch_mode_combo.setCurrentIndex(wm_idx)
        self.hide_inactive_chk.setChecked(cfg.hide_inactive_goals)
        st_idx = self.strategy_combo.findData(cfg.resume.strategy)
        if st_idx >= 0:
            self.strategy_combo.setCurrentIndex(st_idx)
        self._update_calibration_label()

        self.codex_home_edit.setText(cfg.custom_codex_home)
        self.codex_exe_edit.setText(cfg.custom_codex_exe)
        self.autostart_chk.setChecked(self._service.platform_adapter.is_autostart_enabled())
        self.tray_close_chk.setChecked(cfg.minimize_to_tray_on_close)
        self.poll_spin.setValue(max(2, int(cfg.poll_interval_seconds)))
        self._update_top_banner()

    def _collect_email_config_from_ui(self) -> tuple[EmailConfig, str]:
        provider = str(self.provider_combo.currentData() or "qq")
        preset = EMAIL_PROVIDER_PRESETS.get(provider)
        if provider != "custom" and preset is not None:
            host = preset.smtp_host
            port = preset.smtp_port
            use_ssl = preset.use_ssl
            use_tls = preset.use_starttls
        else:
            host = self.smtp_host_edit.text().strip()
            port = int(self.smtp_port_spin.value())
            use_ssl = self.smtp_ssl_chk.isChecked()
            use_tls = self.smtp_tls_chk.isChecked()

        raw_pwd = self.password_edit.text().strip()
        enc_pwd = encrypt_secret(raw_pwd) if raw_pwd else ""
        email_cfg = EmailConfig(
            enabled=self.email_enabled_chk.isChecked(),
            provider=provider,
            smtp_host=host,
            smtp_port=port,
            use_ssl=use_ssl,
            use_starttls=use_tls,
            sender_email=self.sender_edit.text().strip(),
            encrypted_password=enc_pwd,
            recipient_email=self.recipient_edit.text().strip(),
            notify_on_human_action=self.chk_notify_human.isChecked(),
            notify_on_quota_events=self.chk_notify_quota.isChecked(),
            notify_on_complete=self.chk_notify_complete.isChecked(),
            repeat_remind_minutes=int(self.repeat_combo.currentData() or 0),
        )
        return email_cfg, raw_pwd

    # ------------------------------------------------------------------
    # 状态渲染
    # ------------------------------------------------------------------
    def _on_goals_updated(self, goals: list[GoalSnapshot]) -> None:
        self._goals = goals
        self._render_goal_cards()
        self._update_top_banner()

    def _on_quota_updated(self, quota: Optional[QuotaSnapshot]) -> None:
        self._quota = quota
        self._refresh_countdown_view()

    def _on_env_updated(self, env: CodexEnvironment) -> None:
        db_flag = "✅ 已检测到 goals_1.sqlite" if env.goals_db_exists else "⚠️ 暂未发现 goals_1.sqlite（尚未运行过 Goal 或目录不对）"
        if env.codex_exe_runnable:
            exe_flag = f"✅ 官方接口模式可用（{env.codex_exe}）"
        else:
            exe_flag = "✅ 本地只读兼容模式（已自动绕过 WindowsApps 权限限制，使用本地会话日志读取额度 + 商店别名唤醒窗口）"
        self.env_status_lbl.setText(
            f"电脑名称：{env.detected_machine_name}\n"
            f"数据目录：{env.codex_home}（{db_flag}）\n"
            f"运行模式：{exe_flag}"
        )

    def _update_top_banner(self) -> None:
        enabled = self._config.monitoring_enabled
        watched = filter_watched_goals(self._goals, self._config)
        ignored_cnt = max(0, len(self._goals) - len(watched))
        has_human = any(g.pending_human_action is not None for g in watched)
        has_quota = any(g.status == GoalStatus.USAGE_LIMITED for g in watched)

        if self._config.watch_mode == "selected":
            self.watch_scope_lbl.setText(
                f"🛡️ 安全模式：仅守护已勾选的 {len(watched)} 个会话（其余 {ignored_cnt} 个未勾选会话已彻底忽略，绝不会自动启动）"
            )
        else:
            self.watch_scope_lbl.setText(
                f"🛡️ 全量监测模式：共监测 {len(watched)} 个会话（仅 usage_limited 会自动续跑，手动暂停会话绝不会自动启动）"
            )

        if not enabled:
            self.status_dot.set_color("#94a3b8")
            self.status_title_lbl.setText("后台守护已暂停")
            self.status_sub_lbl.setText("点击右侧「开启守护」恢复实时监测与自动续跑")
            self.toggle_btn.setText("▶ 开启守护")
            self._tray.set_state("paused", f"{APP_DISPLAY_NAME}（已暂停）", False)
        elif has_human:
            self.status_dot.set_color("#ef4444")
            self.status_title_lbl.setText("已守护的 Goal 需要您人工介入处理！")
            self.status_sub_lbl.setText("请查看下方红色卡片并回到 Codex 桌面端确认操作")
            self.toggle_btn.setText("⏸ 暂停守护")
            self._tray.set_state("alert", f"{APP_DISPLAY_NAME} · 有任务需人工操作！", True)
        elif has_quota:
            self.status_dot.set_color("#f59e0b")
            self.status_title_lbl.setText("已守护的 Goal 额度不足 · 等待自动续跑")
            self.status_sub_lbl.setText("已开启额度恢复倒计时，重置后将自动点击恢复按钮")
            self.toggle_btn.setText("⏸ 暂停守护")
            self._tray.set_state("quota", f"{APP_DISPLAY_NAME} · 等待额度恢复自动续跑", True)
        else:
            self.status_dot.set_color("#10b981")
            self.status_title_lbl.setText("正在后台守护 Codex Goal")
            if self._config.watch_mode == "selected" and len(watched) == 0 and len(self._goals) > 0:
                sub = f"发现 {len(self._goals)} 个历史/会话，当前勾选守护 0 个（请在下方卡片拨动开关勾选要守护的任务）"
            else:
                sub = (
                    f"正在守护 {len(watched)} 个任务（已忽略 {ignored_cnt} 个）"
                    f" · 邮件提醒：{'已开启' if self._config.email.enabled else '未开启'}"
                )
            self.status_sub_lbl.setText(sub)
            self.toggle_btn.setText("⏸ 暂停守护")
            self._tray.set_state("active", f"{APP_DISPLAY_NAME} · 守护 {len(watched)} 个任务", True)

    def _refresh_countdown_view(self) -> None:
        q = self._quota
        if q is None:
            self.quota_meter.update_quota("⏳ 正在读取 Codex 账号额度状态…", None, None)
            return
        if q.raw_error:
            self.quota_meter.update_quota(
                "🟢 本地只读兼容模式运行中（额度信息将在 Codex 运行新回合后自动同步）",
                None,
                None,
            )
            return

        p_pct = q.primary.used_percent if q.primary is not None else None
        s_pct = q.secondary.used_percent if q.secondary is not None else None
        source_tag = "（本地日志）" if q.plan_type in ("local-log", "local-error-log", "local-readonly") else ""

        if not q.is_available_now and q.next_reset_unix:
            headline = f"🟠 额度已达上限{source_tag} · {_format_countdown(q.next_reset_unix)}"
        elif q.is_available_now:
            headline = f"🟢 Codex 账号额度充足{source_tag}"
        else:
            headline = f"🟠 当前账号受限{source_tag}"

        self.quota_meter.update_quota(headline, p_pct, s_pct)

        for lbl in self.goals_container.findChildren(QLabel, "CountdownLabel"):
            if q.next_reset_unix:
                lbl.setText(f"⏳ 额度不足暂停中 · {_format_countdown(q.next_reset_unix)}，恢复后将自动点击继续")

    def _render_goal_cards(self) -> None:
        while self.goals_layout.count() > 0:
            item = self.goals_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        watched_set = set(self._config.watched_thread_ids or [])
        all_mode = self._config.watch_mode == "all"

        visible_goals = [
            g
            for g in self._goals
            if not (
                self._config.hide_inactive_goals
                and g.status in (GoalStatus.PAUSED, GoalStatus.COMPLETE)
                and (g.thread_id not in watched_set)
            )
        ]

        if not visible_goals:
            empty = QFrame()
            empty.setObjectName("Card")
            apply_card_shadow(empty, blur=18, y_offset=4, alpha=12)
            el = QVBoxLayout(empty)
            el.setContentsMargins(24, 40, 24, 40)
            el.setSpacing(6)
            if self._goals:
                lbl = QLabel(f"已隐藏 {len(self._goals)} 个已暂停 / 已完成的历史会话")
                sub = QLabel("关闭上方「隐藏已暂停/已完成」开关可重新查看全部历史会话。")
            else:
                lbl = QLabel("当前电脑的 Codex 中还没有检测到 Goal 任务")
                sub = QLabel("当你在 OpenAI Codex 桌面客户端中开启一个 Goal 后，这里会自动出现实时监控卡片。")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("font-size: 15px; font-weight: 700; color: #334155;")
            sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sub.setObjectName("SubtleText")
            el.addWidget(lbl)
            el.addWidget(sub)
            self.goals_layout.addWidget(empty)
            self.goals_layout.addStretch(1)
            return

        badge_styles = {
            GoalStatus.ACTIVE: ("#dcfce7", "#15803d"),
            GoalStatus.BLOCKED: ("#fee2e2", "#b91c1c"),
            GoalStatus.USAGE_LIMITED: ("#fef3c7", "#b45309"),
            GoalStatus.BUDGET_LIMITED: ("#ffedd5", "#c2410c"),
            GoalStatus.PAUSED: ("#f1f5f9", "#475569"),
            GoalStatus.COMPLETE: ("#dbeafe", "#1d4ed8"),
            GoalStatus.UNKNOWN: ("#f1f5f9", "#475569"),
        }

        visible_goals.sort(
            key=lambda g: (
                0 if (all_mode or g.thread_id in watched_set) else 1,
                0 if g.status in (GoalStatus.BLOCKED, GoalStatus.USAGE_LIMITED, GoalStatus.ACTIVE) else 1,
                -g.updated_at_ms,
            )
        )

        for g in visible_goals:
            is_watched = all_mode or (g.thread_id in watched_set)
            card = QFrame()
            card.setObjectName("WatchedCard" if is_watched else "IgnoredCard")
            apply_card_shadow(
                card,
                blur=22 if is_watched else 14,
                y_offset=5 if is_watched else 3,
                alpha=18 if is_watched else 10,
                color_rgb=(37, 99, 235) if is_watched else (15, 23, 42),
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(18, 15, 18, 15)
            cl.setSpacing(10)

            # 顶部守护滑动开关行
            watch_row = QHBoxLayout()
            watch_sw = ToggleSwitch(
                "守护此任务（人工介入发邮件 + 额度恢复自动续跑）"
                if not all_mode
                else "当前为全量守护模式（可在设置切换为按会话勾选）"
            )
            watch_sw.setChecked(is_watched)
            watch_sw.setEnabled(not all_mode)
            watch_sw.setStyleSheet(
                "font-weight: 700; color: #1e40af; font-size: 12.5px;"
                if is_watched
                else "font-weight: 600; color: #64748b; font-size: 12.5px;"
            )
            tid_for_sw = g.thread_id
            watch_sw.toggled.connect(lambda checked, t=tid_for_sw: self._on_goal_watch_toggled(t, checked))
            watch_row.addWidget(watch_sw, 1)

            state_pill = QLabel("🛡️ 守护中" if is_watched else "已忽略 · 不监测不启动")
            state_pill.setStyleSheet(
                "background: #dbeafe; color: #1d4ed8; padding: 3px 10px; border-radius: 10px; font-size: 11.5px; font-weight: 700;"
                if is_watched
                else "background: #e2e8f0; color: #64748b; padding: 3px 10px; border-radius: 10px; font-size: 11.5px; font-weight: 600;"
            )
            watch_row.addWidget(state_pill)
            cl.addLayout(watch_row)

            # 细分隔线
            sep = QFrame()
            sep.setFixedHeight(1)
            sep.setStyleSheet("background-color: #f1f5f9; border: none;")
            cl.addWidget(sep)

            # 标题与状态徽章
            top_row = QHBoxLayout()
            top_row.setSpacing(10)
            name_lbl = QLabel(g.display_name)
            name_lbl.setWordWrap(True)
            name_lbl.setStyleSheet(
                "font-size: 15px; font-weight: 700; color: #0f172a;"
                if is_watched
                else "font-size: 14px; font-weight: 600; color: #475569;"
            )
            top_row.addWidget(name_lbl, 1)

            bg_c, fg_c = badge_styles.get(g.status, ("#f1f5f9", "#475569"))
            badge = QLabel(g.status.label_zh)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setStyleSheet(
                f"background: {bg_c}; color: {fg_c}; padding: 4px 12px; "
                f"border-radius: 10px; font-size: 12px; font-weight: 700;"
            )
            top_row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
            cl.addLayout(top_row)

            obj_lbl = QLabel(g.objective_preview)
            obj_lbl.setWordWrap(True)
            obj_lbl.setStyleSheet("color: #64748b; font-size: 12.5px; line-height: 1.45;")
            cl.addWidget(obj_lbl)

            # 精致胶囊指标行
            chips_row = QHBoxLayout()
            chips_row.setSpacing(8)
            chips_row.addWidget(make_meta_chip(f"⏱ 已运行 {_format_duration(g.time_used_seconds)}"))
            tok_txt = f"🔢 {g.tokens_used:,}" + (f" / {g.token_budget:,}" if g.token_budget else " Tokens")
            chips_row.addWidget(make_meta_chip(tok_txt))
            if g.cwd:
                short_cwd = g.cwd if len(g.cwd) <= 44 else "…" + g.cwd[-42:]
                cwd_chip = make_meta_chip(f"📁 {short_cwd}")
                cwd_chip.setToolTip(g.cwd)
                chips_row.addWidget(cwd_chip)
            chips_row.addStretch(1)
            cl.addLayout(chips_row)

            if g.status == GoalStatus.PAUSED:
                paused_note = QLabel("ℹ️ 该会话处于手动暂停（paused）状态，程序绝不会主动启动或点击它。")
                paused_note.setObjectName("SubtleText")
                paused_note.setWordWrap(True)
                cl.addWidget(paused_note)

            if is_watched and g.pending_human_action is not None:
                alert_box = QFrame()
                alert_box.setObjectName("AlertBox")
                al = QVBoxLayout(alert_box)
                al.setContentsMargins(12, 9, 12, 9)
                al_lbl = QLabel(f"🔴 {g.pending_human_action.title}：{g.pending_human_action.detail}")
                al_lbl.setWordWrap(True)
                al_lbl.setStyleSheet("color: #991b1b; font-weight: 600; font-size: 12.5px;")
                al.addWidget(al_lbl)
                cl.addWidget(alert_box)

            if g.status == GoalStatus.USAGE_LIMITED:
                qbox = QFrame()
                qbox.setObjectName("QuotaBox")
                ql = QVBoxLayout(qbox)
                ql.setContentsMargins(12, 9, 12, 9)
                if is_watched:
                    cd_text = (
                        f"⏳ 额度不足暂停中 · {_format_countdown(self._quota.next_reset_unix)}，恢复后将自动点击继续"
                        if self._quota and self._quota.next_reset_unix
                        else "⏳ 额度不足暂停中，后台正在持续监测额度重置时间…"
                    )
                else:
                    cd_text = "⏸ 该会话因额度不足暂停，但尚未开启「守护此任务」，程序不会自动恢复它。"
                cd_lbl = QLabel(cd_text)
                cd_lbl.setObjectName("CountdownLabel" if is_watched else "")
                cd_lbl.setWordWrap(True)
                cd_lbl.setStyleSheet("color: #92400e; font-weight: 600; font-size: 12.5px;")
                ql.addWidget(cd_lbl)
                cl.addWidget(qbox)

            if is_watched and g.status == GoalStatus.USAGE_LIMITED:
                btn_row = QHBoxLayout()
                resume_btn = QPushButton("▶ 立即测试点击 Start / 恢复继续")
                resume_btn.setObjectName("WarningBtn")
                tid = g.thread_id
                resume_btn.clicked.connect(lambda _=False, t=tid: self._on_manual_resume(t))
                btn_row.addWidget(resume_btn)
                btn_row.addStretch(1)
                cl.addLayout(btn_row)

            self.goals_layout.addWidget(card)

        self.goals_layout.addStretch(1)

    # ------------------------------------------------------------------
    # 交互动作
    # ------------------------------------------------------------------
    def _on_toggle_monitoring(self) -> None:
        self._config.monitoring_enabled = not self._config.monitoring_enabled
        self._config_mgr.save(self._config)
        self._service.update_config(self._config)
        self._update_top_banner()
        self._append_log("▶ 已开启后台守护" if self._config.monitoring_enabled else "⏸ 已暂停后台守护")

    def _on_provider_changed(self) -> None:
        key = str(self.provider_combo.currentData() or "qq")
        preset = EMAIL_PROVIDER_PRESETS.get(key)
        is_custom = key == "custom"
        self.advanced_smtp_box.setVisible(is_custom)
        if preset and not is_custom:
            self.smtp_host_edit.setText(preset.smtp_host)
            self.smtp_port_spin.setValue(preset.smtp_port)
            self.smtp_ssl_chk.setChecked(preset.use_ssl)
            self.smtp_tls_chk.setChecked(preset.use_starttls)

    def _open_auth_guide(self) -> None:
        key = str(self.provider_combo.currentData() or "qq")
        dlg = EmailAuthGuideDialog(key, self)
        dlg.exec()

    def _on_send_test_email(self) -> None:
        email_cfg, raw_pwd = self._collect_email_config_from_ui()
        self.test_email_btn.setEnabled(False)
        self.test_email_btn.setText("⏳ 正在发送测试邮件…")
        self._test_worker = _TestEmailWorker(email_cfg, raw_pwd)
        self._test_worker.finished_result.connect(self._on_test_email_finished)
        self._test_worker.start()

    def _on_test_email_finished(self, ok: bool, msg: str) -> None:
        self.test_email_btn.setEnabled(True)
        self.test_email_btn.setText("📨 一键发送测试邮件")
        if ok:
            self._append_log(f"📧 测试邮件发送成功：{msg}")
            QMessageBox.information(self, "测试邮件发送成功", f"{msg}\n\n请检查你的收件箱（如未看到请顺便看一眼垃圾箱）。")
        else:
            self._append_log(f"⚠️ 测试邮件发送失败：{msg}")
            QMessageBox.warning(self, "测试邮件发送失败", msg)

    def _on_goal_watch_toggled(self, thread_id: str, checked: bool) -> None:
        watched = list(self._config.watched_thread_ids or [])
        if checked and thread_id not in watched:
            watched.append(thread_id)
        elif not checked and thread_id in watched:
            watched.remove(thread_id)
        self._config.watched_thread_ids = watched
        self._config_mgr.save(self._config)
        self._service.update_config(self._config)
        self._render_goal_cards()
        self._update_top_banner()
        self._append_log(
            f"{'🛡️ 已加入守护名单' if checked else '已取消守护（彻底忽略）'}：会话 {thread_id[:8]}…"
        )

    def _on_hide_inactive_toggled(self, checked: bool) -> None:
        self._config.hide_inactive_goals = checked
        self._config_mgr.save(self._config)
        self._render_goal_cards()

    def _on_select_active_goals(self) -> None:
        active_ids = [
            g.thread_id
            for g in self._goals
            if g.status in (GoalStatus.ACTIVE, GoalStatus.BLOCKED, GoalStatus.USAGE_LIMITED)
        ]
        self._config.watched_thread_ids = active_ids
        self._config_mgr.save(self._config)
        self._service.update_config(self._config)
        self._render_goal_cards()
        self._update_top_banner()
        self._append_log(f"🛡️ 已一键勾选 {len(active_ids)} 个活跃/受阻/限流任务，其余暂停历史会话均忽略。")

    def _on_clear_watched_goals(self) -> None:
        self._config.watched_thread_ids = []
        self._config_mgr.save(self._config)
        self._service.update_config(self._config)
        self._render_goal_cards()
        self._update_top_banner()
        self._append_log("已清空全部守护勾选，当前不会对任何会话触发提醒或自动恢复。")

    def _on_save_config(self) -> None:
        email_cfg, _ = self._collect_email_config_from_ui()
        self._config.email = email_cfg
        self._config.watch_mode = str(self.watch_mode_combo.currentData() or "selected")
        self._config.resume.auto_resume_enabled = self.auto_resume_chk.isChecked()
        self._config.resume.strategy = str(self.strategy_combo.currentData() or "hybrid")
        self._config.custom_codex_home = self.codex_home_edit.text().strip()
        self._config.custom_codex_exe = self.codex_exe_edit.text().strip()
        self._config.minimize_to_tray_on_close = self.tray_close_chk.isChecked()
        self._config.poll_interval_seconds = int(self.poll_spin.value())

        want_autostart = self.autostart_chk.isChecked()
        self._config.autostart_windows = want_autostart
        ok_auto, msg_auto = self._service.platform_adapter.set_autostart(want_autostart)
        if not ok_auto:
            self._append_log(f"⚠️ {msg_auto}")

        self._config_mgr.save(self._config)
        self._service.update_config(self._config)
        self._render_goal_cards()
        self._update_top_banner()
        self._append_log("💾 配置已保存并立即生效（授权码已通过 Windows DPAPI 加密存储）")
        QMessageBox.information(self, "保存成功", "你的全部设置已保存并立即生效！")

    def _update_calibration_label(self) -> None:
        rx = self._config.resume.calibrated_rel_x
        ry = self._config.resume.calibrated_rel_y
        if rx is not None and ry is not None:
            self.calib_status_lbl.setText(
                f"✅ 已记录 Start 按钮保底位置：Codex 窗口内相对坐标 ({rx * 100:.1f}%, {ry * 100:.1f}%)。"
                "即使拖拽或缩放 Codex 窗口也可自动按比例换算点击。"
            )
        else:
            self.calib_status_lbl.setText(
                "按钮坐标保底：未校准（将优先通过 Windows 智能控件识别自动查找「恢复目标 / Start」按钮）"
            )

    def _on_open_calibration(self) -> None:
        env = self._service.environment
        dlg = ButtonCalibrationDialog(
            adapter=self._service.platform_adapter,
            codex_exe=env.codex_exe if env.codex_exe_runnable else "",
            desktop_app_exe=env.desktop_app_exe,
            desktop_app_aumid=env.desktop_app_aumid,
            parent=self,
        )
        dlg.calibrated.connect(self._on_calibration_saved)
        dlg.exec()

    def _on_calibration_saved(self, rel_x: float, rel_y: float) -> None:
        self._config.resume.calibrated_rel_x = rel_x
        self._config.resume.calibrated_rel_y = rel_y
        self._config_mgr.save(self._config)
        self._service.update_config(self._config)
        self._update_calibration_label()
        self._append_log(f"🎯 已完成 Start 按钮保底校准：相对坐标 ({rel_x * 100:.1f}%, {rel_y * 100:.1f}%)")
        QMessageBox.information(
            self,
            "校准成功",
            f"已记住按钮在 Codex 窗口中的相对位置 ({rel_x * 100:.1f}%, {rel_y * 100:.1f}%)！",
        )

    def _on_clear_calibration(self) -> None:
        self._config.resume.calibrated_rel_x = None
        self._config.resume.calibrated_rel_y = None
        self._config_mgr.save(self._config)
        self._service.update_config(self._config)
        self._update_calibration_label()
        self._append_log("已清除手动坐标校准记录。")

    def _on_test_wake_window(self) -> None:
        env = self._service.environment
        ok, msg = self._service.platform_adapter.wake_codex_window(
            env.codex_exe if env.codex_exe_runnable else "",
            env.desktop_app_exe,
            env.desktop_app_aumid,
        )
        self._append_log(f"🪟 窗口唤醒测试：{msg}")
        if ok:
            QMessageBox.information(self, "唤醒成功", msg)
        else:
            QMessageBox.warning(self, "唤醒未成功", msg)

    def _on_manual_resume(self, thread_id: str) -> None:
        self._append_log(f"收到手动触发恢复请求（会话 {thread_id[:8]}…），正在后台执行…")
        self._service.request_manual_resume(thread_id)

    def _on_manual_resume_finished(self, _thread_id: str, ok: bool, msg: str) -> None:
        if ok:
            QMessageBox.information(self, "恢复指令已执行", msg)
        else:
            QMessageBox.warning(self, "未能自动恢复", msg)

    def _on_browse_codex_home(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择 Codex 数据目录（包含 goals_1.sqlite 的 .codex 目录）")
        if path:
            self.codex_home_edit.setText(path)
            self._on_env_updated(discover_environment(path, self.codex_exe_edit.text().strip()))

    def _on_browse_codex_exe(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 codex.exe", "", "可执行文件 (*.exe)")
        if path:
            self.codex_exe_edit.setText(path)
            self._on_env_updated(discover_environment(self.codex_home_edit.text().strip(), path))

    def _on_open_config_dir(self) -> None:
        cfg_dir = get_config_dir()
        if sys.platform == "win32":
            os.startfile(str(cfg_dir))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(cfg_dir)])

    def _append_log(self, text: str) -> None:
        self.log_viewer.appendPlainText(text)

    def _bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._force_quit and self._config.minimize_to_tray_on_close:
            event.ignore()
            self.hide()
            self._tray.notify(
                APP_DISPLAY_NAME,
                "已最小化到右下角系统托盘，继续在后台守护你的 Codex Goal（右键托盘图标可彻底退出）。",
                "info",
            )
            return
        self._service.stop()
        self._tray.hide()
        event.accept()

    def _quit_completely(self) -> None:
        self._force_quit = True
        self._service.stop()
        self._tray.hide()
        QApplication.quit()
