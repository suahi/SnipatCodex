"""后台守护协调器：整合 Goal 监控、按会话白名单过滤、人工操作邮件告警、额度重置倒计时与三重自动恢复。"""

from __future__ import annotations

import socket
import time
from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QObject, QThread, Signal

from snipat_codex.config_manager import discover_environment
from snipat_codex.core.codex_db import CodexDatabaseReader
from snipat_codex.core.codex_rpc import CodexRpcClient
from snipat_codex.core.email_notifier import EmailNotifier
from snipat_codex.core.human_detector import HumanActionDetector
from snipat_codex.models import (
    AppConfig,
    CodexEnvironment,
    GoalSnapshot,
    GoalStatus,
    QuotaSnapshot,
    ResumeAttemptResult,
)
from snipat_codex.platform_adapters import get_platform_adapter
from snipat_codex.platform_adapters.base import PlatformAdapter


def filter_watched_goals(goals: list[GoalSnapshot], config: AppConfig) -> list[GoalSnapshot]:
    """根据用户设置的守护范围筛选允许监测与自动续跑的 Goal。

    - watch_mode == 'selected'（安全默认）：仅处理用户明确勾选在 watched_thread_ids 里的会话，
      未勾选会话彻底忽略（既不发邮件提醒，也绝不主动点击或恢复）。
    - watch_mode == 'all'：监测全部会话（但手动暂停 paused 会话依然绝不会被自动启动）。
    """
    if config.watch_mode == "all":
        return list(goals)
    watched_set = set(config.watched_thread_ids or [])
    if not watched_set:
        return []
    return [g for g in goals if g.thread_id in watched_set]


