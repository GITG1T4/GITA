from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
OTP_FIELD_SELECTOR = (
    "input:not([type='hidden']):not([type='submit']):not([type='button'])"
    ":not([type='checkbox']):not([type='radio']):visible"
)
OTP_FIELD_TIMEOUT_MS = 15_000


class TacticalOtpPageError(RuntimeError):
    pass


@dataclass
class TacticalAuthResult:
    status: str
    message: str = ""
    captcha_path: Path | None = None
    current_url: str = ""


@dataclass
class TacticalCaptureResult:
    status: str
    message: str = ""
    screenshot_path: Path | None = None
    download_path: Path | None = None
    current_url: str = ""
    table_values: list[list[Any]] | None = None


class TacticalLoginSession:

    def __init__(
        self,
        *,
        login_url: str,
        otp_url: str,
        username: str,
        password: str,
        storage_state_path: Path,
        screenshot_dir: Path,
        browser_name: str = "chromium",
        headless: bool = True,
        timeout_ms: int = 120_000,
    ) -> None:
        self.login_url = login_url
        self.otp_url = otp_url
        self.username = username
        self.password = password
        self.storage_state_path = Path(storage_state_path)
        self.screenshot_dir = Path(screenshot_dir)
        self.browser_name = (browser_name or "chromium").strip().lower()
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.playwright: Any = None
        self.browser: Any = None
        self.context: Any = None
        self.page: Any = None

    async def start(self) -> TacticalAuthResult:
        from playwright.async_api import async_playwright

        self.storage_state_path.parent.mkdir(parents=True, exist_ok=True)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

        self.playwright = await async_playwright().start()
        browser_launcher = self.playwright.chromium
        launch_kwargs: dict[str, Any] = {
            "headless": self.headless,
            "args": [
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--renderer-process-limit=1",
                "--no-zygote",
            ],
        }
        if self.browser_name == "edge":
            launch_kwargs["channel"] = "msedge"
        elif self.browser_name == "chrome":
            launch_kwargs["channel"] = "chrome"

        self.browser = await browser_launcher.launch(**launch_kwargs)
        self.context = await self.browser.new_context(
            accept_downloads=True,
            viewport={"width": 1440, "height": 920},
            storage_state=str(self.storage_state_path) if self.storage_state_path.exists() else None,
        )
        self.page = await self.context.new_page()
        await self._goto_login_resilient()
        await self._wait_soft()

        if await self.is_authenticated():
            await self.save_state()
            return TacticalAuthResult("success", "Session Tactical masih aktif.", current_url=self.page.url)

        await self._fill_login_form()
        captcha_path = await self.capture_captcha()
        return TacticalAuthResult(
            "captcha_required",
            "Captcha Tactical sudah siap.",
            captcha_path=captcha_path,
            current_url=self.page.url,
        )

    async def refresh_captcha(self) -> Path:
        await self._goto_login_resilient()
        await self._wait_soft()
        await self._fill_login_form()
        return await self.capture_captcha()

    async def submit_captcha(self, captcha_text: str) -> TacticalAuthResult:
        if self.page is None:
            return TacticalAuthResult("error", "Session Tactical belum dimulai.")
        captcha_text = (captcha_text or "").strip()
        if not captcha_text:
            return TacticalAuthResult("captcha_required", "Captcha tidak boleh kosong.")

        try:
            await self._fill_captcha(captcha_text)
            await self._click_text(["Masuk", "Login", "Submit"])
            await self._wait_after_submit()
        except Exception as exc:
            if not self._is_navigation_race(exc):
                raise
            await self._wait_after_submit()

        if await self.is_otp_page():
            return await self._otp_page_result()
        if await self.is_authenticated():
            await self.save_state()
            return TacticalAuthResult("success", "Login Tactical berhasil tanpa OTP.", current_url=self.page.url)

        if await self.has_sso_timeout():
            return TacticalAuthResult("sso_timeout", "SSO Tactical timeout.", current_url=self.page.url)
        alert = await self.login_alert_text()
        if any(phrase in alert.upper() for phrase in ("TERKUNCI", "PASSWORD SALAH")):
            return TacticalAuthResult("locked", alert, current_url=self.page.url)

        captcha_path = await self.capture_captcha()
        return TacticalAuthResult(
            "captcha_required",
            alert or "Login belum berhasil. Kirim captcha baru yang terlihat.",
            captcha_path=captcha_path,
            current_url=self.page.url,
        )

    async def submit_otp(self, otp_text: str) -> TacticalAuthResult:
        if self.page is None:
            return TacticalAuthResult("error", "Session Tactical belum dimulai.")
        otp_text = "".join(ch for ch in (otp_text or "") if ch.isdigit())
        if len(otp_text) != 6:
            return TacticalAuthResult("otp_required", "OTP Tactical harus tepat 6 digit.")
        if await self.has_sso_timeout():
            return TacticalAuthResult("sso_timeout", "SSO Tactical timeout.", current_url=self.page.url)

        try:
            await self._fill_otp(otp_text)
            await self._click_text(["Submit", "Masuk", "Login"], required=False)
            await self._wait_after_submit()
        except Exception as exc:
            if not self._is_navigation_race(exc):
                raise
            await self._wait_after_submit()

        if await self.is_authenticated():
            await self.save_state()
            return TacticalAuthResult("success", "Login Tactical berhasil dan session sudah disimpan.", current_url=self.page.url)
        if await self.is_otp_page():
            return TacticalAuthResult("otp_required", "OTP belum diterima Tactical. Kirim ulang OTP terbaru.", current_url=self.page.url)
        if await self.is_login_page():
            captcha_path = await self.capture_captcha()
            return TacticalAuthResult(
                "captcha_required",
                "Tactical kembali ke halaman login. Ulangi captcha.",
                captcha_path=captcha_path,
                current_url=self.page.url,
            )
        return TacticalAuthResult("error", "Status login Tactical belum bisa dipastikan.", current_url=self.page.url)

    async def _otp_page_result(self) -> TacticalAuthResult:
        if await self.has_sso_timeout():
            return TacticalAuthResult("sso_timeout", "SSO Tactical timeout.", current_url=self.page.url)
        try:
            await self.page.locator(OTP_FIELD_SELECTOR).first.wait_for(state="visible", timeout=OTP_FIELD_TIMEOUT_MS)
        except Exception as exc:
            if await self.has_sso_timeout():
                return TacticalAuthResult("sso_timeout", "SSO Tactical timeout.", current_url=self.page.url)
            raise await self._otp_page_error() from exc
        return TacticalAuthResult("otp_required", "OTP Tactical diperlukan.", current_url=self.page.url)

    async def _otp_page_error(self) -> TacticalOtpPageError:
        try:
            state = await self.page.evaluate(
                "() => ({path: location.pathname, inputs: document.querySelectorAll('input').length,"
                " frames: document.querySelectorAll('iframe').length, text: document.body.innerText.trim().length})"
            )
        except Exception:
            state = None
        logger.warning("Halaman OTP Tactical tanpa kolom isian: %s", state)
        return TacticalOtpPageError("Halaman OTP Tactical terbuka tanpa kolom isian.")

    def _is_navigation_race(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return (
            "execution context was destroyed" in text
            or "most likely because of a navigation" in text
            or "navigation" in text and "context" in text
        )

    async def save_state(self) -> None:
        if self.context is not None:
            self.storage_state_path.parent.mkdir(parents=True, exist_ok=True)
            await self.context.storage_state(path=str(self.storage_state_path))

    async def close(self) -> None:
        for obj in (self.context, self.browser):
            if obj is not None:
                try:
                    await obj.close()
                except Exception:
                    pass
        if self.playwright is not None:
            try:
                await self.playwright.stop()
            except Exception:
                pass
        self.context = None
        self.browser = None
        self.playwright = None
        self.page = None

    async def is_login_page(self) -> bool:
        if self.page is None:
            return False
        url = (self.page.url or "").lower()
        if "/auth/login" in url:
            return True
        text = await self._body_text()
        return "username/nik" in text and "password" in text

    async def login_alert_text(self) -> str:
        try:
            return await self.page.evaluate(
                "() => [...document.querySelectorAll('.alert, .swal2-popup, .invalid-feedback')]"
                ".map(element => element.innerText.trim()).filter(Boolean).join(' / ').slice(0, 200)"
            )
        except Exception:
            return ""

    async def has_sso_timeout(self) -> bool:
        try:
            return 'SSO ERROR TIMEOUT' in (await self.page.locator('body').inner_text(timeout=3000)).upper()
        except Exception:
            return False

    async def is_otp_page(self) -> bool:
        if self.page is None:
            return False
        url = (self.page.url or "").lower()
        if "/auth/otp" in url:
            return True
        otp_selectors = (
            "input[name*='otp' i]",
            "input[id*='otp' i]",
            "input[placeholder*='otp' i]",
        )
        for selector in otp_selectors:
            try:
                locator = self.page.locator(selector)
                if await locator.count() and await locator.first.is_visible(timeout=800):
                    return True
            except Exception:
                continue
        try:
            digit_boxes = self.page.locator("input[maxlength='1']")
            if await digit_boxes.count() >= 4:
                return True
        except Exception:
            pass
        text = await self._body_text()
        return "one time password" in text or "ketik 6 kode otp" in text or "enter otp" in text

    async def _goto_login_resilient(self) -> None:
        if self.page is None:
            raise RuntimeError("Page Tactical belum tersedia.")
        try:
            await self.page.goto(
                self.login_url,
                wait_until="domcontentloaded",
                timeout=self.timeout_ms,
            )
            return
        except Exception as first_exc:
            if await self.is_login_page() or await self.is_authenticated():
                return
            try:
                await self.page.goto(
                    self.login_url,
                    wait_until="commit",
                    timeout=max(self.timeout_ms // 2, 30_000),
                )
                await self._wait_soft(1500)
                if await self.is_login_page() or await self.is_authenticated():
                    return
            except Exception:
                pass
            raise first_exc

    async def is_authenticated(self) -> bool:
        if self.page is None:
            return False
        if await self.is_login_page() or await self.is_otp_page():
            return False
        url = (self.page.url or "").lower()
        text = await self._body_text()
        return "dashboard" in url or "summary3" in url or "monitoring lensa" in text or "dashboard lensa" in text

    async def capture_captcha(self) -> Path:
        if self.page is None:
            raise RuntimeError("Page Tactical belum tersedia.")
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshot_dir / f"tactical_captcha_{int(time.time())}.png"
        selectors = [
            "img#CaptchaDiv",
            "img[src*='captcha' i]",
            "img[src*='captcha']",
            "canvas",
            ".captcha",
            "#captcha",
            "form",
        ]
        for selector in selectors:
            try:
                locator = self.page.locator(selector).first
                if await locator.count() and await locator.is_visible(timeout=1200):
                    await locator.screenshot(path=str(path))
                    return path
            except Exception:
                continue
        await self.page.screenshot(path=str(path), full_page=False)
        return path

    async def _fill_login_form(self) -> None:
        selected = await self.page.evaluate("""() => {
            for (const select of document.querySelectorAll('select')) {
                const option = [...select.options].find(o =>
                    (o.textContent || '').trim().toUpperCase() === 'SSO TELKOM AKSES');
                if (option) {
                    select.value = option.value;
                    select.dispatchEvent(new Event('change', {bubbles: true}));
                    return true;
                }
            }
            return false;
        }""")
        if not selected:
            raise RuntimeError('Pilihan SSO TELKOM AKSES tidak ditemukan; login dihentikan.')
        await self._fill_first(
            [
                "input[name='username']",
                "input[name='nik']",
                "input[placeholder*='Username']",
                "input[placeholder*='NIK']",
                "input[type='text']",
            ],
            self.username,
        )
        await self._fill_first(
            [
                "input[name='password']",
                "input[type='password']",
                "input[placeholder*='Password']",
            ],
            self.password,
        )

    async def _fill_captcha(self, value: str) -> None:
        if await self._fill_first(
            [
                "input#CaptchaInput",
                "input[name*='captcha']",
                "input[id*='captcha']",
                "input[placeholder*='captcha']",
                ".captcha input",
            ],
            value,
            raise_on_missing=False,
        ):
            return

        script = """([captchaValue, usernameValue]) => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const inputs = [...document.querySelectorAll('input')]
                .filter((el) => {
                    const type = (el.getAttribute('type') || 'text').toLowerCase();
                    return visible(el) && ['text', 'search', 'tel', 'number'].includes(type);
                })
                .filter((el) => (el.value || '').trim() !== usernameValue);
            if (!inputs.length) return false;
            const target = inputs[inputs.length - 1];
            target.focus();
            target.value = captchaValue;
            target.setAttribute('value', captchaValue);
            target.dispatchEvent(new Event('input', { bubbles: true }));
            target.dispatchEvent(new Event('change', { bubbles: true }));
            return true;
        }"""
        ok = await self.page.evaluate(script, [value, self.username])
        if not ok:
            raise RuntimeError("Field captcha Tactical tidak ditemukan.")

    async def _fill_otp(self, value: str) -> None:
        if not re.fullmatch(r"\d{6}", value):
            raise ValueError("OTP Tactical harus tepat 6 digit.")
        boxes = self.page.locator("input[maxlength='1']:visible")
        if await boxes.count() == 6:
            for index, digit in enumerate(value):
                await boxes.nth(index).fill(digit)
            return
        if await self._fill_first(
            [
                "input[name*='otp']",
                "input[id*='otp']",
                "input[placeholder*='OTP']",
                "input[placeholder*='otp']",
            ],
            value,
            raise_on_missing=False,
        ):
            return

        script = """(otpValue) => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const inputs = [...document.querySelectorAll('input')]
                .filter((el) => {
                    const type = (el.getAttribute('type') || 'text').toLowerCase();
                    return visible(el) && ['text', 'search', 'tel', 'number'].includes(type);
                });
            if (!inputs.length) return false;
            const digitBoxes = inputs.filter((el) => {
                const maxLength = Number(el.getAttribute('maxlength') || '0');
                const rect = el.getBoundingClientRect();
                return maxLength === 1 || rect.width <= 80;
            });
            if (digitBoxes.length >= otpValue.length) {
                [...otpValue].forEach((digit, index) => {
                    const input = digitBoxes[index];
                    input.focus();
                    input.value = digit;
                    input.setAttribute('value', digit);
                    input.dispatchEvent(new Event('input', { bubbles: true }));
                    input.dispatchEvent(new Event('change', { bubbles: true }));
                });
                return true;
            }
            const target = inputs[0];
            target.focus();
            target.value = otpValue;
            target.setAttribute('value', otpValue);
            target.dispatchEvent(new Event('input', { bubbles: true }));
            target.dispatchEvent(new Event('change', { bubbles: true }));
            return true;
        }"""
        ok = await self.page.evaluate(script, value)
        if not ok:
            raise await self._otp_page_error()

    async def _fill_first(self, selectors: list[str], value: str, *, raise_on_missing: bool = True) -> bool:
        if self.page is None:
            return False
        for selector in selectors:
            try:
                locator = self.page.locator(selector).first
                if await locator.count() and await locator.is_visible(timeout=1200):
                    await locator.fill(value, timeout=5000)
                    await locator.dispatch_event("input")
                    await locator.dispatch_event("change")
                    return True
            except Exception:
                continue
        if raise_on_missing:
            raise RuntimeError(f"Field Tactical tidak ditemukan untuk selector: {selectors[0]}")
        return False

    async def _click_text(self, texts: list[str], *, required: bool = True) -> None:
        if self.page is None:
            return
        wanted = [text.lower() for text in texts]
        script = """(wanted) => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const candidates = [...document.querySelectorAll('button, input[type="button"], input[type="submit"], a')]
                .filter((el) => visible(el));
            for (const el of candidates) {
                const text = String(el.value || el.textContent || '').trim().toLowerCase();
                if (wanted.some((item) => text === item || text.includes(item))) {
                    el.scrollIntoView({ block: 'center', inline: 'center' });
                    if (typeof el.click === 'function') {
                        el.click();
                    } else {
                        el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                    }
                    return true;
                }
            }
            return false;
        }"""
        ok = await self.page.evaluate(script, wanted)
        if not ok and required:
            raise RuntimeError(f"Tombol Tactical tidak ditemukan: {', '.join(texts)}")

    async def _wait_after_submit(self) -> None:
        await self._wait_soft(2500)
        try:
            await self.page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        await self._wait_soft(1000)

    async def _wait_soft(self, ms: int = 1200) -> None:
        if self.page is not None:
            await self.page.wait_for_timeout(ms)

    async def _body_text(self) -> str:
        if self.page is None:
            return ""
        try:
            text = await self.page.locator("body").inner_text(timeout=3000)
            return (text or "").lower()
        except Exception:
            return ""


class TacticalSummaryClient:
    def __init__(
        self,
        *,
        login_url: str,
        otp_url: str,
        summary_url: str,
        storage_state_path: Path,
        screenshot_dir: Path,
        browser_name: str = "chromium",
        headless: bool = True,
        timeout_ms: int = 120_000,
    ) -> None:
        self.login_url = login_url
        self.otp_url = otp_url
        self.summary_url = summary_url
        self.storage_state_path = Path(storage_state_path)
        self.screenshot_dir = Path(screenshot_dir)
        self.browser_name = (browser_name or "chromium").strip().lower()
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.playwright: Any = None
        self.browser: Any = None
        self.context: Any = None
        self.page: Any = None

    def _split_filter_values(self, value: str | list[str] | tuple[str, ...]) -> list[str]:
        if isinstance(value, (list, tuple, set)):
            pieces = [str(item) for item in value]
        else:
            pieces = re.split(r"[,|;]+", str(value or ""))
        return [piece.strip() for piece in pieces if piece and piece.strip()]

    def _safe_filter_name(self, *values: str) -> str:
        raw = "_".join(value for value in values if value)
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_")
        return (safe or "summary")[:160]

    async def capture_summary_teknisi(
        self,
        *,
        unit: str,
        craft: str | list[str] | tuple[str, ...],
    ) -> TacticalCaptureResult:
        craft_values = self._split_filter_values(craft)
        craft_label = ", ".join(craft_values) if craft_values else str(craft)
        craft_file_label = "_".join(craft_values) if craft_values else str(craft)

        if not self.storage_state_path.exists():
            return TacticalCaptureResult(
                "needs_login",
                "Session Tactical belum tersimpan. Jalankan /tacticallogin dulu.",
            )

        await self._open()
        try:
            await self.page.goto(self.summary_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            await self._wait_soft(1800)
            await self._wait_network_soft()

            if await self._is_login_or_otp_page():
                return TacticalCaptureResult(
                    "needs_login",
                    "Session Tactical sudah expired atau belum aktif. Jalankan /tacticallogin ulang.",
                    current_url=self.page.url,
                )

            if not await self._is_summary_page():
                await self._navigate_via_menu()

            if await self._is_login_or_otp_page():
                return TacticalCaptureResult(
                    "needs_login",
                    "Session Tactical expired saat membuka Summary Teknisi. Jalankan /tacticallogin ulang.",
                    current_url=self.page.url,
                )

            await self._select_filter_value("Unit", unit)
            for craft_value in craft_values:
                await self._wait_for_known_filter_option("Craft", craft_value, timeout_ms=15_000)
            await self._select_filter_value("Craft", craft_values or craft)
            await self._click_submit()
            await self._wait_network_soft()
            await self._wait_for_summary_result()
            table_values = await self._extract_visible_table_values()

            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_filter_name = self._safe_filter_name(unit, craft_file_label)
            screenshot_path = self.screenshot_dir / f"tactical_summary_{safe_filter_name}_{stamp}.png"
            await self.page.screenshot(path=str(screenshot_path), full_page=True)
            return TacticalCaptureResult(
                "success",
                f"Summary Teknisi berhasil dicapture untuk Unit {unit} dan Craft {craft_label}.",
                screenshot_path=screenshot_path,
                current_url=self.page.url,
                table_values=table_values,
            )
        finally:
            await self.close()

    async def fetch_monthly_presence(
        self,
        monthly_url: str,
        period: str,
        *,
        area: str = "AREA PAMASUKA",
        regional: str = "KALBAGBAR",
        witel: str = "PALANGKARAYA",
        unit: str = "ALL",
        craft: str = "",
    ) -> TacticalCaptureResult:
        if not re.fullmatch(r"\d{4}-\d{2}", str(period or "")):
            return TacticalCaptureResult("error", "Periode Tactical wajib berformat YYYY-MM.")
        if not self.storage_state_path.exists():
            return TacticalCaptureResult(
                "needs_login",
                "Session Tactical belum tersimpan. Jalankan /tacticallogin dulu.",
            )
        target_url = str(monthly_url or "").strip()
        if not target_url:
            return TacticalCaptureResult("error", "URL rekap bulanan Tactical belum dikonfigurasi.")

        await self._open()
        try:
            await self.page.goto(target_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            await self._wait_soft(1800)
            await self._wait_network_soft()
            if await self._is_login_or_otp_page():
                return TacticalCaptureResult(
                    "needs_login",
                    "Session Tactical expired saat membuka rekap bulanan.",
                    current_url=self.page.url,
                )

            period_input = self.page.locator("#filter, input[type='month']").first
            if not await period_input.count():
                return TacticalCaptureResult(
                    "error",
                    "Field bulan pada rekap Tactical tidak ditemukan.",
                    current_url=self.page.url,
                )
            await period_input.fill(period)
            await self._select_monthly_filter("#filter_area", area)
            await self._select_monthly_filter("#filter_regional", regional)
            await self._select_monthly_filter("#filter_witel, select[name='id_witel']", witel)
            if unit and unit.upper() != "ALL":
                await self._select_monthly_filter("#filter_unit, select[name='unit']", unit)
            if craft:
                await self._select_monthly_filter("#filter_craft, select[name='craft']", craft)

            submit = self.page.get_by_role("button", name="Submit", exact=True).first
            if not await submit.count():
                return TacticalCaptureResult(
                    "error",
                    "Tombol Submit rekap bulanan Tactical tidak ditemukan.",
                    current_url=self.page.url,
                )
            await submit.click(timeout=10_000)
            await self._wait_soft(1800)
            await self._wait_network_soft()
            download_path = await self._download_monthly_presence_excel(period)
            if not download_path:
                return TacticalCaptureResult(
                    "error",
                    "Download rekap bulanan Tactical gagal atau melewati batas waktu.",
                    current_url=self.page.url,
                )
            return TacticalCaptureResult(
                "success",
                f"Rekap bulanan Tactical {period} berhasil diunduh: {download_path.name}.",
                current_url=self.page.url,
                download_path=download_path,
            )
        finally:
            await self.close()

    async def _select_monthly_filter(self, selector: str, label: str) -> None:
        locator = self.page.locator(selector).first
        if not await locator.count():
            raise RuntimeError(f"Filter rekap bulanan Tactical tidak ditemukan: {label}")
        try:
            await locator.select_option(label=label, timeout=8000)
        except Exception:
            options = await locator.locator("option").all()
            matched_value = None
            wanted = str(label or "").strip().upper()
            for option in options:
                text = str(await option.text_content() or "").strip().upper()
                if text == wanted or wanted in text or text in wanted:
                    matched_value = await option.get_attribute("value")
                    break
            if matched_value is None:
                raise RuntimeError(f"Pilihan filter rekap Tactical tidak ditemukan: {label}")
            await locator.select_option(value=matched_value, timeout=8000)
        await self._wait_soft(500)

    async def _download_monthly_presence_excel(self, period: str) -> Path | None:
        if self.page is None:
            return None
        locator = self.page.locator("#download, button:has-text('Download XLSX')").first
        if not await locator.count() or not await locator.is_visible(timeout=3000):
            return None
        try:
            async with self.page.expect_download(timeout=180_000) as download_info:
                await locator.click(timeout=10_000)
            download = await download_info.value
            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            suggested = Path(download.suggested_filename or f"tactical_monthly_{period}.xls")
            suffix = suggested.suffix if suggested.suffix.lower() in {".xlsx", ".xls", ".csv"} else ".xls"
            target = self.screenshot_dir / f"tactical_monthly_{period}_{datetime.now():%Y%m%d_%H%M%S}{suffix}"
            await download.save_as(str(target))
            return target
        except Exception:
            return None

    async def fetch_technician_attendance(
        self,
        technician_url: str,
        target_date: date | None = None,
    ) -> TacticalCaptureResult:
        target_url = str(technician_url or "").strip()
        has_placeholder = bool(
            re.search(r"(?:service_area|craft_asal|craft)=index(?:&|$)", target_url, re.IGNORECASE)
        )
        if not target_url or has_placeholder:
            target_url = self.summary_url
        if not self.storage_state_path.exists():
            return TacticalCaptureResult(
                "needs_login",
                "Session Tactical belum tersimpan. Jalankan /tacticallogin dulu.",
            )

        await self._open()
        try:
            await self.page.goto(target_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            await self._wait_soft(2200)
            await self._wait_network_soft()
            if await self._is_login_or_otp_page():
                return TacticalCaptureResult(
                    "needs_login",
                    "Session Tactical expired saat membuka daftar teknisi.",
                    current_url=self.page.url,
                )
            if not await self._has_technician_headers():
                opened = await self._open_palangka_technician_detail()
                if opened:
                    await self._wait_soft(2500)
                    await self._wait_network_soft()
            if await self._is_login_or_otp_page():
                return TacticalCaptureResult(
                    "needs_login",
                    "Session Tactical expired saat membuka detail teknisi.",
                    current_url=self.page.url,
                )
            try:
                await self.page.wait_for_function(
                    """() => {
                        const text = document.body ? document.body.innerText.toUpperCase() : '';
                        return text.includes('NAMA TEKNISI')
                            && text.includes('NIK')
                            && text.includes('PRESENCE AT');
                    }""",
                    timeout=self.timeout_ms,
                )
            except Exception:
                await self._wait_soft(3000)
            download_path = await self._download_technician_excel()
            table_values = await self._extract_visible_table_values()
            if not table_values and not download_path:
                page_title = ""
                try:
                    page_title = (await self.page.title()).strip()
                except Exception:
                    pass
                detail = f" Halaman: {page_title}." if page_title else ""
                return TacticalCaptureResult(
                    "error",
                    "Tabel teknisi Tactical tidak ditemukan pada halaman yang dibuka." + detail,
                    current_url=self.page.url,
                )
            return TacticalCaptureResult(
                "success",
                (
                    f"Excel Tactical berhasil diunduh: {download_path.name}."
                    if download_path
                    else f"Daftar Tactical terbaca: {max(len(table_values) - 1, 0)} baris."
                ),
                current_url=self.page.url,
                table_values=table_values,
                download_path=download_path,
            )
        finally:
            await self.close()

    async def fetch_technician_master(self) -> TacticalCaptureResult:
        if not self.storage_state_path.exists():
            return TacticalCaptureResult(
                "needs_login",
                "Session Tactical belum tersimpan. Jalankan /tacticallogin dulu.",
            )
        await self._open()
        try:
            master_url = "https://tacticalpro.co.id/teknisi/detail/index/index/tk_teknisi/index/index/index/index"
            await self.page.goto(master_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            await self._wait_soft(2500)
            await self._wait_network_soft()
            if await self._is_login_or_otp_page():
                return TacticalCaptureResult(
                    "needs_login",
                    "Session Tactical expired saat membuka Manajemen Teknisi.",
                    current_url=self.page.url,
                )
            try:
                await self.page.wait_for_function(
                    """() => {
                        const text = document.body ? document.body.innerText.toUpperCase() : '';
                        return text.includes('LIST TEKNISI')
                            && text.includes('LABORCODE')
                            && text.includes('SERVICE AREA');
                    }""",
                    timeout=self.timeout_ms,
                )
            except Exception:
                await self._wait_soft(3000)
            download_path = await self._download_master_excel()
            if not download_path:
                return TacticalCaptureResult(
                    "error",
                    "Tombol Download pada Manajemen Teknisi tidak ditemukan atau file gagal diunduh.",
                    current_url=self.page.url,
                )
            return TacticalCaptureResult(
                "success",
                f"Master teknisi Tactical berhasil diunduh: {download_path.name}.",
                current_url=self.page.url,
                download_path=download_path,
            )
        finally:
            await self.close()

    async def _download_master_excel(self) -> Path | None:
        if self.page is None:
            return None
        selectors = (
            "a:has-text('Download')",
            "button:has-text('Download')",
            "a[href*='download' i]",
            "button[title*='Download' i]",
        )
        for selector in selectors:
            try:
                locator = self.page.locator(selector).first
                if not await locator.count() or not await locator.is_visible(timeout=1500):
                    continue
                async with self.page.expect_download(timeout=45_000) as download_info:
                    await locator.click(timeout=8000)
                download = await download_info.value
                self.screenshot_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                suggested = Path(download.suggested_filename or "tactical_master.xlsx")
                suffix = suggested.suffix if suggested.suffix.lower() in {".xlsx", ".xls", ".csv"} else ".xlsx"
                target = self.screenshot_dir / f"tactical_master_{stamp}{suffix}"
                await download.save_as(str(target))
                return target
            except Exception:
                continue
        return None

    async def _has_technician_headers(self) -> bool:
        if self.page is None:
            return False
        try:
            return bool(
                await self.page.evaluate(
                    """() => {
                        const text = document.body ? document.body.innerText.toUpperCase() : '';
                        return text.includes('NAMA TEKNISI')
                            && text.includes('NIK')
                            && text.includes('PRESENCE AT');
                    }"""
                )
            )
        except Exception:
            return False

    async def _open_palangka_technician_detail(self) -> bool:
        if self.page is None:
            return False
        if "summary3" not in (self.page.url or "").lower():
            await self.page.goto(self.summary_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            await self._wait_soft(2200)
            await self._wait_network_soft()
        script = r"""() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const rows = [...document.querySelectorAll('tr')]
                .filter(visible)
                .map((row) => {
                    const text = String(row.innerText || '').replace(/\s+/g, ' ').trim();
                    const numbers = (text.match(/\b\d{1,4}\b/g) || []).map(Number);
                    return { row, text, maxNumber: numbers.length ? Math.max(...numbers) : -1 };
                })
                .filter((item) => item.text.toUpperCase().includes('PALANGKARAYA'))
                .sort((a, b) => b.maxNumber - a.maxNumber);
            if (!rows.length) return false;
            const row = rows[0].row;
            const directLink = [...row.querySelectorAll('a')].find((el) =>
                String(el.getAttribute('href') || '').toLowerCase().includes('/teknisi/')
            );
            const controls = [...row.querySelectorAll('a, button, [onclick], td')].filter(visible);
            const target = directLink || controls[controls.length - 1];
            if (!target) return false;
            target.scrollIntoView({ block: 'center', inline: 'center' });
            target.click();
            return true;
        }"""
        try:
            return bool(await self.page.evaluate(script))
        except Exception:
            return False

    async def check_session_ready(self) -> TacticalCaptureResult:
        if not self.storage_state_path.exists():
            return TacticalCaptureResult(
                "needs_login",
                "Session Tactical belum tersimpan. Jalankan /tacticallogin dulu.",
            )

        await self._open()
        try:
            await self.page.goto(self.summary_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            await self._wait_soft(1800)
            await self._wait_network_soft()

            if await self._is_login_or_otp_page():
                return TacticalCaptureResult(
                    "needs_login",
                    "Session Tactical expired atau belum aktif. Jalankan /tacticallogin ulang.",
                    current_url=self.page.url,
                )

            if not await self._is_summary_page():
                await self._navigate_via_menu()
                await self._wait_network_soft()

            if await self._is_login_or_otp_page():
                return TacticalCaptureResult(
                    "needs_login",
                    "Session Tactical expired saat membuka Summary Teknisi. Jalankan /tacticallogin ulang.",
                    current_url=self.page.url,
                )

            if await self._is_summary_page():
                return TacticalCaptureResult("success", "Session Tactical aktif.", current_url=self.page.url)

            return TacticalCaptureResult(
                "error",
                "Status session Tactical belum bisa dipastikan.",
                current_url=self.page.url,
            )
        finally:
            await self.close()

    async def close(self) -> None:
        for obj in (self.context, self.browser):
            if obj is not None:
                try:
                    await obj.close()
                except Exception:
                    pass
        if self.playwright is not None:
            try:
                await self.playwright.stop()
            except Exception:
                pass
        self.context = None
        self.browser = None
        self.playwright = None
        self.page = None

    async def _open(self) -> None:
        from playwright.async_api import async_playwright

        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        self.playwright = await async_playwright().start()
        launch_kwargs: dict[str, Any] = {"headless": self.headless}
        if self.browser_name == "edge":
            launch_kwargs["channel"] = "msedge"
        elif self.browser_name == "chrome":
            launch_kwargs["channel"] = "chrome"
        try:
            self.browser = await self.playwright.chromium.launch(**launch_kwargs)
            self.context = await self.browser.new_context(
                accept_downloads=True,
                viewport={"width": 1920, "height": 1080},
                storage_state=str(self.storage_state_path),
            )
            self.page = await self.context.new_page()
        except BaseException:
            await self.close()
            raise

    async def _navigate_via_menu(self) -> None:
        try:
            await self.page.get_by_text("Monitoring Lensa", exact=True).hover(timeout=6000)
            await self._wait_soft(800)
            await self.page.get_by_text("Summary Teknisi", exact=True).click(timeout=8000)
            await self._wait_soft(1800)
            await self._wait_network_soft()
        except Exception:
            await self.page.goto(self.summary_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            await self._wait_soft(1800)
            await self._wait_network_soft()

    async def _select_filter_value(self, label: str, value: str | list[str] | tuple[str, ...]) -> None:
        values = self._split_filter_values(value)
        typed_value = values[0] if values else str(value)

        if await self._set_known_summary_filter(label, value):
            await self._wait_soft(1200)
            return

        if await self._field_has_value(label, value):
            return

        opened = await self._open_filter_control(label)
        if not opened:
            changed = await self._set_native_select_by_label(label, value)
            if changed or await self._field_has_value(label, value):
                return
            raise RuntimeError(f"Field filter Tactical tidak ditemukan: {label}")

        await self.page.keyboard.press("Control+A")
        await self.page.keyboard.type(typed_value, delay=20)
        await self._wait_soft(700)
        await self._click_option(typed_value)
        await self._wait_soft(500)

        if not await self._field_has_value(label, value):
            changed = await self._set_native_select_by_label(label, value)
            if not changed and not await self._field_has_value(label, value):
                raise RuntimeError(f"Gagal memilih {label}: {value}")

    async def _set_known_summary_filter(self, label: str, value: str | list[str] | tuple[str, ...]) -> bool:
        script = """([labelText, expected]) => {
            const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            const toExpectedList = (value) => {
                const raw = Array.isArray(value) ? value : String(value || '').split(/[,|;]+/);
                return raw.map((item) => String(item || '').trim()).filter(Boolean);
            };
            const fieldMap = {
                unit: '#filter_craft_asal',
                craft: '#filter_craft',
            };
            const selector = fieldMap[norm(labelText)];
            if (!selector) return false;
            const select = document.querySelector(selector);
            if (!select) return false;
            const expectedValues = toExpectedList(expected);
            const options = [...select.options];
            const matched = expectedValues.map((expectedValue) => {
                const expectedNorm = norm(expectedValue);
                return options.find((opt) => {
                    const text = norm(opt.textContent || opt.value);
                    return text === expectedNorm || text.includes(expectedNorm) || expectedNorm.includes(text);
                });
            });
            if (!matched.length || matched.some((option) => !option)) return false;
            if (select.multiple) {
                [...select.options].forEach((opt) => { opt.selected = false; });
                matched.forEach((option) => { option.selected = true; });
                if (window.jQuery) window.jQuery(select).val(matched.map((option) => option.value)).trigger('change');
            } else {
                const option = matched[0];
                select.value = option.value;
                option.selected = true;
                if (window.jQuery) window.jQuery(select).val(option.value).trigger('change');
            }
            select.dispatchEvent(new Event('input', { bubbles: true }));
            select.dispatchEvent(new Event('change', { bubbles: true }));
            return true;
        }"""
        return bool(await self.page.evaluate(script, [label, value]))

    async def _wait_for_known_filter_option(self, label: str, value: str, *, timeout_ms: int = 15_000) -> bool:
        selector = "#filter_craft_asal" if label.strip().lower() == "unit" else "#filter_craft"
        expected = value
        try:
            await self.page.wait_for_function(
                """([selector, expected]) => {
                    const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                    const select = document.querySelector(selector);
                    if (!select) return false;
                    const expectedNorm = norm(expected);
                    return [...select.options].some((opt) => {
                        const text = norm(opt.textContent || opt.value);
                        return text === expectedNorm || text.includes(expectedNorm) || expectedNorm.includes(text);
                    });
                }""",
                [selector, expected],
                timeout=timeout_ms,
            )
            return True
        except Exception:
            return False

    async def _field_has_value(self, label: str, value: str | list[str] | tuple[str, ...]) -> bool:
        script = """([labelText, expected]) => {
            const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            const expectedNorms = (Array.isArray(expected) ? expected : String(expected || '').split(/[,|;]+/))
                .map((item) => norm(item))
                .filter(Boolean);
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const labels = [...document.querySelectorAll('label, span, div, p')]
                .filter((el) => visible(el) && norm(el.textContent) === norm(labelText));
            for (const label of labels) {
                const labelRect = label.getBoundingClientRect();
                const candidates = [...document.querySelectorAll('select, input, .select2, .select2-container, .selection, [role="combobox"]')]
                    .filter((el) => visible(el))
                    .map((el) => ({ el, rect: el.getBoundingClientRect() }))
                    .filter(({ rect }) =>
                        rect.left >= labelRect.left - 25
                        && rect.left <= labelRect.left + 430
                        && rect.top >= labelRect.top - 5
                        && rect.top <= labelRect.top + 95
                    )
                    .sort((a, b) => a.rect.top - b.rect.top || a.rect.left - b.rect.left);
                for (const { el } of candidates) {
                    if (el.tagName === 'SELECT') {
                        const selected = [...el.selectedOptions].map((opt) => norm(opt.textContent || opt.value)).join(' ');
                        if (expectedNorms.every((expectedNorm) => selected.includes(expectedNorm))) return true;
                    } else {
                        const text = norm(el.textContent || el.value || '');
                        if (expectedNorms.every((expectedNorm) => text.includes(expectedNorm))) return true;
                    }
                }
            }
            return false;
        }"""
        return bool(await self.page.evaluate(script, [label, value]))

    async def _open_filter_control(self, label: str) -> bool:
        script = """(labelText) => {
            const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const labels = [...document.querySelectorAll('label, span, div, p')]
                .filter((el) => visible(el) && norm(el.textContent) === norm(labelText));
            for (const label of labels) {
                const labelRect = label.getBoundingClientRect();
                const candidates = [...document.querySelectorAll('.select2-container, .select2-selection, .selection, [role="combobox"], input, select')]
                    .filter((el) => visible(el))
                    .map((el) => ({ el, rect: el.getBoundingClientRect() }))
                    .filter(({ rect }) =>
                        rect.left >= labelRect.left - 25
                        && rect.left <= labelRect.left + 430
                        && rect.top >= labelRect.top - 5
                        && rect.top <= labelRect.top + 95
                    )
                    .sort((a, b) => a.rect.top - b.rect.top || a.rect.left - b.rect.left);
                for (const { el } of candidates) {
                    if (el.tagName === 'SELECT') continue;
                    const clearButtons = [...el.querySelectorAll('.select2-selection__choice__remove, .select2-selection__clear')];
                    clearButtons.forEach((btn) => btn.dispatchEvent(new MouseEvent('click', { bubbles: true })));
                    el.scrollIntoView({ block: 'center', inline: 'center' });
                    el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
                    el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
                    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                    if (typeof el.click === 'function') el.click();
                    return true;
                }
            }
            return false;
        }"""
        return bool(await self.page.evaluate(script, label))

    async def _set_native_select_by_label(self, label: str, value: str) -> bool:
        script = """([labelText, expected]) => {
            const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const labels = [...document.querySelectorAll('label, span, div, p')]
                .filter((el) => visible(el) && norm(el.textContent) === norm(labelText));
            for (const label of labels) {
                const labelRect = label.getBoundingClientRect();
                const selects = [...document.querySelectorAll('select')]
                    .filter((el) => visible(el))
                    .map((el) => ({ el, rect: el.getBoundingClientRect() }))
                    .filter(({ rect }) =>
                        rect.left >= labelRect.left - 25
                        && rect.left <= labelRect.left + 430
                        && rect.top >= labelRect.top - 5
                        && rect.top <= labelRect.top + 95
                    )
                    .sort((a, b) => a.rect.top - b.rect.top || a.rect.left - b.rect.left);
                for (const { el } of selects) {
                    const option = [...el.options].find((opt) => {
                        const text = norm(opt.textContent || opt.value);
                        return text === norm(expected) || text.includes(norm(expected));
                    });
                    if (option) {
                        el.value = option.value;
                        option.selected = true;
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                        if (window.jQuery) window.jQuery(el).trigger('change');
                        return true;
                    }
                }
            }
            return false;
        }"""
        return bool(await self.page.evaluate(script, [label, value]))

    async def _click_option(self, value: str) -> None:
        script = """(expected) => {
            const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const expectedNorm = norm(expected);
            const candidates = [...document.querySelectorAll('[role="option"], .select2-results__option, li, div, span')]
                .filter((el) => visible(el))
                .map((el) => ({ el, rect: el.getBoundingClientRect(), text: norm(el.textContent || el.value || '') }))
                .filter(({ text }) => text === expectedNorm || text.includes(expectedNorm))
                .sort((a, b) => b.rect.top - a.rect.top);
            if (!candidates.length) return false;
            const target = candidates[0].el;
            target.scrollIntoView({ block: 'center', inline: 'center' });
            target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
            target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
            target.dispatchEvent(new MouseEvent('click', { bubbles: true }));
            if (typeof target.click === 'function') target.click();
            return true;
        }"""
        ok = await self.page.evaluate(script, value)
        if not ok:
            raise RuntimeError(f"Pilihan Tactical tidak ditemukan: {value}")

    async def _click_submit(self) -> None:
        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const buttons = [...document.querySelectorAll('button, input[type="button"], input[type="submit"], a')]
                .filter((el) => visible(el))
                .map((el) => ({ el, text: String(el.value || el.textContent || '').trim().toLowerCase(), rect: el.getBoundingClientRect() }))
                .filter(({ text }) => text === 'submit')
                .sort((a, b) => a.rect.top - b.rect.top || a.rect.left - b.rect.left);
            if (!buttons.length) return false;
            const target = buttons[0].el;
            target.scrollIntoView({ block: 'center', inline: 'center' });
            target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
            target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
            target.dispatchEvent(new MouseEvent('click', { bubbles: true }));
            if (typeof target.click === 'function') target.click();
            return true;
        }"""
        ok = await self.page.evaluate(script)
        if not ok:
            raise RuntimeError("Tombol Submit Tactical tidak ditemukan.")

    async def _wait_for_summary_result(self) -> None:
        try:
            await self.page.wait_for_function(
                """() => {
                    const text = document.body ? document.body.innerText : '';
                    return text.includes('TOTAL TEKNISI')
                        && text.includes('TEKNISI MASUK')
                        && text.includes('PALANGKARAYA');
                }""",
                timeout=self.timeout_ms,
            )
        except Exception:
            await self._wait_soft(3500)

    async def _extract_visible_table_values(self) -> list[list[str]]:
        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const clean = (text) => String(text || '').replace(/\\s+/g, ' ').trim();
            const tables = [...document.querySelectorAll('table')].filter(visible);
            const requiredHeaders = ['NIK', 'NAMA TEKNISI', 'NAMA', 'PRESENCE AT', 'ABSEN', 'CRAFT'];
            let bestRows = [];
            let bestScore = -1;
            for (const table of tables) {
                const rows = [];
                for (const tr of [...table.querySelectorAll('tr')]) {
                    if (!visible(tr)) continue;
                    const cells = [...tr.querySelectorAll('th,td')].map((cell) => clean(cell.innerText || cell.textContent));
                    if (cells.some(Boolean)) rows.push(cells);
                }
                if (!rows.length) continue;
                const headerText = rows.slice(0, 5).flat().join(' | ').toUpperCase();
                const score = requiredHeaders.reduce((total, header) => total + (headerText.includes(header) ? 1 : 0), 0);
                if (score > bestScore || (score === bestScore && rows.length > bestRows.length)) {
                    bestScore = score;
                    bestRows = rows;
                }
            }
            if (bestScore >= 2) return bestRows;
            const rows = [];
            const candidates = [...document.querySelectorAll('[role="row"], .row')].filter(visible);
            for (const row of candidates) {
                const cells = [...row.querySelectorAll('[role="cell"], [role="columnheader"], .col, [class*="col-"]')]
                    .filter(visible)
                    .map((cell) => clean(cell.innerText || cell.textContent));
                if (cells.length > 1 && cells.some(Boolean)) rows.push(cells);
            }
            const candidateText = rows.slice(0, 5).flat().join(' | ').toUpperCase();
            const candidateScore = requiredHeaders.reduce((total, header) => total + (candidateText.includes(header) ? 1 : 0), 0);
            return candidateScore >= 2 ? rows : [];
        }"""
        try:
            rows = await self.page.evaluate(script)
            if not isinstance(rows, list):
                return []
            return [[str(cell or "") for cell in row] for row in rows if isinstance(row, list) and any(str(cell or "").strip() for cell in row)]
        except Exception:
            return []

    async def _download_technician_excel(self) -> Path | None:
        if self.page is None:
            return None
        selectors = (
            "a.buttons-excel",
            "button.buttons-excel",
            ".dt-button.buttons-excel",
            "a[title*='Excel' i]",
            "button[title*='Excel' i]",
        )
        for selector in selectors:
            try:
                locator = self.page.locator(selector).first
                if not await locator.count() or not await locator.is_visible(timeout=1000):
                    continue
                async with self.page.expect_download(timeout=30_000) as download_info:
                    await locator.click(timeout=5000)
                download = await download_info.value
                self.screenshot_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                suggested = Path(download.suggested_filename or "tactical_teknisi.xlsx")
                suffix = suggested.suffix if suggested.suffix.lower() in {".xlsx", ".xls", ".csv"} else ".xlsx"
                target = self.screenshot_dir / f"tactical_teknisi_{stamp}{suffix}"
                await download.save_as(str(target))
                return target
            except Exception:
                continue
        return None

    async def _is_login_or_otp_page(self) -> bool:
        url = (self.page.url or "").lower()
        if "/auth/login" in url or "/auth/otp" in url:
            return True
        text = await self._body_text()
        return ("username/nik" in text and "password" in text) or "one time password" in text

    async def _is_summary_page(self) -> bool:
        url = (self.page.url or "").lower()
        text = await self._body_text()
        return "summary3" in url or "dashboard teknisi lensa" in text

    async def _wait_network_soft(self) -> None:
        try:
            await self.page.wait_for_load_state("networkidle", timeout=12_000)
        except Exception:
            pass

    async def _wait_soft(self, ms: int = 1200) -> None:
        if self.page is not None:
            await self.page.wait_for_timeout(ms)

    async def _body_text(self) -> str:
        try:
            text = await self.page.locator("body").inner_text(timeout=4000)
            return (text or "").lower()
        except Exception:
            return ""
