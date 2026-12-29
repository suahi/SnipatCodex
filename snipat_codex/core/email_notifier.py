"""新手友好的 SMTP 邮件通知服务（内置国内/国际主流邮箱预设与中文错误诊断）。"""

from __future__ import annotations

import html
import smtplib
import socket
import ssl
from dataclasses import dataclass
from datetime import datetime
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

from snipat_codex.config_manager import decrypt_secret
from snipat_codex.models import EmailConfig, GoalSnapshot


@dataclass(frozen=True)
class EmailProviderPreset:
    key: str
    display_name: str
    smtp_host: str
    smtp_port: int
    use_ssl: bool
    use_starttls: bool
    guide_title: str
    guide_steps: tuple[str, ...]


EMAIL_PROVIDER_PRESETS: dict[str, EmailProviderPreset] = {
    "qq": EmailProviderPreset(
        key="qq",
        display_name="QQ 邮箱（推荐，30秒配置）",
        smtp_host="smtp.qq.com",
        smtp_port=465,
        use_ssl=True,
        use_starttls=False,
        guide_title="如何获取 QQ 邮箱授权码（3 步）",
        guide_steps=(
            "1. 用电脑浏览器登录 QQ 邮箱网页版（mail.qq.com），点击顶部【设置】→【账户】。",
            "2. 向下滚动找到「POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV服务」，点击开启「POP3/SMTP服务」。",
            "3. 按页面提示用手机微信/短信验证后，会生成一串 16 位英文字母「授权码」，复制并粘贴到本软件密码框即可（注意：不是 QQ 登录密码！）。",
        ),
    ),
    "163": EmailProviderPreset(
        key="163",
        display_name="163 网易邮箱",
        smtp_host="smtp.163.com",
        smtp_port=465,
        use_ssl=True,
        use_starttls=False,
        guide_title="如何获取 163 网易邮箱授权码（3 步）",
        guide_steps=(
            "1. 登录网易 163 邮箱网页版（mail.163.com），点击顶部【设置】→【POP3/SMTP/IMAP】。",
            "2. 开启「IMAP/SMTP服务」或「POP3/SMTP服务」。",
            "3. 点击【新增授权密码】，短信验证后复制生成的授权码填入本软件密码框。",
        ),
    ),
    "126": EmailProviderPreset(
        key="126",
        display_name="126 网易邮箱",
        smtp_host="smtp.126.com",
        smtp_port=465,
        use_ssl=True,
        use_starttls=False,
        guide_title="如何获取 126 网易邮箱授权码（3 步）",
        guide_steps=(
            "1. 登录网易 126 邮箱网页版（mail.126.com），进入【设置】→【POP3/SMTP/IMAP】。",
            "2. 开启「POP3/SMTP服务」。",
            "3. 新增授权密码并复制粘贴到本软件密码框即可。",
        ),
    ),
    "gmail": EmailProviderPreset(
        key="gmail",
        display_name="Gmail（需 Google 应用专用密码）",
        smtp_host="smtp.gmail.com",
        smtp_port=465,
        use_ssl=True,
        use_starttls=False,
        guide_title="如何获取 Gmail 应用专用密码（3 步）",
        guide_steps=(
            "1. 访问 myaccount.google.com/security，确认已开启「两步验证」。",
            "2. 在顶部搜索框搜索「应用专用密码（App passwords）」并进入。",
            "3. 输入名称如 SnipatCodex 点击创建，复制生成的 16 位密码（去掉空格或直接粘贴）填入本软件。",
        ),
    ),
    "outlook": EmailProviderPreset(
        key="outlook",
        display_name="Outlook / Hotmail 邮箱",
        smtp_host="smtp-mail.outlook.com",
        smtp_port=587,
        use_ssl=False,
        use_starttls=True,
        guide_title="Outlook 邮箱配置说明",
        guide_steps=(
            "1. 在 Outlook 网页版【设置】→【邮件】→【同步电子邮件】中确认启用 POP/SMTP。",
            "2. 如果开启了双重验证，请前往微软账户安全页生成「应用密码」后填入本软件。",
            "3. 服务器已自动设为 smtp-mail.outlook.com（端口 587，STARTTLS）。",
        ),
    ),
    "qq_exmail": EmailProviderPreset(
        key="qq_exmail",
        display_name="腾讯企业邮箱",
        smtp_host="smtp.exmail.qq.com",
        smtp_port=465,
        use_ssl=True,
        use_starttls=False,
        guide_title="腾讯企业邮箱配置说明",
        guide_steps=(
            "1. 登录腾讯企业邮网页版，进入【设置】→【微信绑定】/【客户端设置】。",
            "2. 若开启了安全登录，请点击「生成客户端专用密码」并粘贴到本软件密码框。",
        ),
    ),
    "aliyun": EmailProviderPreset(
        key="aliyun",
        display_name="阿里邮箱 / 阿里企业邮",
        smtp_host="smtp.qiye.aliyun.com",
        smtp_port=465,
        use_ssl=True,
        use_starttls=False,
        guide_title="阿里邮箱配置说明",
        guide_steps=(
            "1. 个人阿里邮箱请把服务器改为 smtp.aliyun.com，企业邮箱保持 smtp.qiye.aliyun.com。",
            "2. 在邮箱安全设置中开启三方客户端安全密码后，将生成的密码填入本软件。",
        ),
    ),
    "custom": EmailProviderPreset(
        key="custom",
        display_name="自定义 SMTP 邮箱服务器",
        smtp_host="",
        smtp_port=465,
        use_ssl=True,
        use_starttls=False,
        guide_title="自定义 SMTP 说明",
        guide_steps=(
            "1. 向你的邮箱服务商查询 SMTP 服务器地址与端口（常见为 SSL 465 或 STARTTLS 587）。",
            "2. 填入发件邮箱、SMTP 密码/授权码以及接收提醒的邮箱地址。",
            "3. 点击「发送测试邮件」确认连通性。",
        ),
    ),
}


