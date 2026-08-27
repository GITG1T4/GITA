from __future__ import annotations

import asyncio
import os
from pathlib import Path

import requests
from dotenv import load_dotenv
from playwright.async_api import async_playwright


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
MASS_URL = os.getenv("FFG_MASS_URL", "https://maintenance-bppn.treg6.my.id/ukur/massal").strip()
PROFILE_DIR = Path(os.getenv("FFG_BROWSER_PROFILE", "sessions/ffg_browser_profile"))
if not PROFILE_DIR.is_absolute():
    PROFILE_DIR = ROOT / PROFILE_DIR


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
            print("Silakan login ke web Ukur Massal pada jendela browser.")
            input("Setelah halaman Ukur Massal tampil, tekan ENTER di sini...")
            await page.wait_for_load_state("domcontentloaded")
            if "/login" in page.url:
                print("LOGIN BELUM BERHASIL: halaman masih berada di /login.")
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
