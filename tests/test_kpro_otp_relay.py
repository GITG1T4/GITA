from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

import bot
import kpro_otp_relay as relay
from telegram.ext import ApplicationHandlerStop


class KproOtpRelayTests(TestCase):
    def test_extracts_only_recognized_kpro_otp_formats(self):
        self.assertEqual(relay.extract_otp("Your OTP Code is 881060 this is valid until 12:59 WIB"), "881060")
        self.assertEqual(relay.extract_otp("OTP: 712495"), "712495")
        self.assertIsNone(relay.extract_otp("kode acak 881060"))

    def test_session_id_and_expiry_are_bounded(self):
        now = datetime(2026, 9, 29, tzinfo=timezone.utc)
        self.assertEqual(relay.validate_session_id("a" * 12), "a" * 12)
        self.assertIsNone(relay.validate_session_id("short"))
        session = relay.make_session("x" * 12, "https://n8n.example/webhook-waiting/a", now=now, ttl_seconds=300)
        self.assertTrue(relay.session_is_active(session, now=now + timedelta(seconds=299)))
        self.assertFalse(relay.session_is_active(session, now=now + timedelta(seconds=300)))

    def test_reads_original_forwarded_bot_username_only(self):
        message = SimpleNamespace(
            forward_origin=SimpleNamespace(sender_user=SimpleNamespace(username="KPROVerification_NewBot"))
        )
        self.assertEqual(relay.forwarded_source_username(message), "kproverification_newbot")
        self.assertEqual(relay.forwarded_source_username(SimpleNamespace(forward_origin=None)), "")

    def test_deliver_otp_uses_header_auth_without_exposing_otp(self):
        config = relay.KproOtpRelayConfig(True, "source", "https://n8n.example", 300)
        response = Mock(ok=True)
        with patch.object(relay.requests, "post", return_value=response) as post:
            relay.deliver_otp(
                config,
                relay.make_session("session-123456", "https://n8n.example/webhook-waiting/a", now=relay.utc_now(), ttl_seconds=300),
                "881060",
            )
        self.assertNotIn("headers", post.call_args.kwargs)
        self.assertEqual(post.call_args.kwargs["json"], {"session_id": "session-123456", "otp": "881060"})

    def test_deliver_otp_rejects_missing_webhook_configuration(self):
        with self.assertRaisesRegex(RuntimeError, "belum dikonfigurasi"):
            relay.deliver_otp(
                relay.KproOtpRelayConfig(True, "source", "", 300),
                relay.make_session("session-123456", "https://n8n.example/webhook-waiting/a", now=relay.utc_now(), ttl_seconds=300),
                "881060",
            )

    def test_callback_url_is_limited_to_configured_n8n_wait_host(self):
        allowed = "https://n8n.telkomakses-borneo.id"
        self.assertEqual(
            relay.validate_callback_url("https://n8n.telkomakses-borneo.id/webhook-waiting/abc", n8n_base_url=allowed),
            "https://n8n.telkomakses-borneo.id/webhook-waiting/abc",
        )
        self.assertIsNone(relay.validate_callback_url("https://evil.example/webhook-waiting/abc", n8n_base_url=allowed))


class KproOtpRelayHandlerTests(IsolatedAsyncioTestCase):
    async def test_forwarded_kpro_otp_is_delivered_once_then_session_is_cleared(self):
        message = SimpleNamespace(
            text="Your OTP Code is 881060 this is valid until 12:59 WIB",
            caption=None,
            forward_origin=SimpleNamespace(sender_user=SimpleNamespace(username="kproverification_newbot")),
            reply_text=AsyncMock(),
        )
        update = SimpleNamespace(
            effective_message=message,
            effective_chat=SimpleNamespace(type="private"),
        )
        context = SimpleNamespace(
            user_data={
                "kpro_otp_relay_session": relay.make_session(
                    "session-123456", "https://n8n.example/webhook-waiting/a", now=relay.utc_now(), ttl_seconds=300
                )
            }
        )
        config = relay.KproOtpRelayConfig(True, "kproverification_newbot", "https://n8n.example", 300)
        deliver = Mock()
        with (
            patch.object(bot, "is_primary_owner_user", return_value=True),
            patch.object(bot, "load_kpro_otp_relay_config", return_value=config),
            patch.object(bot, "deliver_kpro_relay_otp", deliver),
        ):
            with self.assertRaises(ApplicationHandlerStop):
                await bot.kpro_otp_relay_forwarded_message(update, context)
        delivered_session = deliver.call_args.args[1]
        self.assertEqual(delivered_session.session_id, "session-123456")
        self.assertEqual(deliver.call_args.args[2], "881060")
        self.assertNotIn("kpro_otp_relay_session", context.user_data)
        message.reply_text.assert_awaited_once()

    async def test_untrusted_forward_does_not_deliver_or_consume_session(self):
        message = SimpleNamespace(
            text="Your OTP Code is 881060 this is valid until 12:59 WIB",
            caption=None,
            forward_origin=SimpleNamespace(sender_user=SimpleNamespace(username="other_bot")),
            reply_text=AsyncMock(),
        )
        update = SimpleNamespace(
            effective_message=message,
            effective_chat=SimpleNamespace(type="private"),
        )
        session = relay.make_session("session-123456", "https://n8n.example/webhook-waiting/a", now=relay.utc_now(), ttl_seconds=300)
        context = SimpleNamespace(user_data={"kpro_otp_relay_session": session})
        config = relay.KproOtpRelayConfig(True, "kproverification_newbot", "https://n8n.example", 300)
        deliver = Mock()
        with (
            patch.object(bot, "is_primary_owner_user", return_value=True),
            patch.object(bot, "load_kpro_otp_relay_config", return_value=config),
            patch.object(bot, "deliver_kpro_relay_otp", deliver),
        ):
            await bot.kpro_otp_relay_forwarded_message(update, context)
        deliver.assert_not_called()
        self.assertIs(context.user_data["kpro_otp_relay_session"], session)
        message.reply_text.assert_not_awaited()
