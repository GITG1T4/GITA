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
from gita.owner_topics import routes as owner_topics
from hcm_otp import parse_hcm_otp
from tactical_otp_inbox import SUPPORTED_APPS as AUTO_LOGIN_OTP_APPS
from tactical_otp_inbox import deliver as deliver_auto_login_otp


ROOT_DIR = Path(__file__).resolve().parent
OTP_PATTERNS = (
    re.compile(
    r"OTP\s+Code\s+untuk\s+NIK\s*:\s*(?P<nik>\d+)"
    r"\s+dengan\s+Aplikasi\s*:\s*(?P<app>[^\r\n]+?)"
    r"(?:\r?\n|\s)+(?P<otp>\d{4,8})\b",
    re.IGNORECASE,
    ),
    re.compile(
        r"NIK\s*:\s*(?P<nik>\d+)\s*"
        r"(?:\r?\n|\s)+Aplikasi\s*:\s*(?P<app>[^\r\n]+?)\s*"
        r"(?:\r?\n|\s)+OTP\s*:\s*(?P<otp>\d{4,8})\b",
        re.IGNORECASE,
    ),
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
class RelaySource:
    username: str
    user_id: int | None


@dataclass(frozen=True)
class RelayConfig:
    api_id: int
    api_hash: str
    phone: str
    session_path: Path
    sources: tuple[RelaySource, ...]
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
        "OTP_RELAY_TARGET_CHAT_ID": os.getenv(
            "OTP_RELAY_TARGET_CHAT_ID", ""
        ).strip(),
    }
    source_usernames = tuple(
        dict.fromkeys(
            item.lstrip("@").lower()
            for item in os.getenv(
                "OTP_RELAY_SOURCE_USERNAMES",
                os.getenv("OTP_RELAY_SOURCE_USERNAME", ""),
            ).split(",")
            if item.strip()
        )
    )
    if not source_usernames:
        required["OTP_RELAY_SOURCE_USERNAME"] = ""
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError(
            "Konfigurasi OTP relay belum lengkap: " + ", ".join(missing)
        )

    try:
        api_id = int(required["OTP_RELAY_API_ID"])
    except ValueError as exc:
        raise RuntimeError("OTP_RELAY_API_ID harus berupa angka.") from exc

    source_user_ids_raw = os.getenv("OTP_RELAY_SOURCE_USER_IDS", "").strip()
    if source_user_ids_raw:
        source_user_ids = tuple(
            _optional_int(item) for item in source_user_ids_raw.split(",")
        )
        if len(source_user_ids) != len(source_usernames) or any(
            item is None for item in source_user_ids
        ):
            raise RuntimeError(
                "OTP_RELAY_SOURCE_USER_IDS harus berpasangan dengan "
                "OTP_RELAY_SOURCE_USERNAMES."
            )
    else:
        legacy_source_id = _optional_int(os.getenv("OTP_RELAY_SOURCE_USER_ID"))
        source_user_ids = (legacy_source_id,) + (None,) * (len(source_usernames) - 1)
    sources = tuple(
        RelaySource(username, source_user_ids[index])
        for index, username in enumerate(source_usernames)
    )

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
        sources=sources,
        target_chat_ids=target_chat_ids,
        target_thread_id=_optional_int(os.getenv("OTP_RELAY_TARGET_THREAD_ID")),
        allowed_niks=allowed_niks,
        allowed_apps=allowed_apps,
        send_via_bot=send_via_bot,
        bot_token=bot_token,
    )


def parse_otp_message(text: str) -> tuple[str, str, str] | None:
    parsed = parse_hcm_otp(text)
    if parsed:
        return parsed
    for pattern in OTP_PATTERNS:
        match = pattern.search(text or "")
        if match:
            return (
                match.group("nik").strip(),
                match.group("app").strip().upper(),
                match.group("otp").strip(),
            )
    return None


def parse_kpro_otp(text: str) -> str | None:
    match = re.fullmatch(r"\s*Your OTP Code is (\d{6}) this is valid until (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) WIB\s*", text or "", re.IGNORECASE)
    return match.group(1) if match else None


def _relay_text(nik: str, app: str, otp: str) -> str:
    if app == "KPRO":
        return "🔐 OTP KPRO\n\nOTP: " + otp + "\n\nGunakan segera dan jangan bagikan ke pihak lain."

    return (
        "🔐 OTP HCM TELKOM AKSES\n\n"
        f"NIK: {nik}\n"
        f"Aplikasi: {app}\n"
        f"OTP: {otp}\n\n"
        "Gunakan segera dan jangan bagikan ke pihak lain."
    )


def _owner_group_is_private(config: RelayConfig, group: int) -> bool:
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{config.bot_token}/getChatMemberCount",
            data={"chat_id": group},
            timeout=5,
        )
        return bool(response.ok and response.json()["result"] <= 2)
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return False


def _post_to_topic(config: RelayConfig, place: owner_topics.Place, text: str) -> bool:
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{config.bot_token}/sendMessage",
            data={"chat_id": place.group, "message_thread_id": place.thread, "text": text},
            timeout=10,
        )
        return bool(response.ok)
    except requests.RequestException:
        return False


def _send_with_bot(
    config: RelayConfig,
    target_chat_id: str,
    text: str,
) -> None:
    with owner_topics.use(owner_topics.LOGIN):
        place = None if config.target_thread_id is not None else owner_topics.place_for(target_chat_id)
    if place and _owner_group_is_private(config, place.group) and _post_to_topic(config, place, text):
        return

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
    except requests.RequestException:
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

    resolved_sources: dict[int, str] = {}
    for source in config.sources:
        source_entity = await client.get_entity(source.username)
        resolved_source_id = int(source_entity.id)
        if source.user_id is not None and source.user_id != resolved_source_id:
            raise RuntimeError(
                f"OTP_RELAY_SOURCE_USER_ID tidak cocok dengan username @{source.username}."
            )
        resolved_sources[resolved_source_id] = source.username

    seen_order: deque[tuple[int, int]] = deque(maxlen=500)
    seen_keys: set[tuple[int, int]] = set()

    @client.on(events.NewMessage(incoming=True))
    async def handle_message(event: events.NewMessage.Event) -> None:
        sender = await event.get_sender()
        if sender is None or int(sender.id) not in resolved_sources:
            return

        key = (int(event.chat_id or 0), int(event.id))
        if key in seen_keys:
            return
        if len(seen_order) == seen_order.maxlen:
            seen_keys.discard(seen_order[0])
        seen_order.append(key)
        seen_keys.add(key)

        is_kpro = resolved_sources[int(sender.id)].lower() == "kproverification_newbot"
        kpro_otp = parse_kpro_otp(event.raw_text or "") if is_kpro else None
        parsed = ("", "KPRO", kpro_otp) if kpro_otp else (None if is_kpro else parse_otp_message(event.raw_text or ""))
        if parsed is None:
            return
        nik, app, otp = parsed
        if (app != "KPRO" and nik not in config.allowed_niks) or app not in config.allowed_apps:
            LOGGER.warning(
                "OTP ditolak oleh whitelist: NIK=%s aplikasi=%s",
                _masked_nik(nik),
                app,
            )
            return

        if app in AUTO_LOGIN_OTP_APPS:
            deliver_auto_login_otp(nik, app, otp, event.message.date.timestamp())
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
        "OTP relay aktif. Sumber terverifikasi: %s.",
        ", ".join(
            f"@{username} (ID {user_id})"
            for user_id, username in resolved_sources.items()
        ),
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
