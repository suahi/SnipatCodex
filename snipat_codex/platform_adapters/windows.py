"""Windows 桌面自动化与系统集成适配器。

功能：
1. 识别并唤醒运行中或最小化到系统托盘的 OpenAI Codex 独立桌面客户端窗口（ChatGPT.exe / Chrome_WidgetWin_1）；
2. 第 1 级：使用 Windows 原生 UI Automation (UIAutomationCore.dll) 查找 Goal 的「恢复目标 / Resume goal / Start」按钮并触发点击；
3. 第 2 级：若 UIA 未找到按钮且用户已完成小白一键坐标校准，则按相对比例坐标点击；
4. Windows 注册表 HKCU 开机自动启动管理；
5. 检测系统是否处于锁屏状态，避免在锁屏下盲目模拟鼠标点击。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from snipat_codex import APP_NAME
from snipat_codex.models import ResumeAttemptResult
from snipat_codex.platform_adapters.base import PlatformAdapter

# 精准匹配 Codex 桌面端中英文及多语言的 Goal 启动/恢复按钮名称（优先级从高到低）
GOAL_BUTTON_EXACT_NAMES = (
    "恢复目标",
    "继续目标",
    "恢復目標",
    "繼續目標",
    "resume goal",
    "start goal",
    "continue goal",
    "目標を再開",
)

GOAL_BUTTON_FUZZY_KEYWORDS = (
    "恢复目标",
    "继续目标",
    "resume goal",
    "start goal",
    "continue goal",
)

# 仅在 Goal 区域附近出现的短按钮名称（防止误点无关 Start）
GOAL_SHORT_BUTTON_NAMES = (
    "resume",
    "start",
    "恢复",
    "继续",
    "开始",
)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SW_RESTORE = 9
SW_SHOW = 5
WM_GETOBJECT = 0x003D
OBJID_CLIENT = -4
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004


def _query_process_image_path(pid: int) -> str:
    h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(1024)
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        ctypes.windll.kernel32.CloseHandle(h)


def _find_codex_desktop_hwnds() -> list[tuple[int, bool, str]]:
    """枚举所有 OpenAI.Codex 桌面端主窗口，返回 (hwnd, is_visible, title)。"""
    import win32gui  # type: ignore
    import win32process  # type: ignore

    found: list[tuple[int, bool, str]] = []

    def _cb(hwnd: int, _: object) -> None:
        cls = win32gui.GetClassName(hwnd)
        if cls != "Chrome_WidgetWin_1":
            return
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        path = _query_process_image_path(pid)
        title = win32gui.GetWindowText(hwnd) or ""
        if "OpenAI.Codex" in path or (
            path.lower().endswith(("chatgpt.exe", "codex.exe")) and ("codex" in title.lower() or "chatgpt" in title.lower())
        ):
            is_vis = bool(win32gui.IsWindowVisible(hwnd))
            found.append((hwnd, is_vis, title))

    win32gui.EnumWindows(_cb, None)
    # 优先可见且有标题的窗口
    found.sort(key=lambda item: (not item[1], not bool(item[2])))
    return found


def _force_foreground(hwnd: int) -> None:
    """安全将窗口恢复并置顶，规避 Windows SetForegroundWindow 焦点锁限制。"""
    import win32con  # type: ignore
    import win32gui  # type: ignore

    user32 = ctypes.windll.user32
    if not win32gui.IsWindowVisible(hwnd):
        win32gui.ShowWindow(hwnd, SW_SHOW)
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, SW_RESTORE)
    else:
        win32gui.ShowWindow(hwnd, SW_SHOW)

    # 轻触 Alt 键绕过后台进程抢焦点限制（标准 Windows 技巧）
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        try:
            win32gui.BringWindowToTop(hwnd)
        except Exception:
            pass
    # 通知 Chromium 渲染器开启无障碍树以支持 UI Automation
    try:
        win32gui.SendMessageTimeout(hwnd, WM_GETOBJECT, 0, OBJID_CLIENT, win32con.SMTO_ABORTIFHUNG, 500)
    except Exception:
        pass


def _click_screen_point(x: int, y: int) -> None:
    """将鼠标移至屏幕绝对坐标并执行一次左键点击。"""
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.08)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.05)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def _try_uia_click_goal_button(hwnd: int) -> tuple[bool, str]:
    """通过 Windows 原生 UIAutomationCore.dll 遍历 Codex 窗口按钮并点击 Start / 恢复目标。"""
    try:
        import comtypes  # type: ignore
        import comtypes.client  # type: ignore
    except Exception as exc:
        return False, f"comtypes 未安装，跳过 UIA 控件定位（{exc}）"

    com_inited = False
    try:
        comtypes.CoInitialize()
        com_inited = True
        uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
        uia = comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}",  # CLSID_CUIAutomation
            interface=uia_mod.IUIAutomation,
        )
        root = uia.ElementFromHandle(hwnd)
        if not root:
            return False, "无法获取 Codex 窗口 UIA 根节点"

        # UIA_ControlTypePropertyId = 30003, UIA_ButtonControlTypeId = 50000
        btn_cond = uia.CreatePropertyCondition(30003, 50000)
        # TreeScope_Descendants = 4
        buttons = root.FindAll(4, btn_cond)
        if not buttons or buttons.Length == 0:
            return False, "Codex 窗口未暴露 UIA 按钮树（Electron 渲染层可能未启用无障碍树）"

        exact_hit = None
        fuzzy_hit = None
        short_hit = None

        count = min(buttons.Length, 400)
        for idx in range(count):
            el = buttons.GetElement(idx)
            try:
                name = (el.CurrentName or "").strip()
            except Exception:
                continue
            if not name:
                continue
            low = name.lower()
            if low in GOAL_BUTTON_EXACT_NAMES or name in GOAL_BUTTON_EXACT_NAMES:
                exact_hit = (el, name)
                break
            if fuzzy_hit is None and any(k in low or k in name for k in GOAL_BUTTON_FUZZY_KEYWORDS):
                fuzzy_hit = (el, name)
            elif short_hit is None and (low in GOAL_SHORT_BUTTON_NAMES or name in GOAL_SHORT_BUTTON_NAMES):
                short_hit = (el, name)

        target = exact_hit or fuzzy_hit or short_hit
        if target is None:
            return False, f"扫描了 {count} 个按钮，未发现「恢复目标 / Resume goal / Start」按钮（可能当前未打开对应会话）"

        el, matched_name = target
        # 优先通过 InvokePattern 无鼠标干扰点击
        try:
            # UIA_InvokePatternId = 10000
            pat = el.GetCurrentPattern(10000)
            if pat:
                invoker = pat.QueryInterface(uia_mod.IUIAutomationInvokePattern)
                invoker.Invoke()
                return True, f"已通过 Windows UIA 直接触发按钮「{matched_name}」"
        except Exception:
            pass

        # 回退到按钮中心坐标真实点击
        rect = el.CurrentBoundingRectangle
        cx = int((rect.left + rect.right) / 2)
        cy = int((rect.top + rect.bottom) / 2)
        if rect.right > rect.left and rect.bottom > rect.top:
            _click_screen_point(cx, cy)
            return True, f"已通过 Windows UIA 定位并点击按钮「{matched_name}」({cx}, {cy})"
        return False, f"找到按钮「{matched_name}」但坐标无效"
    except Exception as exc:
        return False, f"UIA 扫描异常：{exc}"
    finally:
        if com_inited:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass


class WindowsPlatformAdapter(PlatformAdapter):
    """Windows 平台具体实现。"""

    def is_workstation_locked(self) -> bool:
        try:
            user32 = ctypes.windll.user32
            # DESKTOP_SWITCHDESKTOP = 0x0100
            hdesk = user32.OpenInputDesktop(0, False, 0x0100)
            if not hdesk:
                return True
            user32.CloseDesktop(hdesk)
            return False
        except Exception:
            return False

    def get_codex_window_rect(self) -> Optional[tuple[int, int, int, int]]:
        import win32gui  # type: ignore

        wins = _find_codex_desktop_hwnds()
        for hwnd, is_vis, _ in wins:
            if is_vis:
                rect = win32gui.GetWindowRect(hwnd)
                if rect[2] > rect[0] and rect[3] > rect[1]:
                    return rect
        return None

    def wake_codex_window(
        self,
        codex_exe: str = "",
        desktop_app_exe: str = "",
        desktop_app_aumid: str = "",
    ) -> tuple[bool, str]:
        import os
        import win32gui  # type: ignore

        wins = _find_codex_desktop_hwnds()
        # 1. 已有可见窗口，直接置顶
        for hwnd, is_vis, title in wins:
            if is_vis:
                _force_foreground(hwnd)
                time.sleep(0.5)
                return True, f"已置顶 Codex 桌面窗口（{title or 'Codex'}）"

        # 2. 窗口隐藏在托盘或尚未启动：优先使用无 WinError 5 风险的官方别名 / shell:AppsFolder 唤出
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        launched = False
        if desktop_app_exe and "program files\\windowsapps" not in desktop_app_exe.lower() and Path(desktop_app_exe).exists():
            try:
                os.startfile(desktop_app_exe)  # type: ignore[attr-defined]
                launched = True
            except Exception:
                pass
        if not launched and desktop_app_aumid:
            try:
                subprocess.Popen(
                    ["explorer.exe", f"shell:AppsFolder\\{desktop_app_aumid}"],
                    creationflags=creationflags,
                )
                launched = True
            except Exception:
                pass
        if not launched and codex_exe and "program files\\windowsapps" not in codex_exe.lower() and Path(codex_exe).exists():
            try:
                subprocess.Popen([codex_exe, "app"], creationflags=creationflags)
                launched = True
            except Exception:
                pass

        # 等待最多 3 秒窗口变为可见
        for _ in range(12):
            time.sleep(0.25)
            wins = _find_codex_desktop_hwnds()
            for hwnd, is_vis, title in wins:
                if is_vis:
                    _force_foreground(hwnd)
                    time.sleep(0.6)
                    return True, f"已从托盘唤出 Codex 桌面窗口（{title or 'Codex'}）"

        # 3. 若进程仍有隐藏 Chrome_WidgetWin_1，直接强制 ShowWindow
        if wins:
            hwnd, _, title = wins[0]
            _force_foreground(hwnd)
            time.sleep(0.8)
            if win32gui.IsWindowVisible(hwnd):
                return True, f"已强制恢复 Codex 窗口（{title or 'Codex'}）"

        return False, "未能找到或唤出 OpenAI Codex 桌面客户端窗口"

    def click_goal_start_button(
        self,
        *,
        codex_exe: str = "",
        desktop_app_exe: str = "",
        desktop_app_aumid: str = "",
        calibrated_rel_pos: Optional[tuple[float, float]] = None,
    ) -> ResumeAttemptResult:
        if self.is_workstation_locked():
            return ResumeAttemptResult(
                success=False,
                method="failed",
                message="检测到 Windows 当前处于锁屏状态，桌面模拟点击被系统屏蔽，准备切换协议保底。",
            )

        woke, wake_msg = self.wake_codex_window(
            codex_exe=codex_exe,
            desktop_app_exe=desktop_app_exe,
            desktop_app_aumid=desktop_app_aumid,
        )
        if not woke:
            return ResumeAttemptResult(success=False, method="failed", message=wake_msg)

        wins = _find_codex_desktop_hwnds()
        visible_wins = [w for w in wins if w[1]]
        if not visible_wins:
            return ResumeAttemptResult(success=False, method="failed", message="Codex 窗口唤出后不可见")

        hwnd = visible_wins[0][0]

        # 第 1 级：Windows UI Automation 智能识别按钮
        uia_ok, uia_msg = _try_uia_click_goal_button(hwnd)
        if uia_ok:
            return ResumeAttemptResult(success=True, method="uia_click", message=uia_msg)

        # 第 2 级：用户校准的相对坐标保底点击
        if calibrated_rel_pos is not None:
            import win32gui  # type: ignore

            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            width = right - left
            height = bottom - top
            if width > 100 and height > 100:
                rel_x, rel_y = calibrated_rel_pos
                px = int(left + width * rel_x)
                py = int(top + height * rel_y)
                _click_screen_point(px, py)
                return ResumeAttemptResult(
                    success=True,
                    method="calibrated_click",
                    message=f"UIA 未命中（{uia_msg}），已使用校准坐标点击 ({px}, {py})",
                )

        return ResumeAttemptResult(
            success=False,
            method="failed",
            message=f"{uia_msg}；且未配置手动坐标保底。",
        )

    def _autostart_command(self) -> str:
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}" --minimized'
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        interp = str(pythonw) if pythonw.exists() else sys.executable
        main_py = Path(__file__).resolve().parents[2] / "main.py"
        return f'"{interp}" "{main_py}" --minimized'

    def is_autostart_enabled(self) -> bool:
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_READ,
            ) as key:
                val, _ = winreg.QueryValueEx(key, APP_NAME)
                return bool(val)
        except FileNotFoundError:
            return False
        except Exception:
            return False

    def set_autostart(self, enabled: bool) -> tuple[bool, str]:
        import winreg

        reg_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                reg_path,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                if enabled:
                    winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, self._autostart_command())
                    return True, "已开启 Windows 开机自动后台启动"
                else:
                    try:
                        winreg.DeleteValue(key, APP_NAME)
                    except FileNotFoundError:
                        pass
                    return True, "已关闭开机自动启动"
        except Exception as exc:
            return False, f"修改开机启动项失败：{exc}"
