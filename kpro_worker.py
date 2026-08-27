from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import socket
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from telegram import Bot
from telegram.error import TelegramError
from telegram.request import HTTPXRequest
import requests

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
(ROOT / "logs").mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    level=logging.INFO,
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(
            ROOT / os.getenv("KPRO_WORKER_LOG_FILE", "logs/kpro_worker.log"),
            encoding="utf-8",
        ),
    ],
)
logger = logging.getLogger("kpro-worker")

import bot as bot_app
import postgres_store
from kpro_client import KproEndstateClient


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)) or default)
    except ValueError:
        return default


def payload_bool(payload: dict[str, Any], name: str, default: bool) -> bool:
    value = payload.get(name)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "y"}


WORKER_ID = os.getenv(
    "KPRO_WORKER_ID",
    f"{socket.gethostname()}-{os.getpid()}",
).strip()
POLL_SECONDS = max(3, env_int("KPRO_WORKER_POLL_SECONDS", 10))
RETRY_SECONDS = max(30, env_int("KPRO_WORKER_RETRY_SECONDS", 300))
STALE_MINUTES = max(10, env_int("KPRO_WORKER_STALE_MINUTES", 45))
JOB_TYPE = os.getenv("KPRO_REMOTE_WORKER_JOB_TYPE", "KPRO_ENDSTATE").strip().upper()
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_MEDIA_TIMEOUT_SECONDS = max(30, env_int("KPRO_TELEGRAM_MEDIA_TIMEOUT_SECONDS", 180))
TELEGRAM_UPLOAD_ATTEMPTS = max(1, min(env_int("KPRO_TELEGRAM_UPLOAD_ATTEMPTS", 2), 3))
WORKER_API_BASE_URL = os.getenv("KPRO_WORKER_API_BASE_URL", "").strip().rstrip("/")
WORKER_API_TOKEN = os.getenv("KPRO_WORKER_API_TOKEN", "").strip()
WORKER_API_TIMEOUT_SECONDS = max(10, env_int("KPRO_WORKER_API_TIMEOUT_SECONDS", 180))
HEARTBEAT_SECONDS = max(10, env_int("KPRO_WORKER_HEARTBEAT_SECONDS", 30))
WORKER_LOCK_HANDLE: Any = None


class KproSessionExpiredError(RuntimeError):
    """KPRO requires an interactive login and must not be retried automatically."""


def resolved_kpro_filters(payload: dict[str, Any]) -> dict[str, str]:
    """Return the filter profile used by the VPN worker.

    Production queues may contain stale filters from an older ArenHost
    deployment. By default the local VPN worker owns the canonical KPRO
    profile so queued payloads cannot silently switch back to CREATE/INDIHOME.
    """
    force_defaults = os.getenv("KPRO_WORKER_FORCE_DEFAULT_FILTERS", "true").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }

    def value(key: str, default: str) -> str:
        if force_defaults:
            return str(default)
        return str(payload.get(key) or default)

    return {
        "territory": value("territory", bot_app.KPRO_DEFAULT_TERRITORY),
        "area": value("area", bot_app.KPRO_DEFAULT_AREA),
        "regional": value("regional", bot_app.KPRO_DEFAULT_REGIONAL),
        "branch": value("branch", bot_app.KPRO_DEFAULT_BRANCH),
        "mode": value("mode", bot_app.KPRO_DEFAULT_MODE),
        "date_start": value("date_start", bot_app.KPRO_DEFAULT_DATE_START),
        "date_end": value("date_end", bot_app.KPRO_DEFAULT_DATE_END),
        "transaksi": value("transaksi", bot_app.KPRO_DEFAULT_TRANSAKSI),
        "product": value("product", bot_app.KPRO_DEFAULT_PRODUCT),
        "reseller": value("reseller", bot_app.KPRO_DEFAULT_RESELLER),
        "tbg": value("tbg", bot_app.KPRO_DEFAULT_TBG),
        "homepassid": value("homepassid", bot_app.KPRO_DEFAULT_HOMEPASSID),
    }


