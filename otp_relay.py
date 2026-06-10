from __future__ import annotations

import asyncio
import logging
import os
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import requests
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.errors import PasswordHashInvalidError


ROOT_DIR = Path(__file__).resolve().parent
OTP_PATTERN = re.compile(
    r"OTP\s+Code\s+untuk\s+NIK\s*:\s*(?P<nik>\d+)"
    r"\s+dengan\s+Aplikasi\s*:\s*(?P<app>[^\r\n]+?)"
    r"(?:\r?\n|\s)+(?P<otp>\d{4,8})\b",
    re.IGNORECASE,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
LOGGER = logging.getLogger("otp_relay")


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _csv_set(value: str | None, *, upper: bool = False) -> set[str]:
    items = {item.strip() for item in (value or "").split(",") if item.strip()}
    return {item.upper() for item in items} if upper else items


def _optional_int(value: str | None) -> int | None:
    text = (value or "").strip()
    return int(text) if text else None


def _masked_nik(nik: str) -> str:
    return f"{'*' * max(0, len(nik) - 4)}{nik[-4:]}"


@dataclass(frozen=True)
class RelayConfig:
    api_id: int
    api_hash: str
    phone: str
    session_path: Path
    source_username: str
    source_user_id: int | None
    target_chat_ids: tuple[str, ...]
    target_thread_id: int | None
    allowed_niks: set[str]
    allowed_apps: set[str]
    send_via_bot: bool
    bot_token: str


def load_config() -> RelayConfig | None:
    load_dotenv(ROOT_DIR / ".env", encoding="utf-8-sig")
    if not _as_bool(os.getenv("OTP_RELAY_ENABLED")):
        return None

    required = {
        "OTP_RELAY_API_ID": os.getenv("OTP_RELAY_API_ID", "").strip(),
        "OTP_RELAY_API_HASH": os.getenv("OTP_RELAY_API_HASH", "").strip(),
        "OTP_RELAY_PHONE": os.getenv("OTP_RELAY_PHONE", "").strip(),
        "OTP_RELAY_SOURCE_USERNAME": os.getenv(
            "OTP_RELAY_SOURCE_USERNAME", ""
        ).strip(),
        "OTP_RELAY_TARGET_CHAT_ID": os.getenv(
            "OTP_RELAY_TARGET_CHAT_ID", ""
        ).strip(),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError(
            "Konfigurasi OTP relay belum lengkap: " + ", ".join(missing)
        )

    try:
        api_id = int(required["OTP_RELAY_API_ID"])
    except ValueError as exc:
        raise RuntimeError("OTP_RELAY_API_ID harus berupa angka.") from exc

    allowed_niks = _csv_set(os.getenv("OTP_RELAY_ALLOWED_NIKS"))
    allowed_apps = _csv_set(os.getenv("OTP_RELAY_ALLOWED_APPS"), upper=True)
    if not allowed_niks or not allowed_apps:
        raise RuntimeError(
            "OTP_RELAY_ALLOWED_NIKS dan OTP_RELAY_ALLOWED_APPS wajib diisi."
        )

    session_value = os.getenv("OTP_RELAY_SESSION_PATH", "sessions/otp_relay")
    session_path = Path(session_value)
    if not session_path.is_absolute():
        session_path = ROOT_DIR / session_path
    session_path.parent.mkdir(parents=True, exist_ok=True)

    send_via_bot = _as_bool(os.getenv("OTP_RELAY_SEND_VIA_BOT"), True)
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if send_via_bot and not bot_token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN wajib tersedia saat OTP_RELAY_SEND_VIA_BOT=true."
        )

    target_chat_ids = tuple(
        dict.fromkeys(
            item.strip()
            for item in required["OTP_RELAY_TARGET_CHAT_ID"].split(",")
            if item.strip()
        )
    )
    if not target_chat_ids:
        raise RuntimeError("OTP_RELAY_TARGET_CHAT_ID wajib berisi minimal satu ID.")

    return RelayConfig(
        api_id=api_id,
        api_hash=required["OTP_RELAY_API_HASH"],
        phone=required["OTP_RELAY_PHONE"],
        session_path=session_path,
        source_username=required["OTP_RELAY_SOURCE_USERNAME"].lstrip("@").lower(),
        source_user_id=_optional_int(os.getenv("OTP_RELAY_SOURCE_USER_ID")),
        target_chat_ids=target_chat_ids,
        target_thread_id=_optional_int(os.getenv("OTP_RELAY_TARGET_THREAD_ID")),
        allowed_niks=allowed_niks,
        allowed_apps=allowed_apps,
        send_via_bot=send_via_bot,
        bot_token=bot_token,
    )


def parse_otp_message(text: str) -> tuple[str, str, str] | None:
    match = OTP_PATTERN.search(text or "")
    if not match:
        return None
    return (
        match.group("nik").strip(),
        match.group("app").strip().upper(),
        match.group("otp").strip(),
    )


def _relay_text(nik: str, app: str, otp: str) -> str:
    return (
        "🔐 OTP HCM TELKOM AKSES\n\n"
        f"NIK: {nik}\n"
        f"Aplikasi: {app}\n"
        f"OTP: {otp}\n\n"
        "Gunakan segera dan jangan bagikan ke pihak lain."
    )


def _send_with_bot(
    config: RelayConfig,
    target_chat_id: str,
    text: str,
) -> None:
    payload: dict[str, str | int] = {
        "chat_id": target_chat_id,
        "text": text,
    }
    if config.target_thread_id is not None:
        payload["message_thread_id"] = config.target_thread_id

    try:
        response = requests.post(
            f"https://api.telegram.org/bot{config.bot_token}/sendMessage",
            data=payload,
            timeout=15,
        )
    except requests.RequestException as exc:
        raise RuntimeError("Telegram Bot API tidak dapat dihubungi.") from None
    if not response.ok:
        raise RuntimeError(f"Telegram Bot API gagal dengan HTTP {response.status_code}.")


async def run_relay(config: RelayConfig) -> None:
    client = TelegramClient(
        str(config.session_path),
        config.api_id,
        config.api_hash,
    )
    await client.start(phone=config.phone)

    source_entity = await client.get_entity(config.source_username)
    resolved_source_id = int(source_entity.id)
    if (
        config.source_user_id is not None
        and config.source_user_id != resolved_source_id
    ):
        raise RuntimeError(
            "OTP_RELAY_SOURCE_USER_ID tidak cocok dengan username sumber."
        )

    seen_order: deque[tuple[int, int]] = deque(maxlen=500)
    seen_keys: set[tuple[int, int]] = set()

    @client.on(events.NewMessage(incoming=True))
    async def handle_message(event: events.NewMessage.Event) -> None:
        sender = await event.get_sender()
        if sender is None or int(sender.id) != resolved_source_id:
            return

        key = (int(event.chat_id or 0), int(event.id))
        if key in seen_keys:
            return
        if len(seen_order) == seen_order.maxlen:
            seen_keys.discard(seen_order[0])
        seen_order.append(key)
        seen_keys.add(key)

        parsed = parse_otp_message(event.raw_text or "")
        if parsed is None:
            return
        nik, app, otp = parsed
        if nik not in config.allowed_niks or app not in config.allowed_apps:
            LOGGER.warning(
                "OTP ditolak oleh whitelist: NIK=%s aplikasi=%s",
                _masked_nik(nik),
                app,
            )
            return

        text = _relay_text(nik, app, otp)
        try:
            delivered = 0
            failures = 0
            for target_chat_id in config.target_chat_ids:
                try:
                    if config.send_via_bot:
                        await asyncio.to_thread(
                            _send_with_bot,
                            config,
                            target_chat_id,
                            text,
                        )
                    else:
                        await client.send_message(int(target_chat_id), text)
                    delivered += 1
                except Exception:
                    failures += 1
                    LOGGER.exception(
                        "Relay OTP gagal ke salah satu target: NIK=%s aplikasi=%s pesan=%s",
                        _masked_nik(nik),
                        app,
                        event.id,
                    )
            if not delivered:
                return
        except Exception:
            LOGGER.exception(
                "Relay OTP gagal: NIK=%s aplikasi=%s pesan=%s",
                _masked_nik(nik),
                app,
                event.id,
            )
            return

        LOGGER.info(
            "OTP diteruskan: NIK=%s aplikasi=%s pesan=%s berhasil=%s gagal=%s",
            _masked_nik(nik),
            app,
            event.id,
            delivered,
            failures,
        )

    LOGGER.info(
        "OTP relay aktif. Sumber terverifikasi @%s (ID %s).",
        config.source_username,
        resolved_source_id,
    )
    await client.run_until_disconnected()


def main() -> None:
    config = load_config()
    if config is None:
        LOGGER.info("OTP relay nonaktif (OTP_RELAY_ENABLED=false).")
        return
    try:
        asyncio.run(run_relay(config))
    except PasswordHashInvalidError:
        LOGGER.error(
            "Login gagal: password Verifikasi Dua Langkah Telegram tidak benar. "
            "Gunakan password 2FA dari Telegram > Settings > Privacy and Security "
            "> Two-Step Verification, lalu jalankan kembali relay."
        )
    except KeyboardInterrupt:
        LOGGER.info("OTP relay dihentikan.")


if __name__ == "__main__":
    main()