def translate_smtp_error(exc: Exception) -> str:
    """将底层 SMTP 异常翻译为小白一眼看懂的中文排查提示。"""
    msg = str(exc)
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return (
            "邮箱账号或授权码验证失败（错误 535）。\n"
            "常见原因：QQ / 163 / Gmail 邮箱不能填平时登录网页的密码，"
            "请确认已开启 POP3/SMTP 服务并粘贴 16 位「授权码 / 应用专用密码」。"
        )
    if isinstance(exc, smtplib.SMTPConnectError):
        return f"无法连接到邮件服务器（{msg}）。请检查网络是否通畅，或检查 SMTP 地址和端口是否正确。"
    if isinstance(exc, socket.gaierror):
        return "无法解析邮件服务器域名，请检查网络连接或 SMTP 服务器地址是否拼写错误。"
    if isinstance(exc, TimeoutError) or "timed out" in msg.lower():
        return "连接邮件服务器超时（12 秒）。如果正在使用 Gmail / Outlook，请检查网络代理设置或尝试切换国内邮箱（如 QQ/163）。"
    if isinstance(exc, ssl.SSLError):
        return (
            "SSL 加密握手失败（已自动尝试 465 SSL、587 STARTTLS 与兼容 TLS 均未连通）。\n"
            "常见原因：当前电脑开启了代理 TUN 模式、杀毒软件邮件/HTTPS 扫描或公司防火墙拦截了外发 SMTP 端口。\n"
            f"底层详情：{msg}"
        )
    return f"邮件发送失败：{msg}"


def _build_ssl_context(*, strict: bool = True) -> ssl.SSLContext:
    """构建跨电脑高兼容 SSL 上下文：同时加载 Windows 系统证书与打包内置 certifi 根证书。"""
    if strict:
        ctx = ssl.create_default_context()
        try:
            import certifi  # type: ignore

            cafile = certifi.where()
            if cafile:
                ctx.load_verify_locations(cafile=cafile)
        except Exception:
            pass
    else:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
        except Exception:
            pass

    ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0)
    return ctx


def _smtp_send_once(
    *,
    host: str,
    port: int,
    use_ssl: bool,
    use_starttls: bool,
    sender: str,
    password: str,
    recipient: str,
    raw_message: str,
    strict_tls: bool,
) -> None:
    context = _build_ssl_context(strict=strict_tls)
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=12, context=context) as server:
            server.login(sender, password)
            server.sendmail(sender, [recipient], raw_message)
    else:
        with smtplib.SMTP(host, port, timeout=12) as server:
            server.ehlo()
            if use_starttls:
                server.starttls(context=context)
                server.ehlo()
            server.login(sender, password)
            server.sendmail(sender, [recipient], raw_message)


