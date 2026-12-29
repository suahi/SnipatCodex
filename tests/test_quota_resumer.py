"""额度接口解析与三重自动恢复状态机单元测试。"""

from __future__ import annotations

import unittest
from typing import Optional

from snipat_codex.core.codex_db import _parse_try_again_time
from snipat_codex.core.codex_rpc import parse_rate_limits_result
from snipat_codex.core.guardian_service import QuotaResumeCoordinator, filter_watched_goals
from snipat_codex.models import (
    AppConfig,
    CodexEnvironment,
    GoalSnapshot,
    GoalStatus,
    QuotaSnapshot,
    RateLimitWindow,
    ResumeAttemptResult,
)
from snipat_codex.platform_adapters.base import PlatformAdapter


class _FakeDb:
    def __init__(self, status: GoalStatus) -> None:
        self.status = status

    def read_goal_by_thread(self, thread_id: str) -> Optional[GoalSnapshot]:
        return GoalSnapshot(
            thread_id=thread_id,
            goal_id="g1",
            objective="测试自动续跑",
            status=self.status,
        )


class _FakeRpc:
    def __init__(self, quota: QuotaSnapshot, protocol_ok: bool = True, db: Optional[_FakeDb] = None) -> None:
        self.quota = quota
        self.protocol_ok = protocol_ok
        self.db = db
        self.protocol_calls = 0

    def read_rate_limits(self, timeout_seconds: float = 12.0) -> Optional[QuotaSnapshot]:
        return self.quota

    def resume_goal_via_protocol(self, thread_id: str) -> tuple[bool, str]:
        self.protocol_calls += 1
        if self.protocol_ok and self.db is not None:
            self.db.status = GoalStatus.ACTIVE
        return self.protocol_ok, "protocol resumed" if self.protocol_ok else "protocol failed"


class _FakeAdapter(PlatformAdapter):
    def __init__(self, click_ok: bool, flip_db_on_click: Optional[_FakeDb] = None) -> None:
        self.click_ok = click_ok
        self.flip_db_on_click = flip_db_on_click
        self.click_calls = 0

    def click_goal_start_button(self, **kwargs) -> ResumeAttemptResult:
        self.click_calls += 1
        if self.click_ok:
            if self.flip_db_on_click is not None:
                self.flip_db_on_click.status = GoalStatus.ACTIVE
            return ResumeAttemptResult(success=True, method="uia_click", message="clicked Resume goal")
        return ResumeAttemptResult(success=False, method="failed", message="workstation locked")


