import unittest
from hcm_otp import parse_hcm_otp


class HcmOtpTests(unittest.TestCase):
    def test_current_hcm_format(self):
        self.assertEqual(parse_hcm_otp("OTP HCM\nNIK: 12345678\nAplikasi: TACTICALPRO\nOTP: 654321"),
                         ("12345678", "TACTICALPRO", "654321"))

    def test_does_not_use_nik_as_otp(self):
        self.assertIsNone(parse_hcm_otp("NIK: 123456\nAplikasi: TACTICALPRO"))

    def test_requires_exact_six_digits(self):
        self.assertIsNone(parse_hcm_otp("NIK: 12345678\nAplikasi: TACTICALPRO\nOTP: 1234567"))