class QuotaResumeCoordinator:
    """纯逻辑层：处理 usage_limited 额度核验、本地只读兜底、倒计时与三重自动续跑状态机。"""

    def __init__(
        self,
        *,
        db_reader: CodexDatabaseReader,
        rpc_client: CodexRpcClient,
        platform_adapter: PlatformAdapter,
        codex_exe_runnable: bool = True,
        verify_wait_seconds: float = 4.5,
        retry_cooldown_seconds: float = 90.0,
        quota_poll_interval_seconds: float = 60.0,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.db_reader = db_reader
        self.rpc_client = rpc_client
        self.platform_adapter = platform_adapter
        self.codex_exe_runnable = codex_exe_runnable
        self.verify_wait_seconds = verify_wait_seconds
        self.retry_cooldown_seconds = retry_cooldown_seconds
        self.quota_poll_interval_seconds = quota_poll_interval_seconds
        self._log = log_fn or (lambda _msg: None)

        self.latest_quota: Optional[QuotaSnapshot] = None
        self._last_quota_fetch_ts: float = 0.0
        self._last_resume_attempt_ts: dict[str, float] = {}
        self._known_reset_unix: Optional[int] = None

    def refresh_quota_if_needed(
        self,
        *,
        force: bool = False,
        now: Optional[float] = None,
        buffer_seconds: int = 15,
    ) -> Optional[QuotaSnapshot]:
        ts = time.time() if now is None else now
        passed_reset = (
            self._known_reset_unix is not None
            and ts >= (self._known_reset_unix + buffer_seconds)
            and self._last_quota_fetch_ts < (self._known_reset_unix + buffer_seconds)
        )
        if not force and not passed_reset and (ts - self._last_quota_fetch_ts) < self.quota_poll_interval_seconds:
            return self.latest_quota

        quota: Optional[QuotaSnapshot] = None
        if self.codex_exe_runnable:
            quota = self.rpc_client.read_rate_limits()

        # 若 codex.exe 受 WindowsApps 权限限制不可执行或返回错误，无缝降级为纯本地日志只读解析
        if quota is None or quota.raw_error:
            local_fallback = (
                self.db_reader.read_local_quota_fallback()
                if hasattr(self.db_reader, "read_local_quota_fallback")
                else None
            )
            if local_fallback is not None:
                quota = local_fallback
            elif not self.codex_exe_runnable:
                quota = QuotaSnapshot(
                    allowed=True,
                    plan_type="local-readonly",
                    checked_at=ts,
                )

        self._last_quota_fetch_ts = ts
        if quota is not None:
            self.latest_quota = quota
            if quota.next_reset_unix:
                self._known_reset_unix = quota.next_reset_unix
        return self.latest_quota

    def execute_resume_now(
        self,
        goal: GoalSnapshot,
        *,
        config: AppConfig,
        env: CodexEnvironment,
    ) -> ResumeAttemptResult:
        """执行三重自动续跑（1. UIA 点击 -> 2. 校准坐标点击 -> 3. 官方协议保底）并核验结果。"""
        calibrated = None
        if config.resume.calibrated_rel_x is not None and config.resume.calibrated_rel_y is not None:
            calibrated = (config.resume.calibrated_rel_x, config.resume.calibrated_rel_y)

        self._log(f"开始为已勾选的 Goal「{goal.display_name}」执行自动点击 Start / 恢复目标…")
        ui_result = self.platform_adapter.click_goal_start_button(
            codex_exe=env.codex_exe if env.codex_exe_runnable else "",
            desktop_app_exe=env.desktop_app_exe,
            desktop_app_aumid=env.desktop_app_aumid,
            calibrated_rel_pos=calibrated,
        )

        if ui_result.success:
            self._log(f"桌面操作完成：{ui_result.message}，正在等待 {self.verify_wait_seconds:.1f} 秒核验状态…")
            if self.verify_wait_seconds > 0:
                time.sleep(self.verify_wait_seconds)
            refreshed = self.db_reader.read_goal_by_thread(goal.thread_id)
            if refreshed is not None and refreshed.status == GoalStatus.ACTIVE:
                self._log(f"✅ 已确认 Goal「{goal.display_name}」恢复为运行中（active）！")
                return ui_result
            self._log(
                f"点击后 Goal 状态仍为 {refreshed.status.value if refreshed else '未知'}，"
                f"{'准备尝试官方协议兜底唤醒…' if (config.resume.strategy == 'hybrid' and env.codex_exe_runnable) else '等待下次重试。'}"
            )
        else:
            self._log(f"桌面按钮点击未命中：{ui_result.message}")

        if config.resume.strategy != "hybrid":
            return ResumeAttemptResult(
                success=False,
                method="failed",
                message=ui_result.message or "界面点击未使 Goal 恢复为 active",
            )

        if not env.codex_exe_runnable:
            return ResumeAttemptResult(
                success=False,
                method="failed",
                message=(
                    f"{ui_result.message}；且本机 codex.exe 位于受限目录无法调用协议兜底，"
                    "建议在「自动续跑与设置」做一次「3 秒拾取 Start 按钮位置」坐标校准。"
                ),
            )

        # 第 3 级：官方协议保底唤醒
        proto_ok, proto_msg = self.rpc_client.resume_goal_via_protocol(goal.thread_id)
        if proto_ok:
            if self.verify_wait_seconds > 0:
                time.sleep(min(2.0, self.verify_wait_seconds))
            refreshed = self.db_reader.read_goal_by_thread(goal.thread_id)
            if refreshed is None or refreshed.status == GoalStatus.ACTIVE:
                self._log(f"✅ 协议兜底成功：{proto_msg}")
                return ResumeAttemptResult(success=True, method="protocol_fallback", message=proto_msg)
        self._log(f"❌ 协议兜底未成功：{proto_msg}")
        return ResumeAttemptResult(success=False, method="failed", message=proto_msg)

    def check_and_resume_usage_limited(
        self,
        goals: list[GoalSnapshot],
        *,
        config: AppConfig,
        env: CodexEnvironment,
        now: Optional[float] = None,
    ) -> list[tuple[GoalSnapshot, ResumeAttemptResult]]:
        """仅对已加入守护名单且状态为 usage_limited 的 Goal 在额度恢复后自动续跑。

        注意：手动暂停（paused）的历史会话绝对不会被自动启动！
        """
        ts = time.time() if now is None else now
        watched_goals = filter_watched_goals(goals, config)
        limited_goals = [g for g in watched_goals if g.status == GoalStatus.USAGE_LIMITED]
        if not limited_goals or not config.resume.auto_resume_enabled:
            return []

        buffer_sec = max(0, int(config.resume.reset_buffer_seconds))
        quota = self.refresh_quota_if_needed(now=ts, buffer_seconds=buffer_sec)

        results: list[tuple[GoalSnapshot, ResumeAttemptResult]] = []
        for goal in limited_goals:
            last_try = self._last_resume_attempt_ts.get(goal.thread_id, 0.0)
            if (ts - last_try) < self.retry_cooldown_seconds:
                continue

            should_resume = False
            if quota is not None and not quota.raw_error:
                if quota.is_available_now:
                    should_resume = True
                elif quota.next_reset_unix is not None and ts >= (quota.next_reset_unix + buffer_sec):
                    quota = self.refresh_quota_if_needed(force=True, now=ts, buffer_seconds=buffer_sec)
                    if quota is not None and quota.is_available_now:
                        should_resume = True
            else:
                fallback_gap = max(60.0, float(config.resume.fallback_retry_minutes) * 60.0)
                if (ts - last_try) >= fallback_gap:
                    should_resume = True

            if should_resume:
                self._last_resume_attempt_ts[goal.thread_id] = ts
                res = self.execute_resume_now(goal, config=config, env=env)
                results.append((goal, res))

        return results


class GuardianService(QObject):
    """运行在后台 QThread 的长期守护服务，通过 Qt Signal 安全更新界面。"""

    goals_updated = Signal(list)
    quota_updated = Signal(object)
    env_updated = Signal(object)
    log_message = Signal(str)
    tray_notify = Signal(str, str, str)
    manual_resume_finished = Signal(str, bool, str)

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self._config = config
        self._running = False
        self._force_poll = False
        self._manual_resume_queue: list[str] = []
        self._env = discover_environment(config.custom_codex_home, config.custom_codex_exe)
        self._db_reader = CodexDatabaseReader(self._env.codex_home)
        self._rpc = CodexRpcClient(self._env.codex_exe)
        self._adapter: PlatformAdapter = get_platform_adapter()
        self._notifier = EmailNotifier()
        self._detector = HumanActionDetector(
            debounce_seconds=config.human_debounce_seconds,
            repeat_remind_minutes=config.email.repeat_remind_minutes,
        )
        self._resumer = QuotaResumeCoordinator(
            db_reader=self._db_reader,
            rpc_client=self._rpc,
            platform_adapter=self._adapter,
            codex_exe_runnable=self._env.codex_exe_runnable,
            log_fn=self._emit_log,
        )
        self._thread: Optional[QThread] = None

    @property
    def environment(self) -> CodexEnvironment:
        return self._env

    @property
    def platform_adapter(self) -> PlatformAdapter:
        return self._adapter

    def _emit_log(self, text: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_message.emit(f"[{ts}] {text}")

    def update_config(self, config: AppConfig) -> None:
        self._config = config
        self._env = discover_environment(config.custom_codex_home, config.custom_codex_exe)
        self._db_reader = CodexDatabaseReader(self._env.codex_home)
        self._rpc = CodexRpcClient(self._env.codex_exe)
        self._resumer.db_reader = self._db_reader
        self._resumer.rpc_client = self._rpc
        self._resumer.codex_exe_runnable = self._env.codex_exe_runnable
        self._detector.update_settings(
            debounce_seconds=config.human_debounce_seconds,
            repeat_remind_minutes=config.email.repeat_remind_minutes,
        )
        self.env_updated.emit(self._env)
        self._force_poll = True

    def request_immediate_refresh(self) -> None:
        self._force_poll = True

    def request_manual_resume(self, thread_id: str) -> None:
        self._manual_resume_queue.append(thread_id)
        self._force_poll = True

    def start(self) -> None:
        if self._thread is not None and self._thread.isRunning():
            return
        self._running = True
        self._thread = QThread()
        self.moveToThread(self._thread)
        self._thread.started.connect(self._loop)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait(3000)
            self._thread = None

    def _loop(self) -> None:
        mode_desc = "官方接口模式" if self._env.codex_exe_runnable else "本地只读兼容模式（已绕过 WindowsApps 权限限制）"
        self._emit_log(
            f"守护引擎已启动（电脑：{self._env.detected_machine_name}，模式：{mode_desc}，数据目录：{self._env.codex_home}）"
        )
        self.env_updated.emit(self._env)
        last_quota_bg_ts = 0.0
        last_poll_ts = 0.0

        while self._running:
            now = time.time()
            poll_interval = max(2, int(self._config.poll_interval_seconds))

            while self._manual_resume_queue:
                tid = self._manual_resume_queue.pop(0)
                goal = self._db_reader.read_goal_by_thread(tid)
                if goal is None:
                    self.manual_resume_finished.emit(tid, False, "未在数据库中找到该 Goal 记录")
                else:
                    res = self._resumer.execute_resume_now(goal, config=self._config, env=self._env)
                    self.manual_resume_finished.emit(tid, res.success, res.message)
                self._force_poll = True

            if self._force_poll or (now - last_poll_ts) >= poll_interval:
                self._force_poll = False
                last_poll_ts = now
                try:
                    goals = self._db_reader.read_all_goals()
                    self.goals_updated.emit(goals)

                    watched = filter_watched_goals(goals, self._config)
                    has_limited = any(g.status == GoalStatus.USAGE_LIMITED for g in watched)
                    if (now - last_quota_bg_ts) >= 90.0 or (has_limited and self._resumer.latest_quota is None):
                        quota = self._resumer.refresh_quota_if_needed(
                            force=(self._resumer.latest_quota is None),
                            now=now,
                            buffer_seconds=self._config.resume.reset_buffer_seconds,
                        )
                        last_quota_bg_ts = now
                        self.quota_updated.emit(quota)

                    if self._config.monitoring_enabled:
                        self._handle_monitoring_cycle(goals, now)
                except Exception as exc:
                    self._emit_log(f"轮询监测时遇到异常：{exc}")

            time.sleep(0.35)

    def _handle_monitoring_cycle(self, goals: list[GoalSnapshot], now: float) -> None:
        # 严格只对用户勾选（或全量模式）的会话执行人工介入告警和自动续跑
        watched_goals = filter_watched_goals(goals, self._config)

        triggers = self._detector.evaluate(
            watched_goals,
            notify_human=self._config.email.notify_on_human_action,
            notify_quota=self._config.email.notify_on_quota_events,
            notify_complete=self._config.email.notify_on_complete,
            now=now,
        )
        for trig in triggers:
            level = "alert" if trig.event_kind == "human_action" else "info"
            self._emit_log(f"🔔 触发提醒 [{trig.title}]：{trig.goal.display_name} — {trig.detail}")
            self.tray_notify.emit(trig.title, f"{trig.goal.display_name}\n{trig.detail[:90]}", level)

            if self._config.email.enabled:
                ok, msg = self._notifier.send_goal_alert(
                    self._config.email,
                    event_kind=trig.event_kind,
                    title=trig.title,
                    detail=trig.detail,
                    goal=trig.goal,
                    machine_name=self._env.detected_machine_name or socket.gethostname(),
                )
                if ok:
                    self._emit_log(f"📧 {msg}")
                else:
                    self._emit_log(f"⚠️ 提醒邮件发送失败：{msg}")
            else:
                self._emit_log("提示：邮件提醒开关尚未开启，已在系统托盘弹窗提醒（如需发邮件请在「邮箱提醒」页开启）。")

        resume_events = self._resumer.check_and_resume_usage_limited(
            goals,
            config=self._config,
            env=self._env,
            now=now,
        )
        if self._resumer.latest_quota is not None:
            self.quota_updated.emit(self._resumer.latest_quota)

        for goal, res in resume_events:
            if res.success:
                self.tray_notify.emit(
                    "额度恢复 · 已自动继续 Goal",
                    f"「{goal.display_name}」已自动恢复运行（{res.method}）",
                    "info",
                )
                if self._config.email.enabled and self._config.email.notify_on_quota_events:
                    ok, msg = self._notifier.send_goal_alert(
                        self._config.email,
                        event_kind="quota_resumed",
                        title="额度已恢复，Goal 已自动继续运行",
                        detail=res.message,
                        goal=goal,
                        machine_name=self._env.detected_machine_name,
                    )
                    self._emit_log(f"📧 续跑通知邮件：{'成功' if ok else msg}")
            else:
                self.tray_notify.emit(
                    "自动恢复 Goal 暂未成功",
                    f"「{goal.display_name}」将在冷却后重试：{res.message[:80]}",
                    "warn",
                )