def worker_api_request(path: str, payload: dict[str, Any], *, gzip_payload: bool = False) -> dict[str, Any]:
    if not WORKER_API_BASE_URL or not WORKER_API_TOKEN:
        raise RuntimeError("KPRO worker API ArenHost belum dikonfigurasi")
    headers = {"Authorization": f"Bearer {WORKER_API_TOKEN}"}
    if gzip_payload:
        body = gzip.compress(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))
        headers["Content-Type"] = "application/json"
        headers["Content-Encoding"] = "gzip"
        response = requests.post(
            f"{WORKER_API_BASE_URL}{path}",
            data=body,
            headers=headers,
            timeout=WORKER_API_TIMEOUT_SECONDS,
        )
    else:
        response = requests.post(
            f"{WORKER_API_BASE_URL}{path}",
            json=payload,
            headers=headers,
            timeout=WORKER_API_TIMEOUT_SECONDS,
        )
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError(str(result.get("error") if isinstance(result, dict) else "invalid API response"))
    return result


def claim_job() -> dict[str, Any] | None:
    if WORKER_API_BASE_URL:
        return worker_api_request(
            "/api/internal/kpro-worker/claim",
            {"worker_id": WORKER_ID, "job_types": [JOB_TYPE]},
        ).get("job")
    return postgres_store.claim_integration_job(WORKER_ID, job_types=[JOB_TYPE])


def complete_job(job_id: int, result: dict[str, Any]) -> bool:
    if WORKER_API_BASE_URL:
        return bool(
            worker_api_request(
                "/api/internal/kpro-worker/complete",
                {"worker_id": WORKER_ID, "job_id": job_id, "result": result},
            ).get("updated")
        )
    return postgres_store.complete_integration_job(job_id, WORKER_ID, result)


def fail_job(
    job_id: int,
    error: str,
    *,
    retry_delay_seconds: int,
    retryable: bool = True,
) -> bool:
    if WORKER_API_BASE_URL:
        return bool(
            worker_api_request(
                "/api/internal/kpro-worker/fail",
                {
                    "worker_id": WORKER_ID,
                    "job_id": job_id,
                    "error": error,
                    "retry_delay_seconds": retry_delay_seconds,
                    "retryable": retryable,
                },
            ).get("updated")
        )
    return postgres_store.fail_integration_job(
        job_id,
        WORKER_ID,
        error,
        retry_delay_seconds=retry_delay_seconds,
        retryable=retryable,
    )


def recover_jobs() -> int:
    if WORKER_API_BASE_URL:
        return int(
            worker_api_request(
                "/api/internal/kpro-worker/recover",
                {"stale_minutes": STALE_MINUTES},
            ).get("recovered")
            or 0
        )
    return postgres_store.recover_stale_integration_jobs(stale_minutes=STALE_MINUTES)


def heartbeat_job(job_id: int) -> bool:
    if WORKER_API_BASE_URL:
        return bool(
            worker_api_request(
                "/api/internal/kpro-worker/heartbeat",
                {"worker_id": WORKER_ID, "job_id": job_id},
            ).get("updated")
        )
    return postgres_store.heartbeat_integration_job(job_id, WORKER_ID)


async def keep_job_alive(job_id: int) -> None:
    """Keep long browser, XLS parsing and database stages from becoming stale."""
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            updated = await asyncio.to_thread(heartbeat_job, job_id)
            if not updated:
                logger.warning("Heartbeat KPRO job #%s tidak memperbarui antrean", job_id)
        except Exception:
            logger.warning("Heartbeat KPRO job #%s gagal", job_id, exc_info=True)


def persist_kpro_to_primary_database(values: list[list[Any]], payload: dict[str, Any]) -> dict[str, Any]:
    filters = resolved_kpro_filters(payload)
    if WORKER_API_BASE_URL:
        return worker_api_request(
            "/api/internal/kpro-worker/persist",
            {"values": values, "filters": filters, "detail": "KPRO worker VPN"},
            gzip_payload=True,
        ).get("result") or {}
    return bot_app.persist_integration_values_to_db(
        integration="KPRO",
        command="KPRO_ENDSTATE",
        values=values,
        filters=filters,
        source="kpro_download",
    )


def acquire_singleton_lock() -> None:
    global WORKER_LOCK_HANDLE
    lock_path = ROOT / "run" / "kpro_worker.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, IOError) as exc:
        handle.close()
        raise RuntimeError("KPRO worker lain sudah berjalan") from exc
    WORKER_LOCK_HANDLE = handle


async def send_message(telegram_bot: Bot, chat_id: str, text: str, thread_id: int | None = None) -> None:
    kwargs: dict[str, Any] = {}
    if thread_id:
        kwargs["message_thread_id"] = int(thread_id)
    await telegram_bot.send_message(chat_id=chat_id, text=text, **kwargs)


