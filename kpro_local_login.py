from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", encoding="utf-8-sig")

from kpro_client import KproLoginSession


def project_path(env_name: str, default: str) -> Path:
    configured = Path(os.getenv(env_name, default).strip())
    return configured if configured.is_absolute() else ROOT / configured


async def run_login() -> int:
    username = os.getenv("KPRO_USERNAME", "").strip()
    password = os.getenv("KPRO_PASSWORD", "").strip()
    if not username or not password:
        print("KPRO_USERNAME atau KPRO_PASSWORD belum diisi di .env.")
        return 1

    session = KproLoginSession(
        login_url=os.getenv("KPRO_LOGIN_URL", "https://kpro.telkom.co.id/kpro/public/login"),
        otp_url=os.getenv("KPRO_OTP_URL", ""),
        endstate_url=os.getenv(
            "KPRO_ENDSTATE_URL",
            "https://kpro.telkom.co.id/kpro/newteknisi/fulendstate",
        ),
        username=username,
        password=password,
        storage_state_path=project_path(
            "KPRO_STORAGE_STATE",
            "sessions/kpro_storage_state.json",
        ),
        screenshot_dir=project_path("KPRO_SCREENSHOT_DIR", "downloads/kpro"),
        browser_name=os.getenv("KPRO_BROWSER", "edge"),
        headless=False,
        timeout_ms=max(30, int(os.getenv("KPRO_PAGE_TIMEOUT_SECONDS", "120"))) * 1000,
    )
    try:
        result = await session.start()
        while True:
            if result.status == "success":
                print(
                    "LOGIN KPRO BERHASIL. Session lokal sudah disimpan di:\n"
                    f"{session.storage_state_path.resolve()}"
                )
                return 0
            if result.status == "captcha_required":
                image_path = result.captcha_path or result.screenshot_path
                if image_path:
                    print(f"Captcha tersimpan: {image_path.resolve()}")
                    try:
                        os.startfile(image_path.resolve())  # type: ignore[attr-defined]
                    except Exception:
                        pass
                captcha = input("Masukkan captcha KPRO: ").strip()
                try:
                    result = await session.submit_captcha(captcha)
                except Exception as exc:
                    try:
                        screenshot_path = await session.capture_page("kpro_login_error")
                        print(f"Screenshot error tersimpan: {screenshot_path.resolve()}")
                    except Exception:
                        pass
                    print(f"LOGIN KPRO ERROR: {exc}")
                    return 1
                continue
            if result.status == "otp_required":
                otp = input("Masukkan OTP terbaru dari HCM Bot: ").strip()
                result = await session.submit_otp(otp)
                continue
            print(f"LOGIN KPRO GAGAL: {result.message}")
            return 1
    finally:
        await session.close()


def main() -> None:
    try:
        raise SystemExit(asyncio.run(run_login()))
    except KeyboardInterrupt:
        print("\nLogin dibatalkan.")
        raise SystemExit(130)


if __name__ == "__main__":
    main()
