# SnipatCodex · Codex Goal 后台守护与自动续跑助手

面向 **OpenAI Codex Windows 独立桌面客户端** 的轻量级后台守护工具，支持打包为免安装单文件 `.exe` 直接拷贝到任意 Windows 电脑双击运行。

## 核心功能

1. **后台无侵入监测 Goal**：以 SQLite 只读 URI 模式实时监测本机 `%USERPROFILE%\.codex\goals_1.sqlite` 与会话状态，不锁库、不影响 Codex 正常运行。
2. **需人工操作时邮件提醒**：当 Goal 变为 `blocked`、等待命令/文件权限审批或 Codex 提问等待输入时，自动发送带电脑名与详细原因的 HTML 邮件提醒（内置 QQ / 163 / 126 / Gmail / Outlook / 企业邮箱一键模板与 30 秒授权码图文指引）。
3. **小白新手友好 GUI + 系统托盘**：现代卡片式中文界面，关闭窗口自动缩入右下角系统托盘持续后台守护，支持开机自启。
4. **额度恢复后自动点击 Start / 恢复按钮续跑**：当 Goal 因额度不足进入 `usage_limited` 时，精准读取 Codex 官方 5 小时 / 周额度重置时间并倒计时，额度恢复后自动唤醒 Codex 窗口并按 **Windows UIA 控件识别点击 → 校准相对坐标保底 → Codex 官方协议兜底** 三重策略自动恢复任务。

## 完整使用说明

👉 请查阅详细的小白零门槛手册：**[用户使用说明书（docs/USER_GUIDE.md）](docs/USER_GUIDE.md)**

## 快速开发与打包

```powershell
# 安装依赖
pip install -r requirements.txt

# 运行单元测试
python -m unittest discover -s tests -v

# 启动图形界面
python main.py

# 一键打包为单文件免安装 dist\SnipatCodex.exe
.\build_exe.ps1
```
