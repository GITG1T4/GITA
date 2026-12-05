from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import socket
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from playwright.async_api import Page, TimeoutError as PlaywrightTimeoutError, async_playwright


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
(ROOT / "logs").mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler(ROOT / os.getenv("FFG_WORKER_LOG_FILE", "logs/ffg_worker.log"), encoding="utf-8")],
)
logger = logging.getLogger("ffg-worker")


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)) or default)
    except ValueError:
        return default


WORKER_ID = os.getenv("FFG_WORKER_ID", f"{socket.gethostname()}-{os.getpid()}").strip()
API_BASE_URL = (
    os.getenv("FFG_WORKER_API_BASE_URL", "").strip()
    or os.getenv("KPRO_WORKER_API_BASE_URL", "").strip()
).rstrip("/")
API_TOKEN = os.getenv("FFG_WORKER_API_TOKEN", "").strip() or os.getenv("KPRO_WORKER_API_TOKEN", "").strip()
MASS_URL = os.getenv("FFG_MASS_URL", "https://maintenance-bppn.treg6.my.id/ukur/massal").strip()
LOGIN_URL = os.getenv("FFG_LOGIN_URL", "https://maintenance-bppn.treg6.my.id/login").strip()
MEASURE_URL = os.getenv("FFG_MEASURE_URL", "https://maintenance-bppn.treg6.my.id/ukur/massal/measure").strip()
PROFILE_DIR = Path(os.getenv("FFG_BROWSER_PROFILE", "sessions/ffg_browser_profile"))
if not PROFILE_DIR.is_absolute():
    PROFILE_DIR = ROOT / PROFILE_DIR
STORAGE_STATE_PATH = Path(os.getenv("FFG_STORAGE_STATE_PATH", "sessions/ffg_storage_state.json"))
if not STORAGE_STATE_PATH.is_absolute():
    STORAGE_STATE_PATH = ROOT / STORAGE_STATE_PATH
