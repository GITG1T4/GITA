from datetime import datetime

from flask import Flask, request, session

from gita.shared.timezone import LOCAL_TIMEZONE

TELEGRAM_LAYOUT_PREFIX = "/miniapp/"


def install(app: Flask, auth_enabled: bool = False) -> None:
    @app.context_processor
    def inject_layout_defaults() -> dict[str, object]:
        today = datetime.now(LOCAL_TIMEZONE)
        signed_in = session.get("web_authenticated") is True
        return {
            "layout_bare": request.path.startswith(TELEGRAM_LAYOUT_PREFIX) or (auth_enabled and not signed_in),
            "app_title": "GITA",
            "target_label": today.strftime("%d/%m/%Y"),
            "selected_date_value": today.strftime("%Y-%m-%d"),
            "selected_month_value": today.strftime("%Y-%m"),
        }
