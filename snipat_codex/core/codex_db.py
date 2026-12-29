"""WAL 安全的 Codex 只读 SQLite 数据监测器。

仅以 URI 只读模式打开 goals_1.sqlite / state_5.sqlite / thread_history_1.sqlite / sqlite/codex.db，
用完即关，绝不与运行中的 Codex 产生锁冲突。
"""

from __future__ import annotations

import glob
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from snipat_codex.models import GoalSnapshot, GoalStatus, PendingHumanAction, QuotaSnapshot, RateLimitWindow


def _open_readonly(db_path: Path) -> Optional[sqlite3.Connection]:
    if not db_path.exists():
        return None
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=2.0)


def _extract_pending_human_from_items(
    items: list[tuple[str, str, str, Optional[int]]],
    turn_id: str,
) -> Optional[PendingHumanAction]:
    """检查最新 Turn 的末尾条目，识别未完成的权限审批或提问/表单请求。"""
    # items 顺序为 rollout_ordinal DESC（最新在前）
    for item_id, item_type, item_json_str, completed_at_ms in items:
        try:
            payload: dict[str, Any] = json.loads(item_json_str) if item_json_str else {}
        except Exception:
            payload = {}

        itype = (item_type or payload.get("type") or "").strip()

        # 1. 权限 / 命令 / 文件审批请求
        if itype in ("permissionRequest", "commandApprovalRequest", "fileApprovalRequest"):
            if completed_at_ms is not None or payload.get("completed") is True:
                continue
            status = str(payload.get("status", "")).lower()
            if status in ("completed", "approved", "denied", "declined", "cancelled", "canceled"):
                continue
            cmd = payload.get("command") or payload.get("reason") or payload.get("description") or ""
            detail = f"Codex 正在等待你确认权限或命令执行：{str(cmd)[:240]}" if cmd else "Codex 正在等待你的权限审批确认。"
            return PendingHumanAction(
                reason_code="permission_approval",
                title="等待权限/命令审批",
                detail=detail,
                turn_id=turn_id,
                item_id=item_id,
                detected_at=time.time(),
            )

        # 2. Codex 发起提问等待用户输入
        if itype in ("userInputResponse", "requestUserInput"):
            if completed_at_ms is not None or payload.get("completed") is True:
                continue
            questions = payload.get("questions") or []
            q_preview = ""
            if isinstance(questions, list) and questions:
                first_q = questions[0]
                if isinstance(first_q, dict):
                    q_preview = str(first_q.get("question") or first_q.get("header") or "")
                else:
                    q_preview = str(first_q)
            detail = f"Codex 向你提出了问题：{q_preview[:240]}" if q_preview else "Codex 正在等待你回复问题后继续。"
            return PendingHumanAction(
                reason_code="user_input",
                title="Codex 正在等待你的回复",
                detail=detail,
                turn_id=turn_id,
                item_id=item_id,
                detected_at=time.time(),
            )

        # 3. MCP 工具表单/授权询问 (Elicitation)
        if itype == "mcpServerElicitation":
            if completed_at_ms is not None or payload.get("completed") is True:
                continue
            msg = payload.get("message") or payload.get("serverName") or ""
            detail = f"外部工具需要你填写信息或确认授权：{str(msg)[:240]}" if msg else "MCP 外部工具正在等待你人工交互。"
            return PendingHumanAction(
                reason_code="mcp_elicitation",
                title="等待外部工具人工授权/填写",
                detail=detail,
                turn_id=turn_id,
                item_id=item_id,
                detected_at=time.time(),
            )

        # 4. 严格安全复核提示
        if itype in ("strictReviewNotice", "autoReviewInterruptionWarning"):
            if completed_at_ms is not None:
                continue
            msg = payload.get("message") or payload.get("reason") or ""
            detail = f"自动安全审查触发人工复核：{str(msg)[:240]}" if msg else "自动安全审查暂停了任务，需要你人工确认。"
            return PendingHumanAction(
                reason_code="strict_review",
                title="触发人工安全复核",
                detail=detail,
                turn_id=turn_id,
                item_id=item_id,
                detected_at=time.time(),
            )

        # 5. 命令处于等待审批子状态
        if itype == "commandExecution":
            status = str(payload.get("status", "")).lower()
            if status in ("awaitingapproval", "awaiting_approval", "pending_approval", "requires_approval"):
                cmd = str(payload.get("command") or "")
                return PendingHumanAction(
                    reason_code="permission_approval",
                    title="等待命令执行审批",
                    detail=f"待批准命令：{cmd[:240]}" if cmd else "有一条终端命令正在等待你批准执行。",
                    turn_id=turn_id,
                    item_id=item_id,
                    detected_at=time.time(),
                )

    return None


