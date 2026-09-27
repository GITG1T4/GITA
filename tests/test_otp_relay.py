import unittest

from otp_relay import parse_otp_message


class OtpRelayParsingTests(unittest.TestCase):
    def test_parses_legacy_hcm_format(self):
        self.assertEqual(
            parse_otp_message(
                "OTP Code untuk NIK : 88250008 dengan Aplikasi : TACTICALPRO\n559503"
            ),
            ("88250008", "TACTICALPRO", "559503"),
        )

    def test_parses_kpro_verification_format(self):
        self.assertEqual(
            parse_otp_message(
                "🔐 OTP HCM TELKOM AKSES\n\nNIK: 88250008\n"
                "Aplikasi: TACTICALPRO\nOTP: 559503"
            ),
            ("88250008", "TACTICALPRO", "559503"),
        )

    def test_rejects_incomplete_message(self):
        self.assertIsNone(parse_otp_message("NIK: 88250008\nAplikasi: TACTICALPRO"))


if __name__ == "__main__":
    unittest.main()