def render_alert_html(
    *,
    subject_title: str,
    badge_text: str,
    badge_color: str,
    goal: GoalSnapshot,
    detail: str,
    machine_name: str,
    occurred_at: str,
) -> str:
    """生成清晰美观的 HTML 提醒邮件正文。"""
    safe_title = html.escape(subject_title)
    safe_badge = html.escape(badge_text)
    safe_goal_name = html.escape(goal.display_name)
    safe_objective = html.escape(goal.objective_preview)
    safe_detail = html.escape(detail).replace("\n", "<br>")
    safe_cwd = html.escape(goal.cwd or "未记录")
    safe_machine = html.escape(machine_name)
    safe_time = html.escape(occurred_at)
    safe_tid = html.escape(goal.thread_id)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<body style="margin:0;padding:24px;background:#f4f6f9;font-family:'Microsoft YaHei','Segoe UI',Arial,sans-serif;color:#1f2937;">
  <div style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:14px;overflow:hidden;box-shadow:0 4px 18px rgba(0,0,0,0.06);border:1px solid #e5e7eb;">
    <div style="background:#111827;padding:20px 24px;color:#ffffff;">
      <div style="font-size:12px;letter-spacing:0.5px;opacity:0.75;">SnipatCodex · Codex Goal 后台守护提醒</div>
      <h2 style="margin:8px 0 0 0;font-size:20px;font-weight:600;">{safe_title}</h2>
    </div>
    <div style="padding:24px;">
      <div style="margin-bottom:16px;">
        <span style="display:inline-block;padding:4px 12px;border-radius:999px;font-size:13px;font-weight:600;background:{badge_color};color:#ffffff;">{safe_badge}</span>
        <span style="margin-left:10px;font-size:13px;color:#6b7280;">电脑：{safe_machine}</span>
      </div>

      <div style="background:#fff7ed;border-left:4px solid {badge_color};padding:14px 16px;border-radius:6px;margin-bottom:20px;line-height:1.65;font-size:14px;color:#374151;">
        <strong style="display:block;margin-bottom:4px;color:#111827;">需要关注的详情：</strong>
        {safe_detail}
      </div>

      <table style="width:100%;border-collapse:collapse;font-size:14px;">
        <tr>
          <td style="padding:8px 0;color:#6b7280;width:96px;vertical-align:top;">Goal 名称</td>
          <td style="padding:8px 0;color:#111827;font-weight:600;">{safe_goal_name}</td>
        </tr>
        <tr>
          <td style="padding:8px 0;color:#6b7280;vertical-align:top;">目标摘要</td>
          <td style="padding:8px 0;color:#374151;line-height:1.5;">{safe_objective}</td>
        </tr>
        <tr>
          <td style="padding:8px 0;color:#6b7280;vertical-align:top;">项目目录</td>
          <td style="padding:8px 0;color:#374151;font-family:Consolas,monospace;font-size:13px;">{safe_cwd}</td>
        </tr>
        <tr>
          <td style="padding:8px 0;color:#6b7280;vertical-align:top;">触发时间</td>
          <td style="padding:8px 0;color:#374151;">{safe_time}</td>
        </tr>
        <tr>
          <td style="padding:8px 0;color:#6b7280;vertical-align:top;">会话 ID</td>
          <td style="padding:8px 0;color:#6b7280;font-family:Consolas,monospace;font-size:12px;">{safe_tid}</td>
        </tr>
      </table>

      <div style="margin-top:24px;padding-top:16px;border-top:1px solid #f3f4f6;font-size:12px;color:#9ca3af;">
        提示：请尽快回到电脑 <strong>{safe_machine}</strong> 的 OpenAI Codex 客户端处理，处理完成后 Goal 将自动继续执行。
      </div>
    </div>
  </div>
