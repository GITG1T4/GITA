import inspect

import bot


def test_tactical_captcha_delivery_has_bounded_retry():
    source = inspect.getsource(bot.send_tactical_captcha_photo)

    assert "for attempt in range(2)" in source
    assert "except TelegramError" in source
    assert "await asyncio.sleep(2)" in source


def test_failed_captcha_delivery_always_closes_browser_session():
    source = inspect.getsource(bot.abort_tactical_session_after_delivery_failure)

    assert "await cleanup_tactical_session(session_key)" in source
    assert 'context.user_data.pop("tactical_session_id", None)' in source
    assert "return ConversationHandler.END" in source


def test_all_tactical_captcha_paths_use_resilient_sender():
    source = "\n".join(
        [
            inspect.getsource(bot.tactical_login_command),
            inspect.getsource(bot.tactical_captcha_input),
            inspect.getsource(bot.tactical_otp_input),
        ]
    )

    assert source.count("send_tactical_captcha_photo(") == 3
    assert source.count("abort_tactical_session_after_delivery_failure(") == 3