BROWSER_CHANNEL = os.getenv("FFG_BROWSER_CHANNEL", "msedge").strip() or None
HEADLESS = os.getenv("FFG_WORKER_HEADLESS", "true").strip().lower() in {"1", "true", "yes", "on"}
POLL_SECONDS = max(3, env_int("FFG_WORKER_POLL_SECONDS", 10))
REQUEST_TIMEOUT_MS = max(10, env_int("FFG_REQUEST_TIMEOUT_SECONDS", 90)) * 1000
CHUNK_SIZE = max(1, min(env_int("FFG_WORKER_CONCURRENCY", 40), 40))
CHUNK_PAUSE_SECONDS = max(1, env_int("FFG_WORKER_CHUNK_PAUSE_SECONDS", 1))
RETRY_PASSES = max(0, min(env_int("FFG_WORKER_RETRY_PASSES", 3), 3))
RETRY_PAUSE_SECONDS = max(1, env_int("FFG_WORKER_RETRY_PAUSE_SECONDS", 2))
HEARTBEAT_SECONDS = max(10, env_int("FFG_WORKER_HEARTBEAT_SECONDS", 30))
SESSION_KEEPALIVE_SECONDS = max(60, env_int("FFG_SESSION_KEEPALIVE_SECONDS", 180))
AUTO_LOGIN_ENABLED = os.getenv("FFG_AUTO_LOGIN_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
AUTO_LOGIN_MAX_ATTEMPTS = max(1, min(env_int("FFG_AUTO_LOGIN_MAX_ATTEMPTS", 3), 5))
AUTO_LOGIN_TIMEOUT_MS = max(10, env_int("FFG_AUTO_LOGIN_TIMEOUT_SECONDS", 45)) * 1000
AUTO_LOGIN_RETRY_SECONDS = max(1, env_int("FFG_AUTO_LOGIN_RETRY_SECONDS", 5))
AUTO_LOGIN_CHECK_SECONDS = max(10, env_int("FFG_AUTO_LOGIN_CHECK_SECONDS", 30))
AUTO_LOGIN_FAILURE_COOLDOWN_SECONDS = max(60, env_int("FFG_AUTO_LOGIN_FAILURE_COOLDOWN_SECONDS", 300))
API_REQUEST_RETRIES = max(1, min(env_int("FFG_API_REQUEST_RETRIES", 5), 10))
API_RETRY_SECONDS = max(1, env_int("FFG_API_RETRY_SECONDS", 5))
WORKER_RESTART_SECONDS = max(5, env_int("FFG_WORKER_RESTART_SECONDS", 15))
LOCK_HANDLE: Any = None


class FfgAuthExpiredError(RuntimeError):
    pass


def is_login_url(url: str) -> bool:
    return "/login" in str(url or "").lower()


async def save_browser_session(context: Any) -> None:
    STORAGE_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state = await context.storage_state()
    STORAGE_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


async def auto_login_ukur_massal(
    context: Any, page: Page, *, reason: str, force_login: bool = False,
) -> bool:
    """Refresh an expired password-only session without exposing credentials in logs."""
    username = os.getenv("FFG_USERNAME", "").strip()
    password = os.getenv("FFG_PASSWORD", "").strip()
    if not AUTO_LOGIN_ENABLED:
        logger.warning("Login otomatis Ukur Massal nonaktif (%s)", reason)
        return False
    if not username or not password:
        logger.error("Login otomatis Ukur Massal tidak dapat berjalan: FFG_USERNAME/FFG_PASSWORD kosong")
        return False

    for attempt in range(1, AUTO_LOGIN_MAX_ATTEMPTS + 1):
        try:
            if force_login:
                await context.clear_cookies()
            await page.goto(
                LOGIN_URL if force_login else MASS_URL,
                wait_until="domcontentloaded", timeout=REQUEST_TIMEOUT_MS,
            )
            if not is_login_url(page.url):
                await save_browser_session(context)
                logger.info("Sesi Ukur Massal masih aktif setelah pemeriksaan (%s)", reason)
                return True

            username_input = page.get_by_placeholder("Enter username")
            password_input = page.get_by_placeholder("••••••••")
            login_button = page.get_by_role("button", name="Login")
            if not await username_input.count() or not await password_input.count() or not await login_button.count():
                logger.error("Login otomatis gagal: struktur form Ukur Massal berubah")
                return False

            await username_input.fill(username)
            await password_input.fill(password)
            await login_button.click()
            await page.wait_for_url(
                lambda url: not is_login_url(str(url)),
                timeout=AUTO_LOGIN_TIMEOUT_MS,
            )
            await page.wait_for_load_state("domcontentloaded")
            await save_browser_session(context)
            logger.info("Login otomatis Ukur Massal berhasil pada percobaan %s (%s)", attempt, reason)
            return True
        except PlaywrightTimeoutError:
            logger.warning(
                "Login otomatis Ukur Massal percobaan %s/%s belum berhasil (%s)",
                attempt, AUTO_LOGIN_MAX_ATTEMPTS, reason,
            )
        except Exception:
            logger.warning(
                "Login otomatis Ukur Massal percobaan %s/%s mengalami error (%s)",
                attempt, AUTO_LOGIN_MAX_ATTEMPTS, reason, exc_info=True,
            )
        if attempt < AUTO_LOGIN_MAX_ATTEMPTS:
            await asyncio.sleep(AUTO_LOGIN_RETRY_SECONDS)
    return False


async def resume_paused_auth_jobs() -> None:
    try:
        response = await asyncio.to_thread(api_request, "/api/internal/ffg-worker/resume-auth", {})
        resumed = int(response.get("resumed") or 0)
        if resumed:
            logger.info("Login pulih; %s antrean PAUSED_AUTH dikembalikan ke PENDING", resumed)
    except Exception:
        logger.warning("Sesi pulih tetapi antrean PAUSED_AUTH belum dapat di-resume", exc_info=True)


async def auth_recovery_required() -> bool:
    try:
        response = await asyncio.to_thread(
            api_request, "/api/internal/ffg-worker/auth-recovery-status", {}
        )
        return bool(response.get("required"))
    except Exception:
        logger.warning("Status pemulihan autentikasi FFG belum dapat dibaca", exc_info=True)
        return False


def api_request(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not API_BASE_URL or not API_TOKEN:
        raise RuntimeError("FFG_WORKER_API_BASE_URL/FFG_WORKER_API_TOKEN belum dikonfigurasi")
    last_error: Exception | None = None
    for attempt in range(1, API_REQUEST_RETRIES + 1):
        try:
            response = requests.post(
                f"{API_BASE_URL}{path}", json=payload,
                headers={"Authorization": f"Bearer {API_TOKEN}"}, timeout=180,
            )
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict) or result.get("ok") is not True:
                raise RuntimeError(
                    str(result.get("error") if isinstance(result, dict) else "invalid API response")
                )
            return result
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt >= API_REQUEST_RETRIES:
                break
            logger.warning(
                "API FFG %s gagal (%s/%s); mencoba kembali dalam %s detik",
                path, attempt, API_REQUEST_RETRIES, API_RETRY_SECONDS,
            )
            time.sleep(API_RETRY_SECONDS)
    raise RuntimeError(
        f"API FFG {path} tidak terhubung setelah {API_REQUEST_RETRIES} percobaan: {last_error}"
    ) from last_error


def acquire_singleton_lock() -> None:
    global LOCK_HANDLE
    lock_path = ROOT / "run" / "ffg_worker.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            if not handle.read(1):
                handle.seek(0)
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, IOError) as exc:
        handle.close()
        raise RuntimeError("FFG worker lain sudah berjalan") from exc
    LOCK_HANDLE = handle