async def send_document_with_retry(
    telegram_bot: Bot,
    *,
    chat_id: str,
    path: Path,
    caption: str,
    message_thread_id: int | None = None,
) -> None:
    kwargs: dict[str, Any] = {
        "chat_id": chat_id,
        "filename": path.name,
        "caption": caption,
    }
    if message_thread_id:
        kwargs["message_thread_id"] = int(message_thread_id)

    last_error: TelegramError | None = None
    for attempt in range(1, TELEGRAM_UPLOAD_ATTEMPTS + 1):
        try:
            with path.open("rb") as document:
                await telegram_bot.send_document(document=document, **kwargs)
            return
        except TelegramError as exc:
            last_error = exc
            if attempt >= TELEGRAM_UPLOAD_ATTEMPTS:
                break
            logger.warning(
                "Upload dokumen KPRO ke %s gagal; mencoba ulang (%s/%s)",
                chat_id,
                attempt + 1,
                TELEGRAM_UPLOAD_ATTEMPTS,
            )
            await asyncio.sleep(3 * attempt)
    if last_error is not None:
        raise last_error


def target_chat_ids(job: dict[str, Any]) -> list[str]:
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    values = [str(item).strip() for item in payload.get("target_chat_ids", []) if str(item).strip()]
    requested = str(job.get("requested_chat_id") or "").strip()
    if requested and requested not in values:
        values.insert(0, requested)
    return values


