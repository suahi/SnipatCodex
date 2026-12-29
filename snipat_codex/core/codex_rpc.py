"""Codex 官方 app-server --stdio JSON-RPC 轻量客户端。

用于：
1. 精准读取当前账号额度限制（account/rateLimits/read），获取 5 小时/周窗口百分比与 resetsAt 重置时间；
2. 当桌面 UI 点击无法生效（如系统锁屏或切换了会话）时，通过官方协议 thread/goal/set 与 codex queue --resume 兜底唤醒 Goal。
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from snipat_codex.models import QuotaSnapshot, RateLimitWindow


def _creation_flags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def parse_rate_limits_result(result: dict[str, Any], checked_at: Optional[float] = None) -> QuotaSnapshot:
    """解析 account/rateLimits/read 返回的 result 对象。"""
    ts = time.time() if checked_at is None else checked_at
    rl = result.get("rateLimits") or {}
    if not rl and isinstance(result.get("rateLimitsByLimitId"), dict):
        rl = result["rateLimitsByLimitId"].get("codex") or next(
            iter(result["rateLimitsByLimitId"].values()), {}
        )

    def _parse_window(raw: Any) -> Optional[RateLimitWindow]:
        if not isinstance(raw, dict):
            return None
        used = raw.get("usedPercent")
        if used is None:
            return None
        resets_at = raw.get("resetsAt")
        win_mins = raw.get("windowDurationMins") or 0
        return RateLimitWindow(
            used_percent=float(used),
            window_minutes=int(win_mins),
            resets_at_unix=int(resets_at) if resets_at is not None else None,
        )

    primary = _parse_window(rl.get("primary"))
    secondary = _parse_window(rl.get("secondary"))

    ordinary_allowed = result.get("ordinaryUsageAllowed")
    reached_type = str(rl.get("rateLimitReachedType") or "")
    spend_reached = bool(rl.get("spendControlReached"))

    if ordinary_allowed is not None:
        allowed = bool(ordinary_allowed)
    else:
        allowed = (not spend_reached) and (reached_type == "")
        if primary and primary.used_percent >= 100.0:
            allowed = False
        if secondary and secondary.used_percent >= 100.0:
            allowed = False

    return QuotaSnapshot(
        allowed=allowed,
        primary=primary,
        secondary=secondary,
        plan_type=str(rl.get("planType") or ""),
        checked_at=ts,
    )


class CodexRpcClient:
    """按需启动短生命周期的 codex.exe app-server --stdio 子进程执行 RPC。"""

    def __init__(self, codex_exe: str) -> None:
        self.codex_exe = codex_exe

    def _call_rpc(
        self,
        method: str,
        params: dict[str, Any],
        timeout_seconds: float = 12.0,
    ) -> tuple[Optional[dict[str, Any]], str]:
        if not self.codex_exe or not Path(self.codex_exe).exists():
            return None, "未找到 codex.exe 可执行文件"

        try:
            proc = subprocess.Popen(
                [self.codex_exe, "app-server", "--stdio"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_creation_flags(),
            )
        except Exception as exc:
            return None, f"无法启动 codex app-server：{exc}"

        result_holder: dict[str, Any] = {"data": None, "error": ""}

        def _worker() -> None:
            try:
                assert proc.stdin is not None and proc.stdout is not None

                def _send(obj: dict[str, Any]) -> None:
                    proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
                    proc.stdin.flush()

                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "clientInfo": {"name": "snipat-codex", "version": "1.0.0"},
                            "capabilities": {"experimentalApi": True},
                        },
                    }
                )
                # 等待 initialize 响应
                while True:
                    line = proc.stdout.readline()
                    if not line:
                        result_holder["error"] = "codex app-server 初始化提前退出"
                        return
                    try:
                        msg = json.loads(line)
                    except Exception:
                        continue
                    if msg.get("id") == 1:
                        if "error" in msg:
                            result_holder["error"] = str(msg["error"])
                            return
                        break

                _send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
                _send({"jsonrpc": "2.0", "id": 2, "method": method, "params": params})

                while True:
                    line = proc.stdout.readline()
                    if not line:
                        result_holder["error"] = f"等待 {method} 响应时连接关闭"
                        return
                    try:
                        msg = json.loads(line)
                    except Exception:
                        continue
                    if msg.get("id") == 2:
                        if "error" in msg:
                            result_holder["error"] = str(msg["error"])
                        else:
                            result_holder["data"] = msg.get("result")
                        return
            except Exception as exc:
                result_holder["error"] = str(exc)

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()
        thread.join(timeout=timeout_seconds)

        # 无论是否超时，彻底清理短连接子进程
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

        if thread.is_alive():
            return None, f"调用 {method} 超时（>{timeout_seconds:.0f}s）"
        return result_holder["data"], result_holder["error"]

    def read_rate_limits(self, timeout_seconds: float = 12.0) -> Optional[QuotaSnapshot]:
        """读取当前账号额度与精准重置时间。"""
        data, err = self._call_rpc("account/rateLimits/read", {}, timeout_seconds=timeout_seconds)
        if data is None:
            return QuotaSnapshot(allowed=False, checked_at=time.time(), raw_error=err)
        return parse_rate_limits_result(data)

    def resume_goal_via_protocol(self, thread_id: str) -> tuple[bool, str]:
        """官方协议保底：将 thread_goal 设为 active，并尝试通过 codex queue --resume 唤醒执行。"""
        data, err = self._call_rpc(
            "thread/goal/set",
            {
                "threadId": thread_id,
                "status": "active",
                "origin": "user",
            },
            timeout_seconds=15.0,
        )
        goal_set_ok = data is not None and not err

        # 同时尝试调用官方 codex queue --resume 触发后台继续下一轮 Turn
        queue_ok = False
        queue_err = ""
        if self.codex_exe and Path(self.codex_exe).exists():
            try:
                proc = subprocess.run(
                    [
                        self.codex_exe,
                        "queue",
                        "--thread",
                        thread_id,
                        "--message",
                        "Quota has recovered. Please continue working toward the current goal.",
                        "--resume",
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15.0,
                    creationflags=_creation_flags(),
                )
                queue_ok = proc.returncode == 0
                if not queue_ok:
                    queue_err = (proc.stderr or proc.stdout or "").strip()[:200]
            except Exception as exc:
                queue_err = str(exc)

        if goal_set_ok and queue_ok:
            return True, "已通过 Codex 官方协议（thread/goal/set + queue --resume）成功激活并唤醒 Goal"
        if goal_set_ok:
            return True, f"已通过协议将 Goal 状态恢复为 active（queue 补充提示：{queue_err or '已跳过'}）"
        if queue_ok:
            return True, f"已通过 codex queue --resume 唤醒会话（goal/set 提示：{err}）"
        return False, f"协议唤醒失败：goal/set={err}；queue={queue_err}"