def numeric(value: Any) -> float | None:
    try:
        number = float(str(value).strip())
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def classify_measurement(payload: dict[str, Any], *, error: str = "") -> str:
    error_text = str(error or "").strip().lower()
    if "tidak memiliki usage" in error_text:
        return "NO_USAGE"
    if "bukan treg 6" in error_text:
        return "BUKAN_TREG6"
    if "tidak ditemukan" in error_text or "not found" in error_text:
        return "NOT_FOUND"
    if error_text:
        return "ERROR"
    link = str(payload.get("status_cpe") or payload.get("oper_status") or "").strip().upper().replace(" ", "_")
    if link == "LOS" or "LOS" in link:
        return "LOS"
    if link == "DYING_GASP" or "DYING" in link:
        return "DYING_GASP"
    if link == "OFFLINE" or "OFFLINE" in link:
        return "OFFLINE"
    if link not in {"ONLINE", "UP", "ACTIVE"}:
        return "INVALID_NULL"
    onu_rx = numeric(payload.get("onu_rx_pwr") if "onu_rx_pwr" in payload else payload.get("rx_onu"))
    if onu_rx is None or onu_rx == 0 or onu_rx <= -100:
        return "INVALID_NULL"
    # Operational FFG rule uses ONU RX only. OLT RX remains informational:
    # -23.99 dBm is still normal, while -24.00 dBm and below is underspec.
    return "ONLINE_UNDERSPEC" if onu_rx <= -24.0 else "ONLINE_SPEC"


async def decode_response(response: dict[str, Any], service_number: str) -> tuple[dict[str, Any] | None, str, bool]:
    status_code = int(response.get("status") or 0)
    response_url = str(response.get("url") or "")
    content_type = str(response.get("content_type") or "").lower()
    if status_code in {401, 403} or "/login" in response_url or "text/html" in content_type:
        raise FfgAuthExpiredError("Session web Ukur Massal kedaluwarsa; login lokal diperlukan")
    try:
        body = json.loads(str(response.get("body") or ""))
    except Exception:
        return None, f"HTTP {status_code}: respons bukan JSON", status_code >= 500
    if not isinstance(body, dict):
        return None, "Respons ukur tidak valid", True
    if 200 <= status_code < 300 and not body.get("error"):
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        if body.get("type") == "sn" or data.get("internet"):
            normalized = {
                "nd": str(data.get("internet") or service_number), "odp_name_ex": data.get("odp"),
                "status_cpe": "ONLINE", "type": "SN", "clid": data.get("gpon"),
                "serial_number": data.get("serial_number"), "olt_rx_pwr": data.get("rx_olt", data.get("olt_rx_pwr")),
                "onu_rx_pwr": data.get("rx_onu", data.get("onu_rx_pwr")), "onu_name": data.get("onu_name"),
                "service": data.get("service"), "source": "sn",
            }
        else:
            normalized = {**data, "nd": service_number, "source": "inet"}
        return normalized, "", False
    error = str(body.get("error") or f"HTTP {status_code}")
    terminal = status_code == 404 and any(text in error.lower() for text in ("tidak memiliki usage", "bukan treg 6", "tidak ditemukan"))
    return None, error, not terminal


async def measure_once(page: Page, service_number: str) -> tuple[dict[str, Any] | None, str, bool]:
    try:
        response = await page.evaluate(
            """
            async ({ url, input }) => {
                const controller = new AbortController();
                const timer = setTimeout(() => controller.abort(), %d);
                try {
                    const response = await fetch(url, {
                        method: "POST",
                        credentials: "same-origin",
                        headers: {"Content-Type": "application/json"},
                        body: JSON.stringify({input}),
                        signal: controller.signal
                    });
                    return {
                        status: response.status,
                        url: response.url,
                        content_type: response.headers.get("content-type") || "",
                        body: await response.text()
                    };
                } finally {
                    clearTimeout(timer);
                }
            }
            """ % REQUEST_TIMEOUT_MS,
            {"url": MEASURE_URL, "input": service_number},
        )
        return await decode_response(response, service_number)
    except FfgAuthExpiredError:
        raise
    except Exception as exc:
        return None, f"Network failure: {exc}", True