async def process_kpro_job(telegram_bot: Bot, job: dict[str, Any]) -> dict[str, Any]:
    job_id = int(job["id"])
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    filters = resolved_kpro_filters(payload)
    chats = target_chat_ids(job)
    thread_id = job.get("requested_thread_id")
    send_file_to_telegram = payload_bool(
        payload,
        "send_file_to_telegram",
        bool(getattr(bot_app, "KPRO_AUTO_SEND_FILE_TO_TELEGRAM", False)),
    )
    if int(job.get("attempts") or 0) <= 1:
        for chat_id in chats:
            try:
                await send_message(
                    telegram_bot,
                    chat_id,
                    f"⏳ Worker VPN memproses KPRO antrean #{job_id}.",
                    thread_id if chat_id == str(job.get("requested_chat_id") or "") else None,
                )
            except TelegramError:
                logger.warning("Gagal mengirim status awal ke %s", chat_id, exc_info=True)

    client = KproEndstateClient(
        login_url=bot_app.KPRO_LOGIN_URL,
        endstate_url=bot_app.KPRO_ENDSTATE_URL,
        storage_state_path=bot_app.KPRO_STORAGE_STATE_PATH,
        screenshot_dir=bot_app.KPRO_SCREENSHOT_DIR,
        browser_name=bot_app.KPRO_BROWSER,
        headless=bot_app.KPRO_HEADLESS,
        timeout_ms=bot_app.KPRO_PAGE_TIMEOUT_SECONDS * 1000,
    )
    result = await client.capture_endstate(
        territory=filters["territory"],
        area=filters["area"],
        regional=filters["regional"],
        branch=filters["branch"],
        mode=filters["mode"],
        date_start=filters["date_start"],
        date_end=filters["date_end"],
        transaksi=filters["transaksi"],
        product=filters["product"],
        reseller=filters["reseller"],
        tbg=filters["tbg"],
        homepassid=filters["homepassid"],
    )
    if result.status == "needs_login":
        raise KproSessionExpiredError(
            "Session KPRO lokal expired. Jalankan login KPRO di laptop untuk memperbarui session."
        )
    if result.status != "success" or not result.screenshot_path or not result.screenshot_path.exists():
        raise RuntimeError(result.message or "Capture KPRO worker belum berhasil")

    sync_result: dict[str, Any] | None = None
    sync_error: str | None = None
    if result.download_path and result.download_path.exists():
        logger.info(
            "KPRO job #%s file terunduh: %s (%.1f MB); membaca XLS",
            job_id,
            result.download_path.name,
            result.download_path.stat().st_size / (1024 * 1024),
        )
        values = await asyncio.to_thread(bot_app.load_wfm_xlsx_values, result.download_path)
        logger.info("KPRO job #%s XLS terbaca %s baris; menyimpan ke ArenHost", job_id, len(values))
        db_result = await asyncio.to_thread(persist_kpro_to_primary_database, values, payload)
        logger.info("KPRO job #%s tersimpan ke ArenHost: %s", job_id, db_result)
        if bot_app.KPRO_SYNC_TO_GSHEET:
            sync_result, sync_error = await bot_app.run_gsheet_sync_with_retry(
                "KPRO", bot_app.sync_kpro_values_to_gsheet, values
            )
        else:
            sync_result = {"enabled": False}
        if sync_result is None:
            sync_result = {}
        sync_result["db_result"] = db_result
    else:
        raise RuntimeError(
            "Capture KPRO tersedia, tetapi file detail XLS belum terunduh. "
            "Job akan dicoba ulang agar hasil tidak ditandai sukses sebagian."
        )

    sync_line = bot_app.build_kpro_gsheet_caption_line(sync_result, sync_error)
    report_sent = False
    capture_report = payload_bool(payload, "capture_report", True)
    if capture_report and not sync_error and sync_result and sync_result.get("enabled") is not False:
        delay_seconds = max(
            0,
            int(os.getenv("KPRO_REPORT_AFTER_SYNC_DELAY_SECONDS", "20")),
        )
        if delay_seconds:
            await asyncio.sleep(delay_seconds)
        try:
            report_sent = await bot_app.send_kpro_report_capture_to_targets(
                telegram_bot,
                source="KPRO_REMOTE_WORKER",
            )
        except Exception:
            logger.warning(
                "Sync KPRO berhasil, tetapi trigger laporan GDoc gagal",
                exc_info=True,
            )

    caption = (
        "📊 KPRO FULFILLMENT ENDSTATE - WORKER VPN\n"
        f"Antrean: #{job_id}\n"
        f"Territory: {filters['territory']}\n"
        f"Area: {filters['area']}\n"
        f"Regional: {filters['regional']}\n"
        f"Branch: {filters['branch']}\n"
        f"Periode: {filters['date_start']} s/d {filters['date_end']}"
    )
    if sync_line:
        caption += f"\n{sync_line}"

    for chat_id in chats:
        kwargs: dict[str, Any] = {}
        if thread_id and chat_id == str(job.get("requested_chat_id") or ""):
            kwargs["message_thread_id"] = int(thread_id)
        max_document_mb = max(1, env_int("KPRO_TELEGRAM_MAX_DOCUMENT_MB", 45))
        document_size_mb = (
            result.download_path.stat().st_size / (1024 * 1024)
            if result.download_path and result.download_path.exists()
            else 0.0
        )
        document_too_large = document_size_mb > max_document_mb
        try:
            with result.screenshot_path.open("rb") as photo:
                await telegram_bot.send_photo(chat_id=chat_id, photo=photo, caption=caption, **kwargs)
            if (
                send_file_to_telegram
                and result.download_path
                and result.download_path.exists()
                and not document_too_large
            ):
                await send_document_with_retry(
                    telegram_bot,
                    chat_id=chat_id,
                    path=result.download_path,
                    caption="File detail KPRO dari worker VPN.",
                    message_thread_id=kwargs.get("message_thread_id"),
                )
            elif result.download_path and result.download_path.exists() and not send_file_to_telegram:
                await send_message(
                    telegram_bot,
                    chat_id,
                    (
                        "File detail KPRO tersimpan, tetapi tidak dikirim otomatis.\n"
                        "Gunakan /kirimfile kpro jika perlu mengambil file terbaru."
                    ),
                    kwargs.get("message_thread_id"),
                )
            if send_file_to_telegram and document_too_large:
                await send_message(
                    telegram_bot,
                    chat_id,
                    (
                        f"File detail KPRO berhasil diunduh ({document_size_mb:.1f} MB), "
                        f"tetapi tidak diunggah ke Telegram karena melebihi batas "
                        f"{max_document_mb} MB. Data tetap diproses ke PostgreSQL ArenHost."
                    ),
                    kwargs.get("message_thread_id"),
                )
            if sync_error:
                await send_message(
                    telegram_bot,
                    chat_id,
                    f"⚠️ Sinkronisasi KPRO belum lengkap: {sync_error[:500]}",
                    kwargs.get("message_thread_id"),
                )
        except TelegramError:
            logger.warning("Gagal mengirim hasil KPRO ke %s", chat_id, exc_info=True)

    return {
        "status": "SUCCESS",
        "sync_cycle_id": str(payload.get("sync_cycle_id") or ""),
        "upstream_bima_status": str(payload.get("upstream_bima_status") or ""),
        "screenshot": result.screenshot_path.name,
        "download": result.download_path.name if result.download_path else "",
        "sync_error": sync_error or "",
        "report_sent": report_sent,
        "finished_at": datetime.now().isoformat(),
    }


