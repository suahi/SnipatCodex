"""SMTP 预设、中文错误翻译、HTML 渲染与 DPAPI 加密持久化测试。"""

from __future__ import annotations

import smtplib
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from snipat_codex.config_manager import ConfigManager, decrypt_secret, encrypt_secret
from snipat_codex.core.email_notifier import (
    EMAIL_PROVIDER_PRESETS,
    EmailNotifier,
    render_alert_html,
    translate_smtp_error,
)
from snipat_codex.models import AppConfig, EmailConfig, GoalSnapshot, GoalStatus


class TestEmailAndConfig(unittest.TestCase):
    def test_dpapi_secret_roundtrip_and_config_persistence(self) -> None:
        raw_auth_code = "abcd-efgh-ijkl-mnop"
        enc = encrypt_secret(raw_auth_code)
        self.assertNotEqual(enc, raw_auth_code)
        self.assertNotIn(raw_auth_code, enc)
        self.assertEqual(decrypt_secret(enc), raw_auth_code)

        with tempfile.TemporaryDirectory() as tmp:
            mgr = ConfigManager(Path(tmp) / "config.json")
            cfg = AppConfig()
            cfg.email.enabled = True
            cfg.email.provider = "qq"
            cfg.email.sender_email = "test@qq.com"
            cfg.email.encrypted_password = enc
            cfg.resume.calibrated_rel_x = 0.8123
            cfg.resume.calibrated_rel_y = 0.2456
            mgr.save(cfg)

            loaded = mgr.load()
            self.assertTrue(loaded.email.enabled)
            self.assertEqual(loaded.email.sender_email, "test@qq.com")
            self.assertEqual(decrypt_secret(loaded.email.encrypted_password), raw_auth_code)
            self.assertAlmostEqual(loaded.resume.calibrated_rel_x or 0.0, 0.8123, places=4)

    def test_presets_and_error_translation(self) -> None:
        for key in ("qq", "163", "126", "gmail", "outlook", "custom"):
            self.assertIn(key, EMAIL_PROVIDER_PRESETS)
        self.assertEqual(EMAIL_PROVIDER_PRESETS["qq"].smtp_host, "smtp.qq.com")
        self.assertEqual(EMAIL_PROVIDER_PRESETS["qq"].smtp_port, 465)

        auth_err = smtplib.SMTPAuthenticationError(535, b"Login fail")
        zh_msg = translate_smtp_error(auth_err)
        self.assertIn("授权码", zh_msg)

    def test_render_html_escapes_content(self) -> None:
        goal = GoalSnapshot(
            thread_id="tid-1",
            goal_id="gid-1",
            objective="修复 <script>alert(1)</script> 漏洞",
            status=GoalStatus.BLOCKED,
            thread_title="安全扫描 Goal",
            cwd=r"D:\work\demo",
        )
        html_out = render_alert_html(
            subject_title="等待权限审批",
            badge_text="需要人工介入",
            badge_color="#dc2626",
            goal=goal,
            detail="命令 <rm -rf> 待审批",
            machine_name="WORK-PC-01",
            occurred_at="2026-12-29 20:30:00",
        )
        self.assertIn("WORK-PC-01", html_out)
        self.assertNotIn("<script>", html_out)
        self.assertIn("&lt;script&gt;", html_out)

    def test_ssl_465_failure_auto_fallbacks_to_587_starttls(self) -> None:
        cfg = EmailConfig(
            enabled=True,
            provider="qq",
            smtp_host="smtp.qq.com",
            smtp_port=465,
            use_ssl=True,
            use_starttls=False,
            sender_email="u@qq.com",
            recipient_email="u@qq.com",
        )
        calls: list[tuple[int, bool, bool, bool]] = []

        def fake_send(**kwargs):
            calls.append((kwargs["port"], kwargs["use_ssl"], kwargs["use_starttls"], kwargs["strict_tls"]))
            if kwargs["port"] == 465:
                raise ssl.SSLError("CERTIFICATE_VERIFY_FAILED")

        notifier = EmailNotifier()
        with patch("snipat_codex.core.email_notifier._smtp_send_once", side_effect=fake_send):
            ok, msg = notifier.send_html_email(
                cfg,
                subject="test",
                html_body="<p>hi</p>",
                plaintext_password_override="dummy-auth-code",
            )
        self.assertTrue(ok)
        self.assertIn("587/STARTTLS", msg)
        self.assertEqual(calls, [(465, True, False, True), (587, False, True, True)])


if __name__ == "__main__":
    unittest.main()
