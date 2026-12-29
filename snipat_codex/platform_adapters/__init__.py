"""操作系统适配层（当前完整支持 Windows，预留 macOS/Linux 扩展接口）。"""

from __future__ import annotations

import sys

from snipat_codex.platform_adapters.base import PlatformAdapter


def get_platform_adapter() -> PlatformAdapter:
    if sys.platform == "win32":
        from snipat_codex.platform_adapters.windows import WindowsPlatformAdapter

        return WindowsPlatformAdapter()
    return PlatformAdapter()