class TestQuotaResumer(unittest.TestCase):
    def test_parse_real_codex_rate_limits_payload(self) -> None:
        raw = {
            "ordinaryUsageAllowed": False,
            "rateLimits": {
                "limitId": "codex",
                "primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1798560361},
                "secondary": {"usedPercent": 47, "windowDurationMins": 10080, "resetsAt": 1799110958},
                "planType": "plus",
                "rateLimitReachedType": "rate_limit_reached",
            },
        }
        snap = parse_rate_limits_result(raw, checked_at=1798550000.0)
        self.assertFalse(snap.allowed)
        self.assertFalse(snap.is_available_now)
        self.assertEqual(snap.next_reset_unix, 1798560361)
        self.assertEqual(snap.plan_type, "plus")

    def test_waits_before_reset_then_clicks_uia_on_recovery(self) -> None:
        db = _FakeDb(GoalStatus.USAGE_LIMITED)
        blocked_quota = QuotaSnapshot(
            allowed=False,
            primary=RateLimitWindow(used_percent=100.0, window_minutes=300, resets_at_unix=2000),
            checked_at=1500.0,
        )
        rpc = _FakeRpc(blocked_quota, db=db)
        adapter = _FakeAdapter(click_ok=True, flip_db_on_click=db)
        coord = QuotaResumeCoordinator(
            db_reader=db,  # type: ignore[arg-type]
            rpc_client=rpc,  # type: ignore[arg-type]
            platform_adapter=adapter,
            verify_wait_seconds=0.0,
            retry_cooldown_seconds=60.0,
        )
        goal = GoalSnapshot(thread_id="t1", goal_id="g1", objective="demo", status=GoalStatus.USAGE_LIMITED)
        cfg = AppConfig()
        cfg.watched_thread_ids = ["t1"]
        env = CodexEnvironment("C:/mock/.codex", "C:/mock/codex.exe", "", True, "PC1", codex_exe_runnable=True)

        # 1. 重置时间未到（1500 < 2015），不应点击
        res1 = coord.check_and_resume_usage_limited([goal], config=cfg, env=env, now=1500.0)
        self.assertEqual(res1, [])
        self.assertEqual(adapter.click_calls, 0)

        # 2. 到达重置时间后额度恢复（allowed=True, used=0%），执行 UIA 点击且无需协议兜底
        rpc.quota = QuotaSnapshot(
            allowed=True,
            primary=RateLimitWindow(used_percent=0.0, window_minutes=300, resets_at_unix=20000),
            checked_at=2020.0,
        )
        res2 = coord.check_and_resume_usage_limited([goal], config=cfg, env=env, now=2020.0)
        self.assertEqual(len(res2), 1)
        self.assertTrue(res2[0][1].success)
        self.assertEqual(res2[0][1].method, "uia_click")
        self.assertEqual(rpc.protocol_calls, 0)

    def test_falls_back_to_protocol_when_ui_click_fails_in_hybrid_mode(self) -> None:
        db = _FakeDb(GoalStatus.USAGE_LIMITED)
        recovered_quota = QuotaSnapshot(
            allowed=True,
            primary=RateLimitWindow(used_percent=5.0, window_minutes=300, resets_at_unix=5000),
            checked_at=2100.0,
        )
        rpc = _FakeRpc(recovered_quota, protocol_ok=True, db=db)
        adapter = _FakeAdapter(click_ok=False)
        coord = QuotaResumeCoordinator(
            db_reader=db,  # type: ignore[arg-type]
            rpc_client=rpc,  # type: ignore[arg-type]
            platform_adapter=adapter,
            verify_wait_seconds=0.0,
            retry_cooldown_seconds=60.0,
        )
        goal = GoalSnapshot(thread_id="t2", goal_id="g2", objective="demo", status=GoalStatus.USAGE_LIMITED)
        cfg = AppConfig()
        cfg.watched_thread_ids = ["t2"]
        cfg.resume.strategy = "hybrid"
        env = CodexEnvironment("C:/mock/.codex", "C:/mock/codex.exe", "", True, "PC1", codex_exe_runnable=True)

        res = coord.check_and_resume_usage_limited([goal], config=cfg, env=env, now=2100.0)
        self.assertEqual(len(res), 1)
        self.assertTrue(res[0][1].success)
        self.assertEqual(res[0][1].method, "protocol_fallback")
        self.assertEqual(rpc.protocol_calls, 1)

        # 冷却期内不重复触发
        res_cool = coord.check_and_resume_usage_limited([goal], config=cfg, env=env, now=2120.0)
        self.assertEqual(res_cool, [])

    def test_unwatched_or_paused_goals_are_never_auto_resumed(self) -> None:
        db = _FakeDb(GoalStatus.USAGE_LIMITED)
        recovered_quota = QuotaSnapshot(
            allowed=True,
            primary=RateLimitWindow(used_percent=0.0, window_minutes=300, resets_at_unix=5000),
            checked_at=2100.0,
        )
        rpc = _FakeRpc(recovered_quota, protocol_ok=True, db=db)
        adapter = _FakeAdapter(click_ok=True, flip_db_on_click=db)
        coord = QuotaResumeCoordinator(
            db_reader=db,  # type: ignore[arg-type]
            rpc_client=rpc,  # type: ignore[arg-type]
            platform_adapter=adapter,
            verify_wait_seconds=0.0,
        )
        unwatched_limited = GoalSnapshot(thread_id="t-unwatched", goal_id="g3", objective="skip", status=GoalStatus.USAGE_LIMITED)
        watched_paused = GoalSnapshot(thread_id="t-paused", goal_id="g4", objective="paused", status=GoalStatus.PAUSED)
        cfg = AppConfig()
        cfg.watch_mode = "selected"
        cfg.watched_thread_ids = ["t-paused"]
        env = CodexEnvironment("C:/mock/.codex", "", "", True, "PC1", codex_exe_runnable=False)

        filtered = filter_watched_goals([unwatched_limited, watched_paused], cfg)
        self.assertEqual([g.thread_id for g in filtered], ["t-paused"])

        res = coord.check_and_resume_usage_limited([unwatched_limited, watched_paused], config=cfg, env=env, now=2100.0)
        self.assertEqual(res, [])
        self.assertEqual(adapter.click_calls, 0)
        self.assertEqual(rpc.protocol_calls, 0)

    def test_parse_try_again_time_from_local_error(self) -> None:
        ts = _parse_try_again_time("You’ve hit your usage limit... or try again at 3:01 PM.", ref_unix=1798520000.0)
        self.assertIsNotNone(ts)
        self.assertGreater(ts or 0, 1798520000)


if __name__ == "__main__":
    unittest.main()