</body>
</html>"""


class EmailNotifier:
    """负责验证 SMTP 配置与发送提醒邮件。"""

    def send_html_email(
        self,
        email_cfg: EmailConfig,
        *,
        subject: str,
        html_body: str,
        plain_body: str = "",
        plaintext_password_override: str | None = None,
    ) -> tuple[bool, str]:
        sender = email_cfg.sender_email.strip()
        recipient = (email_cfg.recipient_email or email_cfg.sender_email).strip()
        host = email_cfg.smtp_host.strip()
        port = int(email_cfg.smtp_port or 465)
        password = (
            plaintext_password_override
            if plaintext_password_override is not None
            else decrypt_secret(email_cfg.encrypted_password)
        ).strip()

        if not host:
            return False, "请先填写 SMTP 邮件服务器地址。"
        if not sender or "@" not in sender:
            return False, "请填写正确的发件人邮箱地址。"
        if not recipient or "@" not in recipient:
            return False, "请填写正确的收件人邮箱地址。"
        if not password:
            return False, "请填写邮箱授权码（或 SMTP 密码）。"

        msg = MIMEMultipart("alternative")
        msg["Subject"] = Header(subject, "utf-8")
        msg["From"] = formataddr((str(Header("SnipatCodex 守护助手", "utf-8")), sender))
        msg["To"] = recipient

        if plain_body:
            msg.attach(MIMEText(plain_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        raw_message = msg.as_string()
        # 构造自动降级尝试序列：
        # 1. 首选用户配置（严格证书校验：系统根证书 + certifi）
        # 2. 若 465 SSL 握手失败，自动尝试 587 STARTTLS（严格校验，绕过封锁/干扰 465 的代理与防火墙）
        # 3. 若遇杀毒软件/网关 SSL 扫描或系统根证书异常，自动回退兼容 TLS（先原端口，再 587 STARTTLS）
        attempts: list[tuple[int, bool, bool, bool, str]] = [
            (port, email_cfg.use_ssl, email_cfg.use_starttls, True, f"{port}/{'SSL' if email_cfg.use_ssl else 'STARTTLS'}"),
        ]
        can_try_587 = email_cfg.use_ssl and port == 465 and host.lower() in (
            "smtp.qq.com",
            "smtp.exmail.qq.com",
            "smtp.gmail.com",
            "smtp.163.com",
            "smtp.126.com",
            "smtp.qiye.aliyun.com",
            "smtp.aliyun.com",
        )
        if can_try_587:
            attempts.append((587, False, True, True, "587/STARTTLS"))
        attempts.append(
            (port, email_cfg.use_ssl, email_cfg.use_starttls, False, f"{port}/兼容TLS")
        )
        if can_try_587:
            attempts.append((587, False, True, False, "587/STARTTLS兼容TLS"))

        last_exc: Exception | None = None
        for idx, (try_port, try_ssl, try_tls, strict_tls, label) in enumerate(attempts):
            try:
                _smtp_send_once(
                    host=host,
                    port=try_port,
                    use_ssl=try_ssl,
                    use_starttls=try_tls,
                    sender=sender,
                    password=password,
                    recipient=recipient,
                    raw_message=raw_message,
                    strict_tls=strict_tls,
                )
                suffix = f"（已自动切换 {label} 通道）" if idx > 0 else ""
                return True, f"邮件已成功发送至 {recipient}{suffix}"
            except smtplib.SMTPAuthenticationError as exc:
                # 账号或授权码错误直接返回，无需继续换端口尝试
                return False, translate_smtp_error(exc)
            except Exception as exc:
                last_exc = exc
                continue

        assert last_exc is not None
        return False, translate_smtp_error(last_exc)

    def send_goal_alert(
        self,
        email_cfg: EmailConfig,
        *,
        event_kind: str,
        title: str,
        detail: str,
        goal: GoalSnapshot,
        machine_name: str = "",
    ) -> tuple[bool, str]:
        host_name = machine_name or socket.gethostname()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        badge_map = {
            "human_action": ("需要人工介入", "#dc2626"),
            "quota_limited": ("额度不足暂停", "#d97706"),
            "quota_resumed": ("额度已恢复续跑", "#16a34a"),
            "goal_complete": ("Goal 已完成", "#2563eb"),
        }
        badge_text, badge_color = badge_map.get(event_kind, ("状态提醒", "#4b5563"))
        subject = f"【Codex 提醒 · {host_name}】{title} - {goal.display_name[:30]}"
        html_body = render_alert_html(
            subject_title=title,
            badge_text=badge_text,
            badge_color=badge_color,
            goal=goal,
            detail=detail,
            machine_name=host_name,
            occurred_at=now_str,
        )
        plain_body = (
            f"{title}\n"
            f"电脑：{host_name}\n"
            f"Goal：{goal.display_name}\n"
            f"详情：{detail}\n"
            f"项目目录：{goal.cwd}\n"
            f"时间：{now_str}\n"
        )
        return self.send_html_email(
            email_cfg,
            subject=subject,
            html_body=html_body,
            plain_body=plain_body,
        )

    def send_test_email(
        self,
        email_cfg: EmailConfig,
        *,
        plaintext_password_override: str | None = None,
    ) -> tuple[bool, str]:
        host_name = socket.gethostname()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        dummy_goal = GoalSnapshot(
            thread_id="test-connection",
            goal_id="test-goal",
            objective="这是一封测试提醒邮件，说明你的邮箱提醒通道已经配置成功！",
            status="active",  # type: ignore[arg-type]
            thread_title="邮箱连通性测试任务",
            cwd="（本邮件由 SnipatCodex 测试按钮触发）",
        )
        html_body = render_alert_html(
            subject_title="恭喜！邮箱提醒配置成功",
            badge_text="测试成功",
            badge_color="#16a34a",
            goal=dummy_goal,
            detail="当你电脑上的 Codex Goal 遇到需要人工审批、提问或受阻步骤时，你会立刻收到类似这样的提醒邮件。",
            machine_name=host_name,
            occurred_at=now_str,
        )
        return self.send_html_email(
            email_cfg,
            subject=f"【SnipatCodex 测试成功 · {host_name}】邮箱提醒通道已打通",
            html_body=html_body,
            plain_body=f"SnipatCodex 邮箱测试成功！电脑：{host_name}，时间：{now_str}",
            plaintext_password_override=plaintext_password_override,
        )
