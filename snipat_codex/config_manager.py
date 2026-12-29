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
        # 兼容旧版或手工填写的明文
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


def _find_windows_codex_from_processes() -> tuple[str, str]:
    """优先从当前运行中的 OpenAI.Codex 进程提取 codex.exe 与桌面端路径。"""
    codex_exe = ""
    desktop_exe = ""
    if sys.platform != "win32":
        return codex_exe, desktop_exe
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
            nonlocal codex_exe, desktop_exe
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid in seen_pids:
                return
            seen_pids.add(pid)
            p = _query_path(pid)
            if "OpenAI.Codex" in p:
                path_obj = Path(p)
                if path_obj.name.lower() in ("chatgpt.exe", "codex.exe") and path_obj.parent.name.lower() == "app":
                    desktop_exe = str(path_obj)
                    candidate = path_obj.parent / "resources" / "codex.exe"
                    if candidate.exists():
                        codex_exe = str(candidate)

        win32gui.EnumWindows(_enum_cb, None)
    except Exception:
        pass
    return codex_exe, desktop_exe


def _find_windows_codex_from_appx() -> tuple[str, str]:
    """通过 Microsoft Store AppxPackage 或 WindowsApps 目录查找 OpenAI.Codex 安装路径。"""
    codex_exe = ""
    desktop_exe = ""
    if sys.platform != "win32":
        return codex_exe, desktop_exe

    # 方式 1：扫描 WindowsApps 目录（无需起 PowerShell，速度最快）
    win_apps = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "WindowsApps"
    try:
        candidates = sorted(win_apps.glob("OpenAI.Codex_*"), reverse=True)
        for pkg in candidates:
            c_exe = pkg / "app" / "resources" / "codex.exe"
            d_exe = pkg / "app" / "Codex.exe"
            c_gpt = pkg / "app" / "ChatGPT.exe"
            if c_exe.exists() and not codex_exe:
                codex_exe = str(c_exe)
            if d_exe.exists() and not desktop_exe:
                desktop_exe = str(d_exe)
            elif c_gpt.exists() and not desktop_exe:
                desktop_exe = str(c_gpt)
            if codex_exe and desktop_exe:
                return codex_exe, desktop_exe
    except PermissionError:
        pass
    except Exception:
        pass

    # 方式 2：调用 PowerShell Get-AppxPackage（兼容 WindowsApps 无列目录权限的电脑）
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-AppxPackage -Name 'OpenAI.Codex' | Select-Object -First 1).InstallLocation",
            ],
            text=True,
            timeout=5,
            creationflags=creationflags,
            stderr=subprocess.DEVNULL,
        ).strip()
        if out:
            pkg = Path(out)
            c_exe = pkg / "app" / "resources" / "codex.exe"
            d_exe = pkg / "app" / "Codex.exe"
            c_gpt = pkg / "app" / "ChatGPT.exe"
            if c_exe.exists():
                codex_exe = str(c_exe)
            if d_exe.exists():
                desktop_exe = str(d_exe)
            elif c_gpt.exists():
                desktop_exe = str(c_gpt)
    except Exception:
        pass

    return codex_exe, desktop_exe


def discover_environment(
    custom_codex_home: str = "",
    custom_codex_exe: str = "",
) -> CodexEnvironment:
    """自动识别当前电脑的 Codex 数据目录和可执行文件路径。"""
    if custom_codex_home and Path(custom_codex_home).exists():
        codex_home = Path(custom_codex_home)
    else:
        env_home = os.environ.get("CODEX_HOME", "").strip()
        codex_home = Path(env_home) if env_home else (Path.home() / ".codex")

    codex_exe = custom_codex_exe.strip() if custom_codex_exe and Path(custom_codex_exe).exists() else ""
    desktop_exe = ""

    if not codex_exe:
        p_codex, p_desktop = _find_windows_codex_from_processes()
        codex_exe = p_codex or codex_exe
        desktop_exe = p_desktop or desktop_exe

    if not codex_exe or not desktop_exe:
        a_codex, a_desktop = _find_windows_codex_from_appx()
        codex_exe = codex_exe or a_codex
        desktop_exe = desktop_exe or a_desktop

    if not codex_exe:
        # 兜底：PATH / WindowsApps / VS Code 扩展内置 codex.exe
        which_codex = shutil.which("codex")
        if which_codex:
            codex_exe = which_codex
        else:
            vscode_exts = sorted(
                (Path.home() / ".vscode" / "extensions").glob("openai.chatgpt-*/bin/windows-x86_64/codex.exe"),
                reverse=True,
            )
            if vscode_exts:
                codex_exe = str(vscode_exts[0])

    return CodexEnvironment(
        codex_home=str(codex_home),
        codex_exe=codex_exe,
        desktop_app_exe=desktop_exe,
        goals_db_exists=(codex_home / "goals_1.sqlite").exists(),
        detected_machine_name=socket.gethostname(),
    )