def _extract_last_agent_message_snippet(
    conn_hist: sqlite3.Connection,
    thread_id: str,
    turn_id: str,
) -> str:
    """当 Goal 为 blocked 时，读取最近一条 Agent 回复摘要以便写入提醒邮件。"""
    try:
        row = conn_hist.execute(
            """
            SELECT item_json FROM thread_items
            WHERE thread_id = ? AND turn_id = ? AND item_type = 'agentMessage'
            ORDER BY rollout_ordinal DESC LIMIT 1
            """,
            (thread_id, turn_id),
        ).fetchone()
        if row and row[0]:
            payload = json.loads(row[0])
            text = str(payload.get("text") or "").strip()
            if text:
                return text[:300] + ("…" if len(text) > 300 else "")
    except Exception:
        pass
    return ""


class CodexDatabaseReader:
    """只读读取 Codex 本地 SQLite 状态库。"""

    def __init__(self, codex_home: str | Path) -> None:
        self.codex_home = Path(codex_home)

    def _read_thread_metadata(self, thread_ids: list[str]) -> dict[str, dict[str, str]]:
        result: dict[str, dict[str, str]] = {}
        if not thread_ids:
            return result

        placeholders = ",".join("?" for _ in thread_ids)

        # 1. 从 state_5.sqlite 读取 cwd / title / approval_mode
        state_db = self.codex_home / "state_5.sqlite"
        try:
            conn = _open_readonly(state_db)
            if conn is not None:
                with closing(conn):
                    rows = conn.execute(
                        f"""
                        SELECT id, title, cwd, approval_mode, name
                        FROM threads
                        WHERE id IN ({placeholders})
                        """,
                        thread_ids,
                    ).fetchall()
                    for tid, title, cwd, approval_mode, name in rows:
                        clean_cwd = str(cwd or "")
                        if clean_cwd.startswith("\\\\?\\"):
                            clean_cwd = clean_cwd[4:]
                        result[tid] = {
                            "title": str(name or title or ""),
                            "cwd": clean_cwd,
                            "approval_mode": str(approval_mode or ""),
                        }
        except Exception:
            pass

        # 2. 从 sqlite/codex.db 补充更友好的 display_title
        catalog_db = self.codex_home / "sqlite" / "codex.db"
        try:
            conn = _open_readonly(catalog_db)
            if conn is not None:
                with closing(conn):
                    rows = conn.execute(
                        f"""
                        SELECT thread_id, display_title, cwd
                        FROM local_thread_catalog
                        WHERE thread_id IN ({placeholders})
                        """,
                        thread_ids,
                    ).fetchall()
                    for tid, display_title, cwd in rows:
                        entry = result.setdefault(tid, {"title": "", "cwd": "", "approval_mode": ""})
                        if display_title:
                            entry["title"] = str(display_title)
                        if cwd and not entry["cwd"]:
                            clean_cwd = str(cwd)
                            if clean_cwd.startswith("\\\\?\\"):
                                clean_cwd = clean_cwd[4:]
                            entry["cwd"] = clean_cwd
        except Exception:
            pass

        return result

    def _enrich_with_history(self, goals: list[GoalSnapshot]) -> None:
        if not goals:
            return
        hist_db = self.codex_home / "thread_history_1.sqlite"
        try:
            conn = _open_readonly(hist_db)
            if conn is None:
                return
            try:
                for g in goals:
                    turn_row = conn.execute(
                        """
                        SELECT turn_id, status, error_json
                        FROM thread_turns
                        WHERE thread_id = ?
                        ORDER BY rollout_ordinal DESC
                        LIMIT 1
                        """,
                        (g.thread_id,),
                    ).fetchone()
                    if not turn_row:
                        continue
                    turn_id, turn_status, error_json = turn_row
                    g.latest_turn_id = str(turn_id or "")
                    g.latest_turn_status = str(turn_status or "")
                    g.latest_turn_error = str(error_json or "")

                    # 仅对进行中或受阻的 Goal 检查最新 Turn 的待办人工项
                    if g.status in (GoalStatus.ACTIVE, GoalStatus.BLOCKED):
                        item_rows = conn.execute(
                            """
                            SELECT item_id, item_type, item_json, completed_at_ms
                            FROM thread_items
                            WHERE thread_id = ? AND turn_id = ?
                            ORDER BY rollout_ordinal DESC
                            LIMIT 12
                            """,
                            (g.thread_id, g.latest_turn_id),
                        ).fetchall()
                        pending = _extract_pending_human_from_items(item_rows, g.latest_turn_id)
                        if pending is not None:
                            g.pending_human_action = pending
                        elif g.status == GoalStatus.BLOCKED:
                            snippet = _extract_last_agent_message_snippet(conn, g.thread_id, g.latest_turn_id)
                            detail = (
                                f"Goal 状态已变为 blocked（受阻），最近一条说明：{snippet}"
                                if snippet
                                else "Goal 状态已变为 blocked（受阻），需要你回到 Codex 查看并处理。"
                            )
                            g.pending_human_action = PendingHumanAction(
                                reason_code="goal_blocked",
                                title="Goal 受阻，需要人工介入",
                                detail=detail,
                                turn_id=g.latest_turn_id,
                                item_id=f"blocked_{g.updated_at_ms}",
                                detected_at=time.time(),
                            )
            finally:
                conn.close()
        except Exception:
            pass

    def read_all_goals(self) -> list[GoalSnapshot]:
        """读取所有 thread_goals 并聚合会话标题、路径与待处理人工步骤。"""
        goals_db = self.codex_home / "goals_1.sqlite"
        conn = _open_readonly(goals_db)
        if conn is None:
            return []

        goals: list[GoalSnapshot] = []
        try:
            rows = conn.execute(
                """
                SELECT thread_id, goal_id, objective, status,
                       token_budget, tokens_used, time_used_seconds,
                       created_at_ms, updated_at_ms
                FROM thread_goals
                ORDER BY updated_at_ms DESC
                """
            ).fetchall()
            for row in rows:
                (
                    thread_id,
                    goal_id,
                    objective,
                    status_raw,
                    token_budget,
                    tokens_used,
                    time_used_seconds,
                    created_at_ms,
                    updated_at_ms,
                ) = row
                status = GoalStatus.from_raw(status_raw)
                g = GoalSnapshot(
                    thread_id=str(thread_id),
                    goal_id=str(goal_id),
                    objective=str(objective or ""),
                    status=status,
                    token_budget=int(token_budget) if token_budget is not None else None,
                    tokens_used=int(tokens_used or 0),
                    time_used_seconds=int(time_used_seconds or 0),
                    created_at_ms=int(created_at_ms or 0),
                    updated_at_ms=int(updated_at_ms or 0),
                )
                if status == GoalStatus.BLOCKED:
                    g.pending_human_action = PendingHumanAction(
                        reason_code="goal_blocked",
                        title="Goal 受阻，需要人工介入",
                        detail="Goal 状态已变为 blocked（受阻），需要你回到 Codex 查看并操作。",
                        item_id=f"blocked_{g.updated_at_ms}",
                        detected_at=time.time(),
                    )
                goals.append(g)
        finally:
            conn.close()

        meta = self._read_thread_metadata([g.thread_id for g in goals])
        for g in goals:
            info = meta.get(g.thread_id)
            if info:
                g.thread_title = info["title"]
                g.cwd = info["cwd"]
                g.approval_mode = info["approval_mode"]

        self._enrich_with_history(goals)
        return goals

    def read_goal_by_thread(self, thread_id: str) -> Optional[GoalSnapshot]:
        for g in self.read_all_goals():
            if g.thread_id == thread_id:
                return g
        return None

    def read_local_quota_fallback(self) -> Optional[QuotaSnapshot]:
        """纯本地只读额度兜底（无需运行 codex.exe，彻底规避 WindowsApps WinError 5）。

        1. 读取 ~/.codex/sessions/**/*.jsonl 最新 token_count.rate_limits；
        2. 若最新会话出现 usageLimitExceeded，结合 error_json 的提示时间补齐 resets_at。
        """
        best_snap: Optional[QuotaSnapshot] = None
        sessions_dir = self.codex_home / "sessions"
        if sessions_dir.exists():
            try:
                files = sorted(
                    glob.glob(str(sessions_dir / "**" / "*.jsonl"), recursive=True),
                    key=lambda p: Path(p).stat().st_mtime,
                    reverse=True,
                )
                for fp in files[:8]:
                    try:
                        with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                            lines = f.readlines()[-250:]
                        for line in reversed(lines):
                            if '"rate_limits"' not in line:
                                continue
                            obj = json.loads(line)
                            rl = (obj.get("payload") or {}).get("rate_limits")
                            if not isinstance(rl, dict):
                                continue
                            primary_raw = rl.get("primary")
                            secondary_raw = rl.get("secondary")
                            primary = None
                            secondary = None
                            if isinstance(primary_raw, dict) and primary_raw.get("used_percent") is not None:
                                primary = RateLimitWindow(
                                    used_percent=float(primary_raw["used_percent"]),
                                    window_minutes=int(primary_raw.get("window_minutes") or 300),
                                    resets_at_unix=int(primary_raw["resets_at"]) if primary_raw.get("resets_at") else None,
                                )
                            if isinstance(secondary_raw, dict) and secondary_raw.get("used_percent") is not None:
                                secondary = RateLimitWindow(
                                    used_percent=float(secondary_raw["used_percent"]),
                                    window_minutes=int(secondary_raw.get("window_minutes") or 10080),
                                    resets_at_unix=int(secondary_raw["resets_at"]) if secondary_raw.get("resets_at") else None,
                                )
                            if primary or secondary:
                                now_ts = time.time()
                                # 若历史日志中的 resets_at 已经过期，则说明当时那轮窗口已重置
                                p_blocked = bool(
                                    primary
                                    and primary.used_percent >= 100.0
                                    and (primary.resets_at_unix is None or primary.resets_at_unix > now_ts)
                                )
                                s_blocked = bool(
                                    secondary
                                    and secondary.used_percent >= 100.0
                                    and (secondary.resets_at_unix is None or secondary.resets_at_unix > now_ts)
                                )
                                allowed = not (p_blocked or s_blocked)
                                best_snap = QuotaSnapshot(
                                    allowed=allowed,
                                    primary=primary,
                                    secondary=secondary,
                                    plan_type=str(rl.get("plan_type") or "local-log"),
                                    checked_at=now_ts,
                                )
                                break
                    except Exception:
                        continue
                    if best_snap is not None:
                        break
            except Exception:
                pass

        # 补充检查 thread_history_1.sqlite 最近的 usageLimitExceeded 报错文案（如 "try again at 3:01 PM."）
        hist_db = self.codex_home / "thread_history_1.sqlite"
        try:
            conn = _open_readonly(hist_db)
            if conn is not None:
                with closing(conn):
                    row = conn.execute(
                        """
                        SELECT error_json, completed_at, started_at
                        FROM thread_turns
                        WHERE error_json IS NOT NULL AND error_json LIKE '%usageLimitExceeded%'
                        ORDER BY COALESCE(completed_at, started_at, 0) DESC
                        LIMIT 1
                        """
                    ).fetchone()
                    if row and row[0]:
                        err_obj = json.loads(row[0])
                        msg = str(err_obj.get("message") or "")
                        err_ts = float(row[1] or row[2] or 0)
                        parsed_reset = _parse_try_again_time(msg, err_ts)
                        if parsed_reset and parsed_reset > time.time():
                            return QuotaSnapshot(
                                allowed=False,
                                primary=RateLimitWindow(
                                    used_percent=100.0,
                                    window_minutes=300,
                                    resets_at_unix=parsed_reset,
                                ),
                                secondary=best_snap.secondary if best_snap else None,
                                plan_type="local-error-log",
                                checked_at=time.time(),
                            )
        except Exception:
            pass

        return best_snap


def _parse_try_again_time(message: str, ref_unix: float) -> Optional[int]:
    """从 Codex 报错文案解析类似 'try again at 3:01 PM' 的本地重置时间戳。"""
    m = re.search(r"try again at\s+(\d{1,2}):(\d{2})\s*(AM|PM)", message, re.IGNORECASE)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2))
    ampm = m.group(3).upper()
    if ampm == "PM" and hour != 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour = 0
    base_dt = datetime.fromtimestamp(ref_unix) if ref_unix > 1_000_000_000 else datetime.now()
    cand = base_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if cand < base_dt - timedelta(minutes=5):
        cand += timedelta(days=1)
    return int(cand.timestamp())