async def run_worker() -> None:
    if not TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN belum diisi")
    if WORKER_API_BASE_URL and not WORKER_API_TOKEN:
        raise RuntimeError("KPRO_WORKER_API_TOKEN belum diisi")
    if not WORKER_API_BASE_URL and not postgres_store.is_write_enabled():
        raise RuntimeError("DATABASE_URL/DB_WRITE_ENABLED belum aktif")

    logger.info("KPRO worker aktif id=%s poll=%ss", WORKER_ID, POLL_SECONDS)
    telegram_request = HTTPXRequest(
        connect_timeout=30,
        read_timeout=TELEGRAM_MEDIA_TIMEOUT_SECONDS,
        write_timeout=TELEGRAM_MEDIA_TIMEOUT_SECONDS,
        media_write_timeout=TELEGRAM_MEDIA_TIMEOUT_SECONDS,
        pool_timeout=30,
    )
    async with Bot(token=TOKEN, request=telegram_request) as telegram_bot:
        last_recovery = 0.0
        while True:
            try:
                now = asyncio.get_running_loop().time()
                if now - last_recovery >= 300:
                    recovered = await asyncio.to_thread(recover_jobs)
                    if recovered:
                        logger.warning("Memulihkan %s job worker yang stale", recovered)
                    last_recovery = now

                job = await asyncio.to_thread(claim_job)
                if not job:
                    await asyncio.sleep(POLL_SECONDS)
                    continue
                logger.info("Memproses KPRO job #%s attempt=%s", job["id"], job["attempts"])
                heartbeat_task = asyncio.create_task(keep_job_alive(int(job["id"])))
                try:
                    result = await process_kpro_job(telegram_bot, job)
                    await asyncio.to_thread(complete_job, int(job["id"]), result)
                except KproSessionExpiredError as exc:
                    logger.warning("KPRO job #%s dihentikan: %s", job["id"], exc)
                    await asyncio.to_thread(
                        fail_job,
                        int(job["id"]),
                        str(exc),
                        retry_delay_seconds=RETRY_SECONDS,
                        retryable=False,
                    )
                    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
                    if str(payload.get("source") or "").upper() != "AUTO_KPRO_UPDATE":
                        for chat_id in target_chat_ids(job):
                            try:
                                await send_message(
                                    telegram_bot,
                                    chat_id,
                                    "🔐 Session KPRO lokal sudah kedaluwarsa.\n"
                                    "Retry otomatis dihentikan agar tidak spam.\n\n"
                                    "Jalankan login_kpro_local.bat di laptop yang terhubung "
                                    "VPN Telkom. Setelah login berhasil, kirim /kproendstate lagi.",
                                    job.get("requested_thread_id"),
                                )
                            except TelegramError:
                                logger.warning(
                                    "Gagal mengirim instruksi login KPRO ke %s",
                                    chat_id,
                                    exc_info=True,
                                )
                except Exception as exc:
                    logger.exception("KPRO job #%s gagal", job["id"])
                    await asyncio.to_thread(
                        fail_job,
                        int(job["id"]),
                        str(exc),
                        retry_delay_seconds=RETRY_SECONDS,
                    )
                    if int(job.get("attempts") or 0) >= int(job.get("max_attempts") or 3):
                        for chat_id in target_chat_ids(job):
                            try:
                                await send_message(
                                    telegram_bot,
                                    chat_id,
                                    f"❌ KPRO antrean #{job['id']} gagal.\n{str(exc)[:700]}",
                                    job.get("requested_thread_id"),
                                )
                            except TelegramError:
                                pass
                finally:
                    heartbeat_task.cancel()
                    try:
                        await heartbeat_task
                    except asyncio.CancelledError:
                        pass
            except KeyboardInterrupt:
                raise
            except Exception:
                logger.exception("Loop KPRO worker mengalami error")
                await asyncio.sleep(RETRY_SECONDS)


def main() -> None:
    try:
        (ROOT / "logs").mkdir(parents=True, exist_ok=True)
        acquire_singleton_lock()
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("KPRO worker dihentikan")
    except Exception as exc:
        logger.exception("KPRO worker tidak dapat dimulai")
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
