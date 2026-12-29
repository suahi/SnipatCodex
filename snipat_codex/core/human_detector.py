"""需人工介入步骤的防抖识别与防重复提醒状态机。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from snipat_codex.models import GoalSnapshot, GoalStatus, PendingHumanAction


@dataclass
class AlertTrigger:
    """触发邮件提醒的结构化事件。"""

    event_kind: str  # "human_action" / "quota_limited" / "quota_resumed" / "goal_complete"
    goal: GoalSnapshot
    title: str
    detail: str
    fingerprint: str


class HumanActionDetector:
    """跟踪 Goal 状态变化，识别需要人工操作的步骤并防重、防抖。"""

    def __init__(self, debounce_seconds: float = 6.0, repeat_remind_minutes: int = 0) -> None:
        self.debounce_seconds = max(0.0, float(debounce_seconds))
        self.repeat_remind_minutes = max(0, int(repeat_remind_minutes))
        # (thread_id, fingerprint) -> first_seen_ts
        self._first_seen: dict[tuple[str, str], float] = {}
        # (thread_id, fingerprint) -> last_notified_ts
        self._notified: dict[tuple[str, str], float] = {}
        # thread_id -> previous GoalStatus
        self._prev_status: dict[str, GoalStatus] = {}
        self._initialized = False

    def update_settings(self, debounce_seconds: float, repeat_remind_minutes: int) -> None:
        self.debounce_seconds = max(0.0, float(debounce_seconds))
        self.repeat_remind_minutes = max(0, int(repeat_remind_minutes))

    def evaluate(
        self,
        goals: list[GoalSnapshot],
        *,
        notify_human: bool = True,
        notify_quota: bool = False,
        notify_complete: bool = False,
        now: Optional[float] = None,
    ) -> list[AlertTrigger]:
        ts = time.time() if now is None else now
        triggers: list[AlertTrigger] = []
        active_human_keys: set[tuple[str, str]] = set()

        for goal in goals:
            prev = self._prev_status.get(goal.thread_id)
            self._prev_status[goal.thread_id] = goal.status

            # 1. 检测需人工操作事件（始终评估，即使启动时已处于 blocked 也会防抖后提醒一次）
            if notify_human and goal.pending_human_action is not None:
                action: PendingHumanAction = goal.pending_human_action
                key = (goal.thread_id, action.fingerprint)
                active_human_keys.add(key)

                # goal_blocked 属于明确终态，立即触发；权限审批/提问等瞬态增加防抖避免误报
                effective_debounce = 0.0 if action.reason_code == "goal_blocked" else self.debounce_seconds
                first_seen = self._first_seen.setdefault(key, ts)

                if ts - first_seen >= effective_debounce:
                    last_sent = self._notified.get(key)
                    should_send = False
                    if last_sent is None:
                        should_send = True
                    elif self.repeat_remind_minutes > 0 and (ts - last_sent) >= self.repeat_remind_minutes * 60:
                        should_send = True

                    if should_send:
                        self._notified[key] = ts
                        triggers.append(
                            AlertTrigger(
                                event_kind="human_action",
                                goal=goal,
                                title=action.title,
                                detail=action.detail,
                                fingerprint=action.fingerprint,
                            )
                        )

            # 以下为状态跃迁事件（首次扫描仅建立基线，避免对历史旧任务误发邮件）
            if not self._initialized or prev is None or prev == goal.status:
                continue

            # 2. 可选：额度不足暂停通知
            if notify_quota and goal.status == GoalStatus.USAGE_LIMITED:
                fp = f"usage_limited:{goal.updated_at_ms}"
                key = (goal.thread_id, fp)
                if key not in self._notified:
                    self._notified[key] = ts
                    triggers.append(
                        AlertTrigger(
                            event_kind="quota_limited",
                            goal=goal,
                            title="Codex 额度不足已暂停（等待自动恢复）",
                            detail="已监测到该 Goal 因额度不足暂停，程序正在后台监听额度重置时间，恢复后将自动点击继续。",
                            fingerprint=fp,
                        )
                    )

            # 3. 可选：任务完成通知
            if notify_complete and goal.status == GoalStatus.COMPLETE:
                fp = f"complete:{goal.updated_at_ms}"
                key = (goal.thread_id, fp)
                if key not in self._notified:
                    self._notified[key] = ts
                    triggers.append(
                        AlertTrigger(
                            event_kind="goal_complete",
                            goal=goal,
                            title="Codex Goal 任务已完成",
                            detail="恭喜！该 Goal 状态已变为 complete，请回到 Codex 查看最终产出。",
                            fingerprint=fp,
                        )
                    )

        # 清理已经解除的人工卡点防抖记录（以便将来同类新步骤能重新触发）
        for stale_key in list(self._first_seen.keys()):
            if stale_key not in active_human_keys:
                self._first_seen.pop(stale_key, None)

        self._initialized = True
        return triggers