def build_result(service_number: str, payload: dict[str, Any] | None, error: str) -> dict[str, Any]:
    raw = payload or {}
    status = classify_measurement(raw, error=error)
    return {
        "service_number": service_number,
        "measurement_status": status,
        "measured_at": datetime.now().astimezone().isoformat(),
        "onu_link_status": str(raw.get("status_cpe") or raw.get("oper_status") or ""),
        "onu_rx_power": numeric(raw.get("onu_rx_pwr") if "onu_rx_pwr" in raw else raw.get("rx_onu")),
        "olt_rx_power": numeric(raw.get("olt_rx_pwr") if "olt_rx_pwr" in raw else raw.get("rx_olt")),
        "onu_tx_power": numeric(raw.get("onu_tx_pwr")),
        "olt_tx_power": numeric(raw.get("olt_tx_pwr")),
        "odp_name": str(raw.get("odp_name_ex") or raw.get("odp") or ""),
        "serial_number": str(raw.get("serial_number") or ""),
        "fiber_length": str(raw.get("fiber_length") or ""),
        "error_code": error[:500],
        "raw_payload": raw if raw else {"error": error},
    }


async def process_chunk(page: Page, items: list[dict[str, Any]], *, on_los=None) -> list[dict[str, Any]]:
    pending = [str(item.get("service_number") or "").strip() for item in items]
    successful: dict[str, dict[str, Any]] = {}
    last_errors: dict[str, str] = {}
    for retry_pass in range(RETRY_PASSES + 1):
        retry: list[str] = []
        async def measure_and_notify(nd):
            response = await measure_once(page, nd)
            payload, error, _ = response
            result = build_result(nd, payload, error)
            if on_los is not None and result["measurement_status"] == "LOS":
                await on_los(result)
            return response

        responses = await asyncio.gather(*(measure_and_notify(nd) for nd in pending))
        for service_number, (payload, error, retryable) in zip(pending, responses):
            if payload is not None or not retryable or retry_pass >= RETRY_PASSES:
                successful[service_number] = build_result(service_number, payload, error)
            else:
                retry.append(service_number)
                last_errors[service_number] = error
        pending = retry
        if not pending:
            break
        await asyncio.sleep(RETRY_PAUSE_SECONDS)
    for service_number in pending:
        successful[service_number] = build_result(service_number, None, last_errors.get(service_number, "Measurement failed"))
    return [successful[str(item.get("service_number") or "").strip()] for item in items]


async def heartbeat(job_id: int) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            await asyncio.to_thread(api_request, "/api/internal/ffg-worker/heartbeat", {"job_id": job_id, "worker_id": WORKER_ID})
        except Exception:
            logger.warning("Heartbeat FFG job #%s gagal", job_id, exc_info=True)


async def process_job(page: Page, job: dict[str, Any]) -> dict[str, Any]:
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    items = [item for item in payload.get("items") or [] if isinstance(item, dict)]
    if not items or len(items) > 1000:
        raise ValueError("Payload FFG kosong atau melebihi 1000 nomor")
    counts: dict[str, int] = {}
    persisted = 0
    async def persist_los(result):
        # Do not hold a detected LOS behind other numbers' timeout/retry passes.
        await asyncio.to_thread(
            api_request, "/api/internal/ffg-worker/persist",
            {"job_id": int(job["id"]), "worker_id": WORKER_ID, "results": [result]},
        )

    for offset in range(0, len(items), CHUNK_SIZE):
        chunk = items[offset:offset + CHUNK_SIZE]
        results = await process_chunk(page, chunk, on_los=persist_los)
        response = await asyncio.to_thread(
            api_request, "/api/internal/ffg-worker/persist",
            {"job_id": int(job["id"]), "worker_id": WORKER_ID, "results": results},
        )
        persisted += int((response.get("result") or {}).get("written") or 0)
        for result in results:
            status = str(result.get("measurement_status") or "ERROR")
            counts[status] = counts.get(status, 0) + 1
        logger.info("FFG job #%s progres %s/%s", job["id"], min(offset + len(chunk), len(items)), len(items))
        if offset + CHUNK_SIZE < len(items):
            await asyncio.sleep(CHUNK_PAUSE_SECONDS)
    return {"items": len(items), "persisted": persisted, "counts": counts, "finished_at": datetime.now().astimezone().isoformat()}


