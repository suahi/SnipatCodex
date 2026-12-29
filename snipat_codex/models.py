"""核心数据模型定义。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Optional


class GoalStatus(str, Enum):
    """与 Codex goals_1.sqlite 中 thread_goals.status 严格对齐的状态枚举。"""

    ACTIVE = "active"
    PAUSED = "paused"
    BLOCKED = "blocked"
    USAGE_LIMITED = "usage_limited"
    BUDGET_LIMITED = "budget_limited"
    COMPLETE = "complete"
    UNKNOWN = "unknown"

    @classmethod
    def from_raw(cls, value: Optional[str]) -> "GoalStatus":
        if not value:
            return cls.UNKNOWN
        normalized = value.strip().lower()
        mapping = {
            "active": cls.ACTIVE,
            "paused": cls.PAUSED,
            "blocked": cls.BLOCKED,
            "usage_limited": cls.USAGE_LIMITED,
            "usagelimited": cls.USAGE_LIMITED,
            "budget_limited": cls.BUDGET_LIMITED,
            "budgetlimited": cls.BUDGET_LIMITED,
            "complete": cls.COMPLETE,
        }
        return mapping.get(normalized, cls.UNKNOWN)

    @property
    def label_zh(self) -> str:
        labels = {
            self.ACTIVE: "运行中",
            self.PAUSED: "已暂停",
            self.BLOCKED: "需人工处理",
            self.USAGE_LIMITED: "额度不足（等待恢复）",
            self.BUDGET_LIMITED: "已达 Token 预算上限",
            self.COMPLETE: "已完成",
            self.UNKNOWN: "未知状态",
        }
        return labels[self]


@dataclass
class PendingHumanAction:
    """描述一个检测到需要人工介入的具体步骤。"""

    reason_code: str  # goal_blocked / permission_approval / user_input / mcp_elicitation / strict_review
    title: str
    detail: str
    turn_id: str = ""
    item_id: str = ""
    detected_at: float = 0.0

    @property
    def fingerprint(self) -> str:
        anchor = self.item_id or self.turn_id or self.reason_code
        return f"{self.reason_code}:{anchor}"


@dataclass
class GoalSnapshot:
    """某个 Codex Goal 的实时聚合快照。"""

    thread_id: str
    goal_id: str
    objective: str
    status: GoalStatus
    token_budget: Optional[int] = None
    tokens_used: int = 0
    time_used_seconds: int = 0
    created_at_ms: int = 0
    updated_at_ms: int = 0
    thread_title: str = ""
    cwd: str = ""
    approval_mode: str = ""
    latest_turn_id: str = ""
    latest_turn_status: str = ""
    latest_turn_error: str = ""
    pending_human_action: Optional[PendingHumanAction] = None

    @property
    def display_name(self) -> str:
        raw = (self.thread_title or self.objective or self.thread_id).strip()
        first_line = raw.splitlines()[0].strip() if raw else self.thread_id
        # 过滤掉 Codex 附件前缀
        if first_line.startswith("# Files mentioned by the user:"):
            obj_line = self.objective.strip().splitlines()[0] if self.objective.strip() else self.thread_id
            first_line = obj_line
        return first_line[:60] + ("…" if len(first_line) > 60 else "")

    @property
    def objective_preview(self) -> str:
        text = " ".join(self.objective.split())
        return text[:180] + ("…" if len(text) > 180 else "")


@dataclass
class RateLimitWindow:
    """单个额度窗口（例如 5 小时窗口或周窗口）。"""

    used_percent: float
    window_minutes: int
    resets_at_unix: Optional[int] = None

    @property
    def remaining_percent(self) -> float:
        return max(0.0, 100.0 - self.used_percent)


@dataclass
class QuotaSnapshot:
    """账号额度实时快照。"""

    allowed: bool
    primary: Optional[RateLimitWindow] = None
    secondary: Optional[RateLimitWindow] = None
    plan_type: str = ""
    checked_at: float = 0.0
    raw_error: str = ""

    @property
    def next_reset_unix(self) -> Optional[int]:
        """返回最关键的阻塞窗口重置时间。"""
        candidates: list[int] = []
        for win in (self.primary, self.secondary):
            if win and win.resets_at_unix:
                if win.used_percent >= 99.0:
                    candidates.append(win.resets_at_unix)
        if candidates:
            return max(candidates)
        # 如果未满 100% 但被限流，取最早可用重置时间
        all_resets = [w.resets_at_unix for w in (self.primary, self.secondary) if w and w.resets_at_unix]
        return min(all_resets) if all_resets else None

    @property
    def is_available_now(self) -> bool:
        if not self.allowed:
            return False
        if self.primary and self.primary.used_percent >= 100.0:
            return False
        if self.secondary and self.secondary.used_percent >= 100.0:
            return False
        return True


@dataclass
class CodexEnvironment:
    """自动识别到的本机 Codex 环境路径。"""

    codex_home: str
    codex_exe: str
    desktop_app_exe: str
    goals_db_exists: bool
    detected_machine_name: str
    codex_exe_runnable: bool = False
    desktop_app_aumid: str = ""


@dataclass
class ResumeAttemptResult:
    """一次自动恢复/点击 Start 按钮的结果。"""

    success: bool
    method: str  # "uia_click" / "calibrated_click" / "protocol_fallback" / "failed"
    message: str


@dataclass
class EmailConfig:
    """SMTP 邮件提醒配置。"""

    enabled: bool = False
    provider: str = "qq"  # qq / 163 / 126 / gmail / outlook / qq_exmail / aliyun / custom
    smtp_host: str = "smtp.qq.com"
    smtp_port: int = 465
    use_ssl: bool = True
    use_starttls: bool = False
    sender_email: str = ""
    encrypted_password: str = ""  # DPAPI base64 密文
    recipient_email: str = ""
    notify_on_human_action: bool = True
    notify_on_quota_events: bool = False
    notify_on_complete: bool = False
    repeat_remind_minutes: int = 0  # 0 表示同一卡点只提醒一次


@dataclass
class ResumeConfig:
    """额度恢复自动续跑配置。"""

    auto_resume_enabled: bool = True
    strategy: str = "hybrid"  # hybrid (UIA + 坐标保底 + 协议兜底) / ui_only
    reset_buffer_seconds: int = 15
    fallback_retry_minutes: int = 5
    calibrated_rel_x: Optional[float] = None
    calibrated_rel_y: Optional[float] = None


@dataclass
class AppConfig:
    """应用总配置。"""

    monitoring_enabled: bool = True
    watch_mode: str = "selected"  # "selected" (仅守护手动勾选的会话，安全默认) / "all" (自动守护全部活跃会话)
    watched_thread_ids: list[str] = field(default_factory=list)
    hide_inactive_goals: bool = False
    poll_interval_seconds: int = 4
    human_debounce_seconds: int = 6
    minimize_to_tray_on_close: bool = True
    autostart_windows: bool = False
    custom_codex_home: str = ""
    custom_codex_exe: str = ""
    email: EmailConfig = field(default_factory=EmailConfig)
    resume: ResumeConfig = field(default_factory=ResumeConfig)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        email_data = data.get("email") or {}
        resume_data = data.get("resume") or {}
        email_fields = {k: v for k, v in email_data.items() if k in EmailConfig.__dataclass_fields__}
        resume_fields = {k: v for k, v in resume_data.items() if k in ResumeConfig.__dataclass_fields__}
        top_fields = {
            k: v
            for k, v in data.items()
            if k in cls.__dataclass_fields__ and k not in ("email", "resume")
        }
        return cls(
            **top_fields,
            email=EmailConfig(**email_fields),
            resume=ResumeConfig(**resume_fields),
        )
