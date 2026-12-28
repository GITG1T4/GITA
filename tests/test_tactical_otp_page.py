import asyncio
from functools import partial

import pytest
from playwright.async_api import async_playwright

import gita.clients.tactical as tactical
from gita.clients.tactical import TacticalLoginSession, TacticalOtpPageError

OTP_URL = 'https://tacticalpro.co.id/auth/otp'
LATE_FIELD = "<body>Memuat<script>setTimeout(()=>{document.body.innerHTML='<input name=otp>'},600)</script></body>"


async def nothing(*args, **options):
    return None


async def run_on_page(tmp_path, html, action):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page()
        await page.route('**/*', lambda route: route.fulfill(content_type='text/html', body=html))
        await page.goto(OTP_URL)
        session = TacticalLoginSession(login_url='', otp_url='', username='u', password='p',
                                       storage_state_path=tmp_path / 's.json', screenshot_dir=tmp_path)
        session.page = page
        session._fill_captcha = session._click_text = session._wait_after_submit = nothing
        try:
            return await action(session)
        finally:
            await browser.close()


def submit(name, code, session):
    return getattr(session, name)(code)


@pytest.mark.parametrize('html,status', [
    ('<body><input name="otp"></body>', 'otp_required'),
    ('<body>' + '<input maxlength="1">' * 6 + '</body>', 'otp_required'),
    (LATE_FIELD, 'otp_required'),
    ('<body>SSO Error Timeout</body>', 'sso_timeout'),
])
def test_captcha_step_reports_what_the_otp_page_shows(tmp_path, html, status):
    result = asyncio.run(run_on_page(tmp_path, html, partial(submit, 'submit_captcha', 'ABC')))
    assert result.status == status


@pytest.mark.parametrize('step,code', [('submit_captcha', 'ABC'), ('submit_otp', '123456')])
def test_otp_page_without_field_stops_with_clear_reason(monkeypatch, caplog, tmp_path, step, code):
    monkeypatch.setattr(tactical, 'OTP_FIELD_TIMEOUT_MS', 300)
    html = '<body><input type="hidden" name="otp">Nama Rahasia</body>'
    with pytest.raises(TacticalOtpPageError, match='tanpa kolom isian'):
        asyncio.run(run_on_page(tmp_path, html, partial(submit, step, code)))
    assert "'path': '/auth/otp'" in caplog.text and 'Nama Rahasia' not in caplog.text


def test_expired_page_is_reported_before_otp_is_typed(tmp_path):
    result = asyncio.run(run_on_page(tmp_path, '<body>SSO Error Timeout</body>', partial(submit, 'submit_otp', '123456')))
    assert result.status == 'sso_timeout'