async def run_worker() -> None:
    if not API_BASE_URL or not API_TOKEN:
        raise RuntimeError("Konfigurasi API worker FFG belum lengkap")
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("FFG worker aktif id=%s concurrency=%s", WORKER_ID, CHUNK_SIZE)
    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(
            str(PROFILE_DIR), channel=BROWSER_CHANNEL, headless=HEADLESS,
        )
        try:
            if STORAGE_STATE_PATH.exists():
                try:
                    state = json.loads(STORAGE_STATE_PATH.read_text(encoding="utf-8"))
                    cookies = state.get("cookies") if isinstance(state, dict) else None
                    if cookies:
                        await context.add_cookies(cookies)
                        logger.info("Memuat %s cookie dari sesi login tersimpan", len(cookies))
                except Exception:
                    logger.warning("Sesi login tersimpan tidak dapat dimuat", exc_info=True)
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(MASS_URL, wait_until="domcontentloaded", timeout=REQUEST_TIMEOUT_MS)
            if is_login_url(page.url):
                recovered = await auto_login_ukur_massal(context, page, reason="startup worker")
                if not recovered:
                    raise FfgAuthExpiredError("Session belum tersedia dan login otomatis gagal")
                await resume_paused_auth_jobs()
            loop = asyncio.get_running_loop()
            last_site_touch = loop.time()
            last_auth_check = 0.0
            next_auth_retry = 0.0
            while True:
                if loop.time() - last_auth_check >= AUTO_LOGIN_CHECK_SECONDS:
                    last_auth_check = loop.time()
                    if loop.time() >= next_auth_retry and await auth_recovery_required():
                        recovered = await auto_login_ukur_massal(
                            context, page, reason="permintaan recovery dari server", force_login=True,
                        )
                        if recovered:
                            await resume_paused_auth_jobs()
                            next_auth_retry = 0.0
                            last_site_touch = loop.time()
                        else:
                            next_auth_retry = loop.time() + AUTO_LOGIN_FAILURE_COOLDOWN_SECONDS
                job = (await asyncio.to_thread(api_request, "/api/internal/ffg-worker/claim", {"worker_id": WORKER_ID})).get("job")
                if not job:
                    if loop.time() - last_site_touch >= SESSION_KEEPALIVE_SECONDS:
                        await page.goto(MASS_URL, wait_until="domcontentloaded", timeout=REQUEST_TIMEOUT_MS)
                        if is_login_url(page.url):
                            recovered = await auto_login_ukur_massal(
                                context, page, reason="keepalive session", force_login=True,
                            )
                            if not recovered:
                                next_auth_retry = loop.time() + AUTO_LOGIN_FAILURE_COOLDOWN_SECONDS
                            else:
                                await resume_paused_auth_jobs()
                        last_site_touch = loop.time()
                        logger.info("Keepalive sesi Ukur Massal berhasil")
                    await asyncio.sleep(POLL_SECONDS)
                    continue
                logger.info("Memproses FFG job #%s (%s nomor)", job["id"], (job.get("payload") or {}).get("batch_size"))
                last_site_touch = loop.time()
                keep_alive = asyncio.create_task(heartbeat(int(job["id"])))
                try:
                    result = await process_job(page, job)
                    await asyncio.to_thread(api_request, "/api/internal/ffg-worker/complete", {"job_id": int(job["id"]), "worker_id": WORKER_ID, "result": result})
                except FfgAuthExpiredError as exc:
                    await asyncio.to_thread(api_request, "/api/internal/ffg-worker/pause-auth", {"job_id": int(job["id"]), "worker_id": WORKER_ID, "error": str(exc)})
                    logger.error("%s", exc)
                    recovered = await auto_login_ukur_massal(
                        context, page, reason=f"job #{job['id']} kedaluwarsa", force_login=True,
                    )
                    if recovered:
                        await resume_paused_auth_jobs()
                        next_auth_retry = 0.0
                    else:
                        next_auth_retry = loop.time() + AUTO_LOGIN_FAILURE_COOLDOWN_SECONDS
                except Exception as exc:
                    logger.exception("FFG job #%s gagal", job["id"])
                    await asyncio.to_thread(api_request, "/api/internal/ffg-worker/fail", {"job_id": int(job["id"]), "worker_id": WORKER_ID, "error": str(exc), "retry_delay_seconds": 300, "retryable": True})
                finally:
                    keep_alive.cancel()
                    await asyncio.gather(keep_alive, return_exceptions=True)
        finally:
            await context.close()


def main() -> None:
    acquire_singleton_lock()
    while True:
        try:
            asyncio.run(run_worker())
        except KeyboardInterrupt:
            raise SystemExit(130)
        except Exception:
            logger.exception(
                "Worker FFG mengalami kendala; proses dipulihkan otomatis dalam %s detik",
                WORKER_RESTART_SECONDS,
            )
            time.sleep(WORKER_RESTART_SECONDS)


if __name__ == "__main__":
    main()
