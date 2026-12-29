"""配置持久化、Windows DPAPI 密码加解密与跨电脑 Codex 环境自动探测。"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Optional

from snipat_codex import APP_NAME
from snipat_codex.models import AppConfig, CodexEnvironment


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def encrypt_secret(plaintext: str) -> str:
    """使用 Windows DPAPI 加密敏感字符串（仅当前 Windows 用户可解密）。"""
    if not plaintext:
        return ""
    raw = plaintext.encode("utf-8")
    if sys.platform != "win32":
        return "b64:" + base64.b64encode(raw).decode("ascii")

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), in_buf)
    out_blob = _DATA_BLOB()

    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "SnipatCodexSecret",
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("Windows DPAPI 加密失败")
    try:
        encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return "dpapi:" + base64.b64encode(encrypted).decode("ascii")
    finally:
        kernel32.LocalFree(out_blob.pbData)


def decrypt_secret(ciphertext: str) -> str:
    """解密由 encrypt_secret 保存的敏感字符串。"""
    if not ciphertext:
        return ""
    if ciphertext.startswith("b64:"):
        try:
            return base64.b64decode(ciphertext[4:]).decode("utf-8")
        except Exception:
            return ""
    if not ciphertext.startswith("dpapi:"):
        return ciphertext
    if sys.platform != "win32":
        return ""

    raw = base64.b64decode(ciphertext[6:])
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), in_buf)
    out_blob = _DATA_BLOB()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    )
    if not ok:
        return ""
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8")
    finally:
        kernel32.LocalFree(out_blob.pbData)


def get_config_dir() -> Path:
    """获取配置目录；若可执行文件旁存在 portable.flag 则启用便携模式。"""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "portable.flag").exists():
            cfg_dir = exe_dir / "SnipatCodexData"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            return cfg_dir

    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    cfg_dir = base / APP_NAME
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir


class ConfigManager:
    """管理 AppConfig 的读写与加密密码存取。"""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.config_path = config_path or (get_config_dir() / "config.json")

    def load(self) -> AppConfig:
        if not self.config_path.exists():
            return AppConfig()
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return AppConfig.from_dict(data)
        except Exception:
            pass
        return AppConfig()

    def save(self, config: AppConfig) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.config_path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(config.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(self.config_path)


def _probe_codex_executable(exe_path: str) -> bool:
    """实测能否无 [WinError 5] 拒绝访问错误地执行 codex.exe --version。"""
    if not exe_path:
        return False
    p = Path(exe_path)
    if not p.exists():
        return False
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            [str(p), "--version"],
            capture_output=True,
            text=True,
            timeout=4.0,
            creationflags=creationflags,
        )
        return proc.returncode == 0
    except PermissionError:
        return False
    except OSError:
        return False
    except Exception:
        return False


def _collect_windows_codex_candidates() -> tuple[list[str], str, str]:
    """按权限安全性从高到低收集本机所有 codex.exe 候选路径及桌面端启动入口。

    优先非 WindowsApps 用户目录（避免 Windows MSIX 沙箱触发 [WinError 5] 拒绝访问）。
    返回 (codex_exe_candidates, desktop_app_exe_or_alias, desktop_aumid)。
    """
    candidates: list[str] = []
    desktop_alias = ""
    desktop_aumid = ""

    def _add(p: str | Path) -> None:
        s = str(p).strip()
        if s and s not in candidates and Path(s).exists():
            candidates.append(s)

    if sys.platform != "win32":
        w = shutil.which("codex")
        if w:
            _add(w)
        return candidates, desktop_alias, desktop_aumid

    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))

    # 1. 最优先：用户目录官方安装版 %LOCALAPPDATA%\Programs\OpenAI\Codex\bin\codex.exe（零权限限制）
    _add(local_app / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe")

    # 2. PATH 中的 codex（排除受限的 Program Files\WindowsApps）
    which_codex = shutil.which("codex")
    if which_codex and "program files\\windowsapps" not in which_codex.lower():
        _add(which_codex)

    # 3. VS Code / Cursor 等扩展目录下的 codex.exe（用户完全可读写执行，绝不报 WinError 5）
    for ext_root in (
        Path.home() / ".vscode" / "extensions",
        Path.home() / ".cursor" / "extensions",
    ):
        try:
            for p in sorted(ext_root.glob("openai.chatgpt-*/bin/windows-x86_64/codex.exe"), reverse=True):
                _add(p)
        except Exception:
            pass

    # 4. 查找微软商店版 AppExecutionAlias（chatgpt-desktop.exe，用于无权限报错唤醒桌面窗口）
    winapps_alias_root = local_app / "Microsoft" / "WindowsApps"
    try:
        for pkg_alias_dir in sorted(winapps_alias_root.glob("OpenAI.Codex_*"), reverse=True):
            alias_exe = pkg_alias_dir / "chatgpt-desktop.exe"
            if alias_exe.exists() and not desktop_alias:
                desktop_alias = str(alias_exe)
            # 从目录名提取 PackageFamilyName 拼出可靠 AUMID
            if not desktop_aumid:
                desktop_aumid = f"{pkg_alias_dir.name}!App"
    except Exception:
        pass

    # 5. 最后兜底：运行中进程或 Program Files\WindowsApps（部分电脑允许、部分电脑会 WinError 5，后面会实测过滤）
    try:
        import win32gui  # type: ignore
        import win32process  # type: ignore

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        seen_pids: set[int] = set()

        def _query_path(pid: int) -> str:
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

        def _enum_cb(hwnd: int, _: object) -> None:
            nonlocal desktop_alias
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid in seen_pids:
                return
            seen_pids.add(pid)
            p_str = _query_path(pid)
            if "OpenAI.Codex" in p_str:
                path_obj = Path(p_str)
                if path_obj.name.lower() in ("chatgpt.exe", "codex.exe") and path_obj.parent.name.lower() == "app":
                    if not desktop_alias:
                        desktop_alias = str(path_obj)
                    _add(path_obj.parent / "resources" / "codex.exe")

        win32gui.EnumWindows(_enum_cb, None)
    except Exception:
        pass

    win_apps = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "WindowsApps"
    try:
        for pkg in sorted(win_apps.glob("OpenAI.Codex_*"), reverse=True):
            _add(pkg / "app" / "resources" / "codex.exe")
            if not desktop_alias:
                for name in ("Codex.exe", "ChatGPT.exe"):
                    cand = pkg / "app" / name
                    if cand.exists():
                        desktop_alias = str(cand)
                        break
    except Exception:
        pass

    return candidates, desktop_alias, desktop_aumid


def discover_environment(
    custom_codex_home: str = "",
    custom_codex_exe: str = "",
) -> CodexEnvironment:
    """自动识别当前电脑的 Codex 数据目录、实际可执行的 codex.exe 以及桌面端启动入口。"""
    if custom_codex_home and Path(custom_codex_home).exists():
        codex_home = Path(custom_codex_home)
    else:
        env_home = os.environ.get("CODEX_HOME", "").strip()
        codex_home = Path(env_home) if env_home else (Path.home() / ".codex")

    candidates, desktop_exe, desktop_aumid = _collect_windows_codex_candidates()

    chosen_exe = ""
    runnable = False

    # 如果用户手动指定了 codex.exe，最优先试跑验证
    if custom_codex_exe.strip() and Path(custom_codex_exe.strip()).exists():
        chosen_exe = custom_codex_exe.strip()
        runnable = _probe_codex_executable(chosen_exe)

    # 否则从候选列表依次试跑，选出第一个不会触发 [WinError 5] 的可执行文件
    if not runnable:
        for cand in candidates:
            if _probe_codex_executable(cand):
                chosen_exe = cand
                runnable = True
                break
        if not chosen_exe and candidates:
            chosen_exe = candidates[0]

    return CodexEnvironment(
        codex_home=str(codex_home),
        codex_exe=chosen_exe,
        desktop_app_exe=desktop_exe,
        goals_db_exists=(codex_home / "goals_1.sqlite").exists(),
        detected_machine_name=socket.gethostname(),
        codex_exe_runnable=runnable,
        desktop_app_aumid=desktop_aumid,
    )
