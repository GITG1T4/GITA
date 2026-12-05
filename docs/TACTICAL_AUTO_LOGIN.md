# Tactical automatic session recovery

The attendance job runs every 15 minutes from 04:00 through 14:00 WIB.
It checks the saved session and only starts recovery when the result is
`needs_login`. Network failures or an unknown page never trigger login.

Recovery is opt-in with `TACTICAL_AUTO_LOGIN_ENABLED=true`. Keep it false
until a controlled login test is authorized. `TACTICAL_OCR_ENGINE=rapidocr`
uses an isolated worker process, one CPU thread and a 45-second timeout.
Install its dependencies separately:

    python -m pip install --target .runtime/tactical_ocr -r requirements-tactical-ocr.txt

OCR must agree at two image scales with confidence >= 0.95. Otherwise stop.
This threshold is a guard, not proof that the CAPTCHA is correct.

The existing Telethon HCM relay must be authorized and its allowlists must
include the Tactical NIK and TACTICALPRO. Both processes must use the same
working directory and `TACTICAL_OTP_INBOX_DIR` (default
`sessions/tactical_otp`). The relay verifies the sender before handing off
an OTP. The handoff requires a current request, matching NIK/application,
a message newer than the request and at most a 180-second lifetime.
Only one OTP is consumed. Files have private permissions on Linux.

Recovery waits for OTP for 120 seconds and submits it once. A durable daily
guard stops recovery after one run, including when OCR preparation fails.
Manual `/tacticallogin` remains available for owner assistance. Investigate
before resetting `sessions/tactical_auto_attempt.json`.

Busy browser jobs defer by one minute, with one pending retry at a time.
Deferrals stop after 14:00. Monitor snapshot freshness separately: failure
to synchronize is not evidence that a technician was absent.
