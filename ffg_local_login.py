from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from playwright.async_api import async_playwright


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
MASS_URL = os.getenv("FFG_MASS_URL", "https://maintenance-bppn.treg6.my.id/ukur/massal").strip()
PROFILE_DIR = Path(os.getenv("FFG_BROWSER_PROFILE", "sessions/ffg_browser_profile"))
if not PROFILE_DIR.is_absolute():
    PROFILE_DIR = ROOT / PROFILE_DIR
STORAGE_STATE_PATH = Path(os.getenv("FFG_STORAGE_STATE_PATH", "sessions/ffg_storage_state.json"))
if not STORAGE_STATE_PATH.is_absolute():
    STORAGE_STATE_PATH = ROOT / STORAGE_STATE_PATH


def is_login_url(url: str) -> bool:
    return "/login" in str(url or "").lower()


async def autofill_login(page) -> bool:
    """Fill the verified Ukur Massal login form when local credentials exist."""
    username = os.getenv("FFG_USERNAME", "").strip()
    password = os.getenv("FFG_PASSWORD", "").strip()
    if not username or not password or not is_login_url(page.url):
        return False

    username_input = page.get_by_placeholder("Enter username")
    password_input = page.get_by_placeholder("••••••••")
    if not await username_input.count() or not await password_input.count():
        print("Form login Ukur Massal berubah; silakan isi login secara manual.")
        return False

    await username_input.fill(username)
    await password_input.fill(password)
    await page.get_by_role("button", name="Login").click()
    print("Akun lokal sudah diisikan. Menunggu hasil login Ukur Massal...")
    return True


async def wait_for_authenticated_page(context, initial_page, timeout_seconds: int = 600):
    """Wait until the login flow reaches a non-login page in this browser profile."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_seconds
    expected_host = urlparse(MASS_URL).hostname
    while loop.time() < deadline:
        pages = [page for page in context.pages if not page.is_closed()]
        for page in reversed(pages):
            parsed = urlparse(page.url)
            if parsed.hostname == expected_host and not is_login_url(page.url):
                return page
        if initial_page.is_closed() and not pages:
            raise RuntimeError("Jendela login ditutup sebelum login berhasil")
        await asyncio.sleep(1)
    raise TimeoutError("Login belum terdeteksi setelah 10 menit")


async def run_login() -> int:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(
            str(PROFILE_DIR), channel=os.getenv("FFG_BROWSER_CHANNEL", "msedge").strip() or None,
            headless=False,
        )
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(MASS_URL, wait_until="domcontentloaded", timeout=120_000)
            filled = await autofill_login(page)
            if not filled:
                print("Silakan login ke web Ukur Massal pada jendela browser.")
            print("Tidak perlu menekan ENTER. Jendela ini akan tertutup otomatis setelah login terdeteksi.")
            page = await wait_for_authenticated_page(context, page)
            await page.wait_for_load_state("domcontentloaded")
            STORAGE_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            state = await context.storage_state()
            STORAGE_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            print(f"Sesi login tersimpan dari {page.url}")
        except Exception as exc:
            print(f"LOGIN BELUM BERHASIL: {exc}")
            return 1
        finally:
            await context.close()
    base_url = (
        os.getenv("FFG_WORKER_API_BASE_URL", "").strip()
        or os.getenv("KPRO_WORKER_API_BASE_URL", "").strip()
    ).rstrip("/")
    token = os.getenv("FFG_WORKER_API_TOKEN", "").strip() or os.getenv("KPRO_WORKER_API_TOKEN", "").strip()
    if base_url and token:
        response = requests.post(
            f"{base_url}/api/internal/ffg-worker/resume-auth",
            json={}, headers={"Authorization": f"Bearer {token}"}, timeout=60,
        )
        response.raise_for_status()
        resumed = int((response.json() or {}).get("resumed") or 0)
        print(f"LOGIN BERHASIL. {resumed} antrean PAUSED_AUTH dikembalikan ke PENDING.")
    else:
        print("LOGIN BERHASIL. Konfigurasi API belum lengkap; antrean belum di-resume otomatis.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_login()))
