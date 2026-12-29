"""跨平台适配抽象基类。"""

from __future__ import annotations

from typing import Optional

from snipat_codex.models import ResumeAttemptResult


class PlatformAdapter:
    """不同操作系统实现窗口唤醒、按钮点击与开机自启的统一接口。"""

    def is_workstation_locked(self) -> bool:
        return False

    def wake_codex_window(
        self,
        codex_exe: str = "",
        desktop_app_exe: str = "",
        desktop_app_aumid: str = "",
    ) -> tuple[bool, str]:
        return False, "当前操作系统暂未实现窗口自动唤醒适配器"

    def get_codex_window_rect(self) -> Optional[tuple[int, int, int, int]]:
        return None

    def click_goal_start_button(
        self,
        *,
        codex_exe: str = "",
        desktop_app_exe: str = "",
        desktop_app_aumid: str = "",
        calibrated_rel_pos: Optional[tuple[float, float]] = None,
    ) -> ResumeAttemptResult:
        return ResumeAttemptResult(
            success=False,
            method="failed",
            message="当前操作系统暂未实现桌面按钮自动点击，将尝试协议兜底。",
        )

    def is_autostart_enabled(self) -> bool:
        return False

    def set_autostart(self, enabled: bool) -> tuple[bool, str]:
        return False, "当前操作系统暂未实现开机自启设置"
