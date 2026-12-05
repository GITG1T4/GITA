"""Parse HCM messages without mixing account numbers with verification codes."""
import re


def parse_hcm_otp(text):
    nik = re.search(r"\bNIK\s*:\s*(\d+)\b", text or "", re.I)
    app = re.search(r"\bAplikasi\s*:\s*([^\r\n]+)", text or "", re.I)
    otp = re.search(r"\bOTP\s*:\s*(\d{6})\b", text or "", re.I)
    if nik and app and otp:
        return nik[1], app[1].strip().upper(), otp[1]
    return None
