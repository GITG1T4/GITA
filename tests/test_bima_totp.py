import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from bima_client import generate_totp_code
import bot


class BimaTotpTests(unittest.TestCase):
    def test_generates_rfc6238_code(self):
        self.assertEqual(
            generate_totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", timestamp=59),
            "287082",
        )

    def test_accepts_otpauth_uri(self):
        self.assertEqual(
            generate_totp_code(
                "otpauth://totp/BIMA?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
                timestamp=59,
            ),
            "287082",
        )

    def test_rejects_blank_secret(self):
        with self.assertRaises(ValueError):
            generate_totp_code("")

    def test_auto_login_submits_generated_totp_once(self):
        session = Mock()
        session.start = AsyncMock(return_value=bot.BimaAuthResult("otp_required"))
        session.submit_otp = AsyncMock(return_value=bot.BimaAuthResult("success"))
        session.close = AsyncMock()
        with (
            patch.object(bot, "BIMA_AUTO_LOGIN_ENABLED", True),
            patch.object(bot, "BIMA_TOTP_SECRET", "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"),
            patch.object(bot, "BIMA_AUTO_LOGIN_LAST_ATTEMPT", 0.0),
            patch.object(bot, "BimaLoginSession", return_value=session),
        ):
            result = asyncio.run(bot.auto_login_bima_unlocked())
        self.assertEqual(result.status, "success")
        session.submit_otp.assert_awaited_once()
        session.close.assert_awaited_once_with(save_storage_state=True)


if __name__ == "__main__":
    unittest.main()
