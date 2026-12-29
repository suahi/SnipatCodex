"""SnipatCodex 主窗口：小白友好 4 页签交互界面。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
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
    QTabWidget,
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
from snipat_codex.core.guardian_service import GuardianService
from snipat_codex.models import AppConfig, CodexEnvironment, EmailConfig, GoalSnapshot, GoalStatus, QuotaSnapshot
from snipat_codex.ui.calibration_overlay import ButtonCalibrationDialog
from snipat_codex.ui.help_dialogs import EmailAuthGuideDialog
from snipat_codex.ui.styles import APP_STYLESHEET
from snipat_codex.ui.tray_icon import AppTrayIcon, make_status_icon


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
    """SnipatCodex 主交互窗口。"""

    def __init__(self, start_minimized: bool = False) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_DISPLAY_NAME} v{__version__}")
        self.setWindowIcon(make_status_icon("#2563eb", "S"))
        self.resize(860, 720)
        self.setMinimumSize(760, 620)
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

        # 每秒刷新一次界面上的额度倒计时文本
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

    # ------------------------------------------------------------------
    # UI 搭建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("PageRoot")
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(18, 16, 18, 16)
        main_layout.setSpacing(14)

        # 顶部总状态横幅卡片
        banner = QFrame()
        banner.setObjectName("BannerCard")
        b_layout = QHBoxLayout(banner)
        b_layout.setContentsMargins(18, 14, 18, 14)
        b_layout.setSpacing(14)

        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("font-size: 24px; color: #16a34a;")
        b_layout.addWidget(self.status_dot)

        text_col = QVBoxLayout()
        text_col.setSpacing(3)
        self.status_title_lbl = QLabel("正在后台守护 Codex Goal")
        self.status_title_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #111827;")
        self.status_sub_lbl = QLabel("正在连接本机 Codex 状态库并读取账号额度…")
        self.status_sub_lbl.setObjectName("SubtleText")
        text_col.addWidget(self.status_title_lbl)
        text_col.addWidget(self.status_sub_lbl)
        b_layout.addLayout(text_col, 1)

        self.toggle_btn = QPushButton("⏸ 暂停守护")
        self.toggle_btn.setMinimumWidth(120)
        self.toggle_btn.clicked.connect(self._on_toggle_monitoring)
        b_layout.addWidget(self.toggle_btn)

        main_layout.addWidget(banner)

        # 4 个直观页签
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_dashboard_tab(), "📋 任务监控")
        self.tabs.addTab(self._build_email_tab(), "📧 邮箱提醒")
        self.tabs.addTab(self._build_settings_tab(), "⚙️ 自动续跑与设置")
        self.tabs.addTab(self._build_logs_tab(), "📝 守护日志")
        main_layout.addWidget(self.tabs, 1)

    def _build_dashboard_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 10, 2, 2)
        layout.setSpacing(10)

        # 额度概览条
        quota_bar = QFrame()
        quota_bar.setObjectName("Card")
        qb_layout = QHBoxLayout(quota_bar)
        qb_layout.setContentsMargins(14, 10, 14, 10)
        self.quota_summary_lbl = QLabel("⏳ 正在读取 Codex 账号额度状态…")
        self.quota_summary_lbl.setStyleSheet("font-weight: 600; color: #374151;")
        qb_layout.addWidget(self.quota_summary_lbl, 1)

        refresh_btn = QPushButton("🔄 立即刷新")
        refresh_btn.clicked.connect(self._service.request_immediate_refresh)
        qb_layout.addWidget(refresh_btn)
        layout.addWidget(quota_bar)

        # Goal 卡片滚动区
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.goals_container = QWidget()
        self.goals_container.setObjectName("ScrollContent")
        self.goals_layout = QVBoxLayout(self.goals_container)
        self.goals_layout.setContentsMargins(0, 0, 4, 0)
        self.goals_layout.setSpacing(10)
        self.goals_layout.addStretch(1)
        scroll.setWidget(self.goals_container)
        layout.addWidget(scroll, 1)
        return page

    def _build_email_tab(self) -> QWidget:
        wrapper = QWidget()
        wrapper_layout = QVBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(0, 6, 0, 0)
        wrapper_layout.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("ScrollContent")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 4, 8, 8)
        layout.setSpacing(12)

        # 卡片 1：3 步邮箱配置
        card1 = QFrame()
        card1.setObjectName("Card")
        c1_layout = QVBoxLayout(card1)
        c1_layout.setContentsMargins(18, 16, 18, 16)
        c1_layout.setSpacing(12)

        t1 = QLabel("第一步：填写邮箱信息（30 秒搞定）")
        t1.setObjectName("SectionTitle")
        c1_layout.addWidget(t1)

        self.email_enabled_chk = QCheckBox("开启邮件提醒功能（强烈建议开启）")
        self.email_enabled_chk.setStyleSheet("font-weight: 600; color: #111827;")
        c1_layout.addWidget(self.email_enabled_chk)

        form = QFormLayout()
        form.setSpacing(10)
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
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("填入 16 位邮箱授权码（不是登录密码）")
        pwd_row.addWidget(self.password_edit, 1)

        self.show_pwd_btn = QPushButton("显示")
        self.show_pwd_btn.setCheckable(True)
        self.show_pwd_btn.setFixedWidth(58)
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

        # 高级 SMTP 参数（选自定义时展开）
        self.advanced_smtp_box = QWidget()
        adv_layout = QFormLayout(self.advanced_smtp_box)
        adv_layout.setContentsMargins(0, 6, 0, 0)
        adv_layout.setSpacing(8)
        self.smtp_host_edit = QLineEdit()
        self.smtp_port_spin = QSpinBox()
        self.smtp_port_spin.setRange(1, 65535)
        self.smtp_port_spin.setValue(465)
        self.smtp_ssl_chk = QCheckBox("使用 SSL 加密（端口 465）")
        self.smtp_tls_chk = QCheckBox("使用 STARTTLS 加密（端口 587）")
        adv_layout.addRow("SMTP 服务器：", self.smtp_host_edit)
        adv_layout.addRow("SMTP 端口：", self.smtp_port_spin)
        adv_layout.addRow("", self.smtp_ssl_chk)
        adv_layout.addRow("", self.smtp_tls_chk)
        form.addRow("", self.advanced_smtp_box)

        c1_layout.addLayout(form)
        layout.addWidget(card1)

        # 卡片 2：提醒触发规则
        card2 = QFrame()
        card2.setObjectName("Card")
        c2_layout = QVBoxLayout(card2)
        c2_layout.setContentsMargins(18, 16, 18, 16)
        c2_layout.setSpacing(10)

        t2 = QLabel("第二步：选择什么时候发邮件提醒我")
        t2.setObjectName("SectionTitle")
        c2_layout.addWidget(t2)

        self.chk_notify_human = QCheckBox("需要人工介入时发邮件提醒（等待权限审批、Codex 提问、状态变为 blocked）")
        self.chk_notify_quota = QCheckBox("遇到额度不足暂停 / 额度恢复并自动续跑成功时也发邮件告知（可选）")
        self.chk_notify_complete = QCheckBox("Goal 任务顺利完成时发邮件报喜（可选）")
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

        # 底部固定操作按钮区（始终可见，无需滚动查找）
        action_bar = QFrame()
        action_bar.setObjectName("Card")
        action_row = QHBoxLayout(action_bar)
        action_row.setContentsMargins(14, 10, 14, 10)
        self.test_email_btn = QPushButton("📨 一键发送测试邮件")
        self.test_email_btn.setObjectName("SuccessBtn")
        self.test_email_btn.clicked.connect(self._on_send_test_email)

        save_email_btn = QPushButton("💾 保存邮箱配置")
        save_email_btn.setObjectName("PrimaryBtn")
        save_email_btn.clicked.connect(self._on_save_config)

        action_row.addWidget(self.test_email_btn)
        action_row.addWidget(save_email_btn)
        action_row.addStretch(1)
        wrapper_layout.addWidget(action_bar)
        return wrapper

    def _build_settings_tab(self) -> QWidget:
        wrapper = QWidget()
        wrapper_layout = QVBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(0, 6, 0, 0)
        wrapper_layout.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("ScrollContent")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 4, 8, 8)
        layout.setSpacing(12)

        # 卡片 1：额度恢复自动续跑
        card1 = QFrame()
        card1.setObjectName("Card")
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(18, 16, 18, 16)
        c1.setSpacing(10)

        t1 = QLabel("额度不足恢复后 · 自动点击 Start / 恢复目标")
        t1.setObjectName("SectionTitle")
        c1.addWidget(t1)

        self.auto_resume_chk = QCheckBox("开启额度恢复自动续跑（检测到 usage_limited 后自动盯住重置时间并恢复）")
        self.auto_resume_chk.setStyleSheet("font-weight: 600;")
        c1.addWidget(self.auto_resume_chk)

        strat_row = QHBoxLayout()
        strat_row.addWidget(QLabel("自动恢复方式："))
        self.strategy_combo = QComboBox()
        self.strategy_combo.addItem("智能混合模式（推荐：自动点击桌面按钮 + 校准坐标 + 官方协议保底）", "hybrid")
        self.strategy_combo.addItem("仅模拟桌面按钮点击（不调用官方底层协议唤醒）", "ui_only")
        strat_row.addWidget(self.strategy_combo, 1)
        c1.addLayout(strat_row)

        self.calib_status_lbl = QLabel("按钮坐标保底：未校准（将优先通过 Windows 智能控件识别自动查找「恢复目标 / Start」按钮）")
        self.calib_status_lbl.setObjectName("SubtleText")
        self.calib_status_lbl.setWordWrap(True)
        c1.addWidget(self.calib_status_lbl)

        calib_row = QHBoxLayout()
        pick_btn = QPushButton("🎯 3 秒拾取 Start 按钮位置（保底校准）")
        pick_btn.clicked.connect(self._on_open_calibration)
        clear_calib_btn = QPushButton("清除校准")
        clear_calib_btn.clicked.connect(self._on_clear_calibration)
        wake_test_btn = QPushButton("🪟 测试唤醒 Codex 窗口")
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
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(18, 16, 18, 16)
        c2.setSpacing(10)

        t2 = QLabel("本机 Codex 环境自动识别（换电脑无需手动改代码）")
        t2.setObjectName("SectionTitle")
        c2.addWidget(t2)

        self.env_status_lbl = QLabel("正在检测本机 Codex 路径…")
        self.env_status_lbl.setWordWrap(True)
        c2.addWidget(self.env_status_lbl)

        path_form = QFormLayout()
        path_form.setSpacing(8)

        home_row = QHBoxLayout()
        self.codex_home_edit = QLineEdit()
        self.codex_home_edit.setPlaceholderText("留空则自动识别当前电脑的 ~/.codex 目录")
        browse_home_btn = QPushButton("浏览…")
        browse_home_btn.clicked.connect(self._on_browse_codex_home)
        home_row.addWidget(self.codex_home_edit, 1)
        home_row.addWidget(browse_home_btn)
        path_form.addRow("Codex 数据目录：", home_row)

        exe_row = QHBoxLayout()
        self.codex_exe_edit = QLineEdit()
        self.codex_exe_edit.setPlaceholderText("留空则自动识别 Microsoft Store 版 OpenAI Codex")
        browse_exe_btn = QPushButton("浏览…")
        browse_exe_btn.clicked.connect(self._on_browse_codex_exe)
        exe_row.addWidget(self.codex_exe_edit, 1)
        exe_row.addWidget(browse_exe_btn)
        path_form.addRow("codex.exe 路径：", exe_row)

        c2.addLayout(path_form)
        layout.addWidget(card2)

        # 卡片 3：常规后台运行设置
        card3 = QFrame()
        card3.setObjectName("Card")
        c3 = QVBoxLayout(card3)
        c3.setContentsMargins(18, 16, 18, 16)
        c3.setSpacing(10)

        t3 = QLabel("后台常驻与系统设置")
        t3.setObjectName("SectionTitle")
        c3.addWidget(t3)

        self.autostart_chk = QCheckBox("随 Windows 开机自动启动（静默最小化到系统托盘）")
        self.tray_close_chk = QCheckBox("点击右上角关闭按钮时最小化到右下角托盘（继续后台监测）")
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
        save_bar.setObjectName("Card")
        sb_layout = QHBoxLayout(save_bar)
        sb_layout.setContentsMargins(14, 10, 14, 10)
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
        layout.setContentsMargins(2, 10, 2, 2)
        layout.setSpacing(10)

        self.log_viewer = QPlainTextEdit()
        self.log_viewer.setObjectName("LogViewer")
        self.log_viewer.setReadOnly(True)
        self.log_viewer.setMaximumBlockCount(1000)
        layout.addWidget(self.log_viewer, 1)

        btn_row = QHBoxLayout()
        clear_btn = QPushButton("清空日志")
        clear_btn.clicked.connect(self.log_viewer.clear)

        open_cfg_btn = QPushButton("📂 打开配置文件夹")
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
        exe_flag = f"✅ {env.codex_exe}" if env.codex_exe else "⚠️ 未自动定位到 codex.exe（可手动浏览指定）"
        self.env_status_lbl.setText(
            f"电脑名称：{env.detected_machine_name}\n"
            f"数据目录：{env.codex_home}（{db_flag}）\n"
            f"客户端核心：{exe_flag}"
        )

    def _update_top_banner(self) -> None:
        enabled = self._config.monitoring_enabled
        has_human = any(g.pending_human_action is not None for g in self._goals)
        has_quota = any(g.status == GoalStatus.USAGE_LIMITED for g in self._goals)
        active_cnt = sum(1 for g in self._goals if g.status == GoalStatus.ACTIVE)

        if not enabled:
            self.status_dot.setStyleSheet("font-size: 24px; color: #9ca3af;")
            self.status_title_lbl.setText("后台守护已暂停")
            self.status_sub_lbl.setText("点击右侧「开启守护」恢复实时监测与自动续跑")
            self.toggle_btn.setText("▶ 开启守护")
            self._tray.set_state("paused", f"{APP_DISPLAY_NAME}（已暂停）", False)
        elif has_human:
            self.status_dot.setStyleSheet("font-size: 24px; color: #dc2626;")
            self.status_title_lbl.setText("有 Goal 需要您人工介入处理！")
            self.status_sub_lbl.setText("请查看下方红色卡片并回到 Codex 桌面端确认操作")
            self.toggle_btn.setText("⏸ 暂停守护")
            self._tray.set_state("alert", f"{APP_DISPLAY_NAME} · 有任务需人工操作！", True)
        elif has_quota:
            self.status_dot.setStyleSheet("font-size: 24px; color: #d97706;")
            self.status_title_lbl.setText("监测到额度不足暂停 · 等待自动续跑")
            self.status_sub_lbl.setText("已开启额度恢复倒计时，重置后将自动点击恢复按钮")
            self.toggle_btn.setText("⏸ 暂停守护")
            self._tray.set_state("quota", f"{APP_DISPLAY_NAME} · 等待额度恢复自动续跑", True)
        else:
            self.status_dot.setStyleSheet("font-size: 24px; color: #16a34a;")
            self.status_title_lbl.setText("正在后台守护 Codex Goal")
            self.status_sub_lbl.setText(
                f"共发现 {len(self._goals)} 个 Goal（其中 {active_cnt} 个运行中）· 邮件提醒：{'已开启' if self._config.email.enabled else '未开启'}"
            )
            self.toggle_btn.setText("⏸ 暂停守护")
            self._tray.set_state("active", f"{APP_DISPLAY_NAME} · 正常运行中", True)

    def _refresh_countdown_view(self) -> None:
        q = self._quota
        if q is None:
            self.quota_summary_lbl.setText("⏳ 正在读取 Codex 账号额度状态…")
            return
        if q.raw_error:
            self.quota_summary_lbl.setText(f"⚠️ 额度接口暂不可用（将按定时兜底重试）：{q.raw_error[:60]}")
            return
        parts = []
        if q.primary is not None:
            parts.append(f"5小时窗口已用 {q.primary.used_percent:.0f}%")
        if q.secondary is not None:
            parts.append(f"周窗口已用 {q.secondary.used_percent:.0f}%")
        summary = " · ".join(parts) if parts else "已连接"
        if not q.is_available_now and q.next_reset_unix:
            self.quota_summary_lbl.setText(f"🟠 额度已达上限（{summary}）· {_format_countdown(q.next_reset_unix)}")
        elif q.is_available_now:
            self.quota_summary_lbl.setText(f"🟢 账号额度充足（{summary}）")
        else:
            self.quota_summary_lbl.setText(f"🟠 当前账号受限（{summary}）")

        # 同步更新卡片里的倒计时标签（不重建卡片）
        for lbl in self.goals_container.findChildren(QLabel, "CountdownLabel"):
            if q.next_reset_unix:
                lbl.setText(f"⏳ 额度不足暂停中 · {_format_countdown(q.next_reset_unix)}，恢复后将自动点击继续")

    def _render_goal_cards(self) -> None:
        # 清空旧卡片
        while self.goals_layout.count() > 0:
            item = self.goals_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not self._goals:
            empty = QFrame()
            empty.setObjectName("Card")
            el = QVBoxLayout(empty)
            el.setContentsMargins(24, 36, 24, 36)
            lbl = QLabel("当前电脑的 Codex 中还没有检测到 Goal 任务")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("font-size: 15px; font-weight: 600; color: #374151;")
            sub = QLabel("当你在 OpenAI Codex 桌面客户端中开启一个 Goal 后，这里会自动出现实时监控卡片。")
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
            GoalStatus.PAUSED: ("#f3f4f6", "#4b5563"),
            GoalStatus.COMPLETE: ("#dbeafe", "#1d4ed8"),
            GoalStatus.UNKNOWN: ("#f3f4f6", "#4b5563"),
        }

        for g in self._goals:
            card = QFrame()
            card.setObjectName("Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 14, 16, 14)
            cl.setSpacing(8)

            top_row = QHBoxLayout()
            name_lbl = QLabel(g.display_name)
            name_lbl.setWordWrap(True)
            name_lbl.setStyleSheet("font-size: 15px; font-weight: 700; color: #111827;")
            top_row.addWidget(name_lbl, 1)

            bg_c, fg_c = badge_styles.get(g.status, ("#f3f4f6", "#4b5563"))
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
            obj_lbl.setStyleSheet("color: #4b5563; font-size: 12.5px;")
            cl.addWidget(obj_lbl)

            meta_text = (
                f"⏱ 已运行 {_format_duration(g.time_used_seconds)}   |   "
                f"🔢 Token：{g.tokens_used:,}"
                + (f" / {g.token_budget:,}" if g.token_budget else "")
                + (f"   |   📁 {g.cwd}" if g.cwd else "")
            )
            meta_lbl = QLabel(meta_text)
            meta_lbl.setObjectName("SubtleText")
            meta_lbl.setWordWrap(True)
            cl.addWidget(meta_lbl)

            if g.pending_human_action is not None:
                alert_box = QFrame()
                alert_box.setObjectName("AlertBox")
                al = QVBoxLayout(alert_box)
                al.setContentsMargins(12, 8, 12, 8)
                al_lbl = QLabel(f"🔴 {g.pending_human_action.title}：{g.pending_human_action.detail}")
                al_lbl.setWordWrap(True)
                al_lbl.setStyleSheet("color: #991b1b; font-weight: 600; font-size: 12.5px;")
                al.addWidget(al_lbl)
                cl.addWidget(alert_box)

            if g.status == GoalStatus.USAGE_LIMITED:
                qbox = QFrame()
                qbox.setObjectName("QuotaBox")
                ql = QVBoxLayout(qbox)
                ql.setContentsMargins(12, 8, 12, 8)
                cd_text = (
                    f"⏳ 额度不足暂停中 · {_format_countdown(self._quota.next_reset_unix)}，恢复后将自动点击继续"
                    if self._quota and self._quota.next_reset_unix
                    else "⏳ 额度不足暂停中，后台正在持续监测额度重置时间…"
                )
                cd_lbl = QLabel(cd_text)
                cd_lbl.setObjectName("CountdownLabel")
                cd_lbl.setWordWrap(True)
                cd_lbl.setStyleSheet("color: #92400e; font-weight: 600; font-size: 12.5px;")
                ql.addWidget(cd_lbl)
                cl.addWidget(qbox)

            if g.status in (GoalStatus.USAGE_LIMITED, GoalStatus.PAUSED, GoalStatus.BLOCKED):
                btn_row = QHBoxLayout()
                resume_btn = QPushButton("▶ 立即唤醒并点击 Start / 恢复继续")
                resume_btn.setObjectName("WarningBtn" if g.status == GoalStatus.USAGE_LIMITED else "PrimaryBtn")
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

    def _on_save_config(self) -> None:
        email_cfg, _ = self._collect_email_config_from_ui()
        self._config.email = email_cfg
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
            codex_exe=env.codex_exe,
            desktop_app_exe=env.desktop_app_exe,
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
        ok, msg = self._service.platform_adapter.wake_codex_window(env.codex_exe, env.desktop_app_exe)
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
