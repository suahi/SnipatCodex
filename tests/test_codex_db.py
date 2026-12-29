"""Codex 只读 SQLite 读取器与人工介入防抖检测单元测试。"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from snipat_codex.core.codex_db import CodexDatabaseReader
from snipat_codex.core.human_detector import HumanActionDetector
from snipat_codex.models import GoalStatus


def _init_mock_codex_home(root: Path) -> None:
    (root / "sqlite").mkdir(parents=True, exist_ok=True)

    # 1. goals_1.sqlite
    with closing(sqlite3.connect(root / "goals_1.sqlite")) as conn:
        with conn:
            conn.execute(
                """
                CREATE TABLE thread_goals (
                    thread_id TEXT PRIMARY KEY NOT NULL,
                    goal_id TEXT NOT NULL,
                    objective TEXT NOT NULL,
                    status TEXT NOT NULL,
                    token_budget INTEGER,
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    time_used_seconds INTEGER NOT NULL DEFAULT 0,
                    created_at_ms INTEGER NOT NULL,
                    updated_at_ms INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO thread_goals VALUES
                ('t-blocked', 'g-1', '自动训练分类小模型', 'blocked', 500000, 120000, 3600, 1000, 2000),
                ('t-approval', 'g-2', '重构后端接口并跑回归测试', 'active', NULL, 45000, 900, 1000, 3000),
                ('t-limited', 'g-3', '批量清洗 10 万条标注数据', 'usage_limited', NULL, 800000, 14400, 1000, 4000)
                """
            )

    # 2. state_5.sqlite
    with closing(sqlite3.connect(root / "state_5.sqlite")) as conn:
        with conn:
            conn.execute(
                """
                CREATE TABLE threads (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    cwd TEXT NOT NULL,
                    approval_mode TEXT NOT NULL,
                    name TEXT
                )
                """
            )
            conn.execute(
                """
                INSERT INTO threads VALUES
                ('t-blocked', '小模型训练', '\\\\?\\D:\\work\\model_train', 'on-request', '小模型训练会话'),
                ('t-approval', '接口重构', 'D:\\work\\api_refactor', 'on-request', NULL),
                ('t-limited', '数据清洗', 'D:\\work\\data_clean', 'on-request', NULL)
                """
            )

    # 3. sqlite/codex.db
    with closing(sqlite3.connect(root / "sqlite" / "codex.db")) as conn:
        with conn:
            conn.execute(
                """
                CREATE TABLE local_thread_catalog (
                    host_id TEXT NOT NULL,
                    thread_id TEXT NOT NULL,
                    display_title TEXT NOT NULL,
                    cwd TEXT,
                    PRIMARY KEY (host_id, thread_id)
                )
                """
            )
            conn.execute(
                """
                INSERT INTO local_thread_catalog VALUES
                ('local', 't-approval', '后端接口自动化重构', 'D:\\work\\api_refactor')
                """
            )

    # 4. thread_history_1.sqlite
    with closing(sqlite3.connect(root / "thread_history_1.sqlite")) as conn:
        with conn:
            conn.execute(
                """
                CREATE TABLE thread_turns (
                    thread_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    rollout_ordinal INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    error_json TEXT,
                    PRIMARY KEY (thread_id, turn_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE thread_items (
                    thread_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    rollout_ordinal INTEGER NOT NULL,
                    created_at_ms INTEGER NOT NULL,
                    item_json TEXT NOT NULL,
                    item_type TEXT NOT NULL DEFAULT '',
                    completed_at_ms INTEGER,
                    PRIMARY KEY (thread_id, turn_id, item_id)
                )
                """
            )
            conn.execute(
                """
                INSERT INTO thread_turns VALUES
                ('t-blocked', 'turn-b1', 10, 'completed', NULL),
                ('t-approval', 'turn-a1', 20, 'inProgress', NULL)
                """
            )
            conn.execute(
                """
                INSERT INTO thread_items VALUES
                ('t-blocked', 'turn-b1', 'item-b1', 11, 1500, ?, 'agentMessage', 1600),
                ('t-approval', 'turn-a1', 'item-a1', 21, 2500, ?, 'permissionRequest', NULL)
                """,
                (
                    json.dumps({"type": "agentMessage", "text": "需要你手动登录内网数据库提供账号密码。"}),
                    json.dumps({"type": "permissionRequest", "command": "pytest --run-prod-migration", "completed": False}),
                ),
            )


class TestCodexDbAndHumanDetector(unittest.TestCase):
    def test_read_goals_and_detect_human_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            _init_mock_codex_home(home)

            reader = CodexDatabaseReader(home)
            goals = reader.read_all_goals()
            self.assertEqual(len(goals), 3)

            by_tid = {g.thread_id: g for g in goals}
            self.assertEqual(by_tid["t-blocked"].status, GoalStatus.BLOCKED)
            self.assertEqual(by_tid["t-blocked"].cwd, r"D:\work\model_train")
            self.assertIsNotNone(by_tid["t-blocked"].pending_human_action)
            self.assertIn("内网数据库", by_tid["t-blocked"].pending_human_action.detail)  # type: ignore[union-attr]

            self.assertEqual(by_tid["t-approval"].thread_title, "后端接口自动化重构")
            self.assertIsNotNone(by_tid["t-approval"].pending_human_action)
            self.assertEqual(by_tid["t-approval"].pending_human_action.reason_code, "permission_approval")  # type: ignore[union-attr]

            self.assertEqual(by_tid["t-limited"].status, GoalStatus.USAGE_LIMITED)
            self.assertIsNone(by_tid["t-limited"].pending_human_action)

            # 测试防抖与去重逻辑
            detector = HumanActionDetector(debounce_seconds=6.0, repeat_remind_minutes=0)
            t1 = detector.evaluate(goals, now=100.0)
            # blocked 立即触发，permission_approval 尚在 6s 防抖期
            self.assertEqual(len(t1), 1)
            self.assertEqual(t1[0].goal.thread_id, "t-blocked")

            # 3 秒后仍不重复发 blocked，也不早发 approval
            t2 = detector.evaluate(goals, now=103.0)
            self.assertEqual(len(t2), 0)

            # 7 秒后 permission_approval 通过防抖并触发一次
            t3 = detector.evaluate(goals, now=107.0)
            self.assertEqual(len(t3), 1)
            self.assertEqual(t3[0].goal.thread_id, "t-approval")

            # 再过 10 秒不会重复轰炸
            t4 = detector.evaluate(goals, now=117.0)
            self.assertEqual(len(t4), 0)


if __name__ == "__main__":
    unittest.main()
