import asyncio
import time

from tactical_otp_inbox import begin, cancel, consume


async def wait_for_otp(request, wait_seconds):
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        otp = consume(request)
        if otp:
            return otp
        await asyncio.sleep(2)
    return None


async def complete_login_automatically(
    session,
    result,
    read_captcha,
    otp_app,
    otp_nik,
    captcha_attempts=2,
    step_timeout_seconds=90,
    otp_wait_seconds=120,
):
    request = None
    try:
        for _ in range(captcha_attempts):
            if result.status != 'captcha_required' or not result.captcha_path:
                break
            try:
                captcha = await asyncio.to_thread(read_captcha, result.captcha_path)
            except RuntimeError:
                refresh_captcha = getattr(session, 'refresh_captcha', None)
                if refresh_captcha is None:
                    return result
                result = await asyncio.wait_for(refresh_captcha(), timeout=step_timeout_seconds)
                continue
            if request:
                cancel(request)
            request = begin(otp_nik, otp_app)
            result = await asyncio.wait_for(session.submit_captcha(captcha), timeout=step_timeout_seconds)
        if result.status == 'otp_required' and request:
            otp = await wait_for_otp(request, otp_wait_seconds)
            if otp:
                result = await asyncio.wait_for(session.submit_otp(otp), timeout=step_timeout_seconds)
        return result
    finally:
        if request:
            cancel(request)
