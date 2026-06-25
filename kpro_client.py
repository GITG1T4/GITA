from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class KproAuthResult:
    status: str
    message: str = ""
    captcha_path: Path | None = None
    screenshot_path: Path | None = None
    current_url: str = ""


@dataclass
class KproCaptureResult:
    status: str
    message: str = ""
    screenshot_path: Path | None = None
    download_path: Path | None = None
    current_url: str = ""
    table_values: list[list[str]] | None = None


class KproLoginSession:
    def __init__(
        self,
        *,
        login_url: str,
        otp_url: str,
        endstate_url: str,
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
        self.endstate_url = endstate_url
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

    async def start(self) -> KproAuthResult:
        from playwright.async_api import async_playwright

        self.storage_state_path.parent.mkdir(parents=True, exist_ok=True)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

        self.playwright = await async_playwright().start()
        launch_kwargs: dict[str, Any] = {"headless": self.headless}
        if self.browser_name == "edge":
            launch_kwargs["channel"] = "msedge"
        elif self.browser_name == "chrome":
            launch_kwargs["channel"] = "chrome"

        self.browser = await self.playwright.chromium.launch(**launch_kwargs)
        self.context = await self.browser.new_context(
            accept_downloads=True,
            viewport={"width": 1440, "height": 920},
            storage_state=str(self.storage_state_path) if self.storage_state_path.exists() else None,
        )
        self.page = await self.context.new_page()
        self.page.set_default_timeout(self.timeout_ms)

        if self.storage_state_path.exists():
            await self.page.goto(self.endstate_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            await self._wait_after_navigation()
            if await self.is_authenticated():
                await self.save_state()
                return KproAuthResult("success", "Session KPRO masih aktif.", current_url=self.page.url)

        await self.page.goto(self.login_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        await self._wait_after_navigation()

        if await self.is_authenticated():
            await self.save_state()
            return KproAuthResult("success", "Session KPRO masih aktif.", current_url=self.page.url)

        if not self.username or not self.password:
            screenshot_path = await self.capture_page("kpro_missing_credentials")
            return KproAuthResult(
                "error",
                "KPRO_USERNAME atau KPRO_PASSWORD belum diisi di .env.",
                screenshot_path=screenshot_path,
                current_url=self.page.url,
            )

        await self._fill_login_form()
        await self._accept_terms_if_present()
        captcha_path = await self.capture_captcha()
        return KproAuthResult(
            "captcha_required",
            "Captcha KPRO sudah siap.",
            captcha_path=captcha_path,
            current_url=self.page.url,
        )

    async def submit_captcha(self, captcha_text: str) -> KproAuthResult:
        if self.page is None:
            return KproAuthResult("error", "Session KPRO belum dimulai.")

        captcha_text = (captcha_text or "").strip()
        if not captcha_text:
            return KproAuthResult("captcha_required", "Captcha tidak boleh kosong.")

        try:
            # KPRO reloads the login form after a failed captcha. Always refill the
            # credentials before submitting a retry so the next attempt is not sent
            # with empty username/password fields.
            await self._fill_login_form(raise_on_missing=False)
            await self._accept_terms_if_present()
            await self._fill_captcha(captcha_text)
            await self._accept_terms_if_present()
            await self._click_text(["Sign In", "Login", "Masuk", "Submit"])
            await self._wait_after_navigation()
        except Exception as exc:
            if not self._is_navigation_race(exc):
                raise
            await self._wait_after_navigation()

        if await self.is_otp_page():
            return KproAuthResult("otp_required", "OTP KPRO diperlukan.", current_url=self.page.url)
        if await self.is_authenticated():
            await self.save_state()
            return KproAuthResult("success", "Login KPRO berhasil tanpa OTP.", current_url=self.page.url)

        try:
            await self._fill_login_form()
            await self._accept_terms_if_present()
        except Exception:
            pass
        captcha_path = await self.capture_captcha()
        return KproAuthResult(
            "captcha_required",
            "Captcha/login KPRO belum diterima. Kirim captcha baru yang terlihat.",
            captcha_path=captcha_path,
            current_url=self.page.url,
        )

    async def submit_otp(self, otp_text: str) -> KproAuthResult:
        if self.page is None:
            return KproAuthResult("error", "Session KPRO belum dimulai.")

        otp_text = "".join(ch for ch in (otp_text or "") if ch.isdigit())
        if len(otp_text) < 4:
            return KproAuthResult("otp_required", "OTP terlalu pendek. Kirim OTP terbaru.")

        try:
            await self._fill_otp(otp_text)
            await self._click_text(["Verifikasi", "Verivikasi", "Verify", "Submit", "Login"])
            await self._wait_after_navigation()
        except Exception as exc:
            if not self._is_navigation_race(exc):
                raise
            await self._wait_after_navigation()

        # KPRO sometimes leaves the browser on the OTP page for a few seconds even
        # after a valid OTP, then the authenticated cookies become available. Do
        # not mark OTP as invalid until we have tried opening the protected page.
        for _ in range(3):
            if await self.is_authenticated():
                break
            try:
                await self.page.goto(self.endstate_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
                await self._wait_after_navigation()
            except Exception as exc:
                if not self._is_navigation_race(exc):
                    raise
                await self._wait_after_navigation()
            if await self.is_authenticated():
                break
            await self._wait_soft(1500)

        if await self.is_authenticated():
            await self.save_state()
            return KproAuthResult(
                "success",
                "Login KPRO berhasil dan session sudah disimpan.",
                current_url=self.page.url,
            )

        if await self.is_login_page():
            captcha_path = await self.capture_captcha()
            return KproAuthResult(
                "captcha_required",
                "KPRO kembali ke halaman login. Ulangi captcha.",
                captcha_path=captcha_path,
                current_url=self.page.url,
            )

        if await self.is_otp_page():
            screenshot_path = await self.capture_page("kpro_otp_rejected")
            return KproAuthResult(
                "otp_required",
                "OTP KPRO belum valid atau sudah expired. Kirim OTP terbaru.",
                screenshot_path=screenshot_path,
                current_url=self.page.url,
            )

        screenshot_path = await self.capture_page("kpro_after_otp_unknown")
        return KproAuthResult(
            "error",
            "OTP terkirim, tapi halaman KPRO Fulfillment Endstate belum terbuka.",
            screenshot_path=screenshot_path,
            current_url=self.page.url,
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
        if "/public/login" in url:
            return True
        text = await self._body_text()
        return "login to your account" in text or "captcha" in text and "sign in" in text

    async def is_otp_page(self) -> bool:
        if self.page is None:
            return False
        url = (self.page.url or "").lower()
        if "/public/otp" in url:
            return True
        text = await self._body_text()
        return "otp" in text and ("verifikasi" in text or "verify" in text or "kode" in text)

    async def is_authenticated(self) -> bool:
        if self.page is None:
            return False
        if await self.is_login_page() or await self.is_otp_page():
            return False
        url = (self.page.url or "").lower()
        text = await self._body_text()
        return "fulendstate" in url or "fulfillment endstate" in text or "last update bima" in text

    async def capture_captcha(self) -> Path:
        if self.page is None:
            raise RuntimeError("Page KPRO belum tersedia.")
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshot_dir / f"kpro_captcha_{int(time.time())}.png"
        selectors = [
            "img[src*='captcha']",
            "img[alt*='captcha' i]",
            ".captcha img",
            "form img",
            ".login-box img",
            ".card img",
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

    async def capture_page(self, label: str) -> Path:
        if self.page is None:
            raise RuntimeError("Page KPRO belum tersedia.")
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshot_dir / f"{label}_{int(time.time())}.png"
        await self.page.screenshot(path=str(path), full_page=False)
        return path

    async def _fill_login_form(self, *, raise_on_missing: bool = True) -> bool:
        username_ok = await self._fill_first(
            [
                "input[name='username']",
                "input[name='nik']",
                "input[id*='user' i]",
                "input[id*='nik' i]",
                "input[name*='user' i]",
                "input[name*='nik' i]",
                "input[placeholder*='username' i]",
                "input[placeholder*='nik' i]",
                "input[placeholder*='user' i]",
                "input[type='text']",
            ],
            self.username,
            raise_on_missing=raise_on_missing,
        )
        password_ok = await self._fill_first(
            [
                "input[name='password']",
                "input[id*='password' i]",
                "input[name*='password' i]",
                "input[id*='pass' i]",
                "input[name*='pass' i]",
                "input[placeholder*='password' i]",
                "input[placeholder*='sandi' i]",
                "input[type='password']",
            ],
            self.password,
            raise_on_missing=raise_on_missing,
        )
        return bool(username_ok and password_ok)

    async def _fill_captcha(self, value: str) -> None:
        if await self._fill_first(
            [
                "input[name*='captcha' i]",
                "input[id*='captcha' i]",
                "input[placeholder*='captcha' i]",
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
            raise RuntimeError("Field captcha KPRO tidak ditemukan.")

    async def _fill_otp(self, value: str) -> None:
        if await self._fill_first(
            [
                "input[name*='otp' i]",
                "input[id*='otp' i]",
                "input[placeholder*='otp' i]",
                "input[placeholder*='kode' i]",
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
            raise RuntimeError("Field OTP KPRO tidak ditemukan.")

    async def _accept_terms_if_present(self) -> None:
        if self.page is None:
            return
        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            let changed = false;
            for (const checkbox of document.querySelectorAll('input[type="checkbox"]')) {
                if (!visible(checkbox)) continue;
                if (!checkbox.checked) {
                    checkbox.checked = true;
                    checkbox.dispatchEvent(new Event('input', { bubbles: true }));
                    checkbox.dispatchEvent(new Event('change', { bubbles: true }));
                    changed = true;
                }
            }
            return changed;
        }"""
        try:
            await self.page.evaluate(script)
        except Exception:
            pass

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
        for frame in self.page.frames:
            if frame == self.page.main_frame:
                continue
            for selector in selectors:
                try:
                    locator = frame.locator(selector).first
                    if await locator.count() and await locator.is_visible(timeout=1200):
                        await locator.fill(value, timeout=5000)
                        await locator.dispatch_event("input")
                        await locator.dispatch_event("change")
                        return True
                except Exception:
                    continue
        if raise_on_missing:
            raise RuntimeError(f"Field KPRO tidak ditemukan untuk selector: {selectors[0]}")
        return False

    async def _click_text(self, texts: list[str]) -> None:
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
                const text = String(el.value || el.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                if (wanted.some((item) => text === item || text.includes(item))) {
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
        ok = await self.page.evaluate(script, wanted)
        if not ok:
            raise RuntimeError(f"Tombol KPRO tidak ditemukan: {', '.join(texts)}")

    async def _wait_after_navigation(self) -> None:
        await self._wait_soft(2500)
        try:
            await self.page.wait_for_load_state("networkidle", timeout=9000)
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

    def _is_navigation_race(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return "execution context was destroyed" in text or "navigation" in text and "context" in text


class KproEndstateClient:
    def __init__(
        self,
        *,
        login_url: str,
        endstate_url: str,
        storage_state_path: Path,
        screenshot_dir: Path,
        browser_name: str = "chromium",
        headless: bool = True,
        timeout_ms: int = 120_000,
    ) -> None:
        self.login_url = login_url
        self.endstate_url = endstate_url
        self.storage_state_path = Path(storage_state_path)
        self.screenshot_dir = Path(screenshot_dir)
        self.browser_name = (browser_name or "chromium").strip().lower()
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.playwright: Any = None
        self.browser: Any = None
        self.context: Any = None
        self.page: Any = None

    async def capture_endstate(
        self,
        *,
        territory: str = "",
        area: str = "",
        regional: str,
        branch: str = "",
        witel: str = "",
        mode: str,
        date_start: str,
        date_end: str,
        transaksi: str,
        product: str,
        reseller: str = "",
        tbg: str = "",
        homepassid: str = "",
    ) -> KproCaptureResult:
        if not self.storage_state_path.exists():
            return KproCaptureResult("needs_login", "Session KPRO belum tersimpan. Jalankan /kprologin dulu.")

        await self._open()
        try:
            await self._goto_with_retry(self.endstate_url)
            await self._wait_after_navigation()
            if await self._is_login_or_otp_page():
                return KproCaptureResult(
                    "needs_login",
                    "Session KPRO expired atau belum aktif. Jalankan /kprologin ulang.",
                    current_url=self.page.url,
                )

            # KPRO starts a default national query while the page is opening.
            # Wait until that request and its overlay are fully finished before
            # changing filters, otherwise its late response can overwrite the
            # Palangkaraya result after Submit.
            await self._wait_for_kpro_idle(min_wait_ms=1000)
            await self._set_select("Teritory", territory)
            await self._set_select("Area", area)
            await self._set_select("Regional", regional)
            if branch:
                await self._set_select("Branch", branch)
            elif witel:
                await self._set_select("Witel", witel)
            await self._set_select("Mode", mode)
            await self._set_select("Transaksi", transaksi)
            await self._set_select("Product", product)
            await self._set_select("Reseller", reseller)
            await self._set_select("TBG", tbg)
            await self._set_select("HOMEPASSID", homepassid)
            # Some KPRO dropdowns refresh the form state and reset Start/End to
            # the current month. Date fields must be written last.
            await self._set_date("Start", date_start, index=0)
            await self._set_date("End", date_end, index=1)
            await self._ensure_date_values(date_start, date_end)
            await self._ensure_endstate_filters(
                {
                    "Teritory": territory,
                    "Area": area,
                    "Regional": regional,
                    "Branch": branch or witel,
                    "Mode": mode,
                    "Transaksi": transaksi,
                    "Product": product,
                    "Reseller": reseller,
                    "TBG": tbg,
                    "HOMEPASSID": homepassid,
                },
                date_start=date_start,
                date_end=date_end,
            )

            await self._click_submit()
            await self._wait_for_result()
            await self._ensure_result_scope(branch or witel)
            clicked_total, download_path = await self._click_bottom_right_total()
            if clicked_total:
                await self._wait_for_kpro_idle()
                await self._wait_after_navigation()
            table_values = await self._extract_largest_table_values()

            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            screenshot_path = self.screenshot_dir / f"kpro_endstate_{stamp}.png"
            await self.page.screenshot(path=str(screenshot_path), full_page=True)
            message = "KPRO Endstate berhasil dicapture."
            if not clicked_total:
                message += " Total kanan bawah belum terdeteksi sebagai elemen klik, capture tetap dikirim."
            elif download_path:
                message += f" File detail berhasil diunduh: {download_path.name}"
            return KproCaptureResult(
                "success",
                message,
                screenshot_path=screenshot_path,
                download_path=download_path,
                current_url=self.page.url,
                table_values=table_values,
            )
        finally:
            await self.close()

    async def check_session_ready(self) -> KproCaptureResult:
        if not self.storage_state_path.exists():
            return KproCaptureResult("needs_login", "Session KPRO belum tersimpan. Jalankan /kprologin dulu.")

        await self._open()
        try:
            await self._goto_with_retry(self.endstate_url)
            await self._wait_after_navigation()
            if await self._is_login_or_otp_page():
                return KproCaptureResult(
                    "needs_login",
                    "Session KPRO expired atau belum aktif. Jalankan /kprologin ulang.",
                    current_url=self.page.url,
                )
            return KproCaptureResult("success", "Session KPRO aktif.", current_url=self.page.url)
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
        self.browser = await self.playwright.chromium.launch(**launch_kwargs)
        self.context = await self.browser.new_context(
            accept_downloads=True,
            viewport={"width": 1920, "height": 1080},
            storage_state=str(self.storage_state_path),
        )
        self.page = await self.context.new_page()
        self.page.set_default_timeout(self.timeout_ms)

    async def _is_login_or_otp_page(self) -> bool:
        url = (self.page.url or "").lower()
        if "/public/login" in url or "/public/otp" in url:
            return True
        text = await self._body_text()
        return "login to your account" in text or "captcha" in text and "sign in" in text or "otp" in text

    async def _goto_with_retry(self, url: str, *, attempts: int = 3) -> None:
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                await self.page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
                return
            except Exception as exc:
                last_error = exc
                if attempt >= attempts:
                    break
                await self._wait_soft(2500 * attempt)
        if last_error is not None:
            raise last_error

    async def _set_select(self, label: str, expected: str) -> None:
        if not expected:
            return
        script = """([labelText, expectedText]) => {
            const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const ownText = (el) => {
                let text = '';
                for (const node of el.childNodes || []) {
                    if (node.nodeType === Node.TEXT_NODE) text += ` ${node.textContent || ''}`;
                }
                return norm(text || el.getAttribute('aria-label') || el.getAttribute('placeholder') || '');
            };
            const labelNorm = norm(labelText);
            const expectedNorm = norm(expectedText);
            const optionMatches = (opt) => {
                const text = norm(opt.textContent || opt.value);
                return text === expectedNorm || text.includes(expectedNorm) || expectedNorm.includes(text);
            };
            const selectOption = (select) => [...select.options || []].find(optionMatches);
            const controlBlob = (select) => norm([
                select.name,
                select.id,
                select.getAttribute('aria-label'),
                select.getAttribute('placeholder'),
                select.closest('[class], [id]')?.className,
                select.closest('[class], [id]')?.id,
            ].join(' '));
            const setSelect = (select, option) => {
                try {
                    const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')?.set;
                    if (setter) setter.call(select, option.value);
                    else select.value = option.value;
                } catch (_) {
                    select.value = option.value;
                }
                for (const opt of select.options || []) opt.selected = opt === option;
                select.setAttribute('value', option.value);
                select.dispatchEvent(new Event('input', { bubbles: true }));
                select.dispatchEvent(new Event('change', { bubbles: true }));
                if (window.jQuery) {
                    try {
                        window.jQuery(select).val(option.value).trigger('input').trigger('change');
                    } catch (_) {}
                }
                return true;
            };
            const findByLabel = () => {
                const nodes = [...document.querySelectorAll('label, span, div, p, small')]
                    .filter((el) => visible(el))
                    .filter((el) => {
                        const text = ownText(el).replace(':', '');
                        const allText = norm(el.textContent).replace(':', '');
                        return text === labelNorm || text.includes(labelNorm) || allText === labelNorm;
                    });
                for (const node of nodes) {
                    let current = node;
                    for (let depth = 0; depth < 6 && current; depth += 1) {
                        const selects = current.querySelectorAll ? [...current.querySelectorAll('select')] : [];
                        const match = selects.find((select) => selectOption(select));
                        if (match) return match;
                        current = current.parentElement;
                    }
                    let sibling = node.nextElementSibling;
                    for (let i = 0; i < 6 && sibling; i += 1) {
                        const selects = [
                            ...(sibling.matches && sibling.matches('select') ? [sibling] : []),
                            ...(sibling.querySelectorAll ? [...sibling.querySelectorAll('select')] : []),
                        ];
                        const match = selects.find((select) => selectOption(select));
                        if (match) return match;
                        sibling = sibling.nextElementSibling;
                    }
                }
                return null;
            };
            const selectByName = () => {
                return [...document.querySelectorAll('select')]
                    .find((select) => controlBlob(select).includes(labelNorm) && selectOption(select));
            };
            const selectByOption = () => {
                const matches = [...document.querySelectorAll('select')]
                    .filter((select) => selectOption(select));
                return matches.length === 1 ? matches[0] : null;
            };
            const selectByKproFallback = () => {
                const selects = [...document.querySelectorAll('select')];
                if (labelNorm.includes('regional')) {
                    return selects.find((select) => [...select.options || []].some((opt) => optionMatches(opt)));
                }
                if (labelNorm.includes('branch') || labelNorm.includes('witel')) {
                    return selects.find((select) => [...select.options || []].some((opt) => optionMatches(opt)));
                }
                if (labelNorm.includes('mode')) {
                    return selects.find((select) => [...select.options || []].some((opt) => optionMatches(opt)));
                }
                if (labelNorm.includes('transaksi')) {
                    return selects.find((select) => [...select.options || []].some((opt) => ['create', 'modify', 'pda', 'modo'].includes(norm(opt.textContent || opt.value))));
                }
                if (labelNorm.includes('product')) {
                    return selects.find((select) => [...select.options || []].some((opt) => ['indihome', 'astinet', 'vpn ip'].includes(norm(opt.textContent || opt.value))));
                }
                return null;
            };
            const select = findByLabel() || selectByName() || selectByKproFallback() || selectByOption();
            if (!select) return false;
            const option = selectOption(select);
            if (!option) return false;
            return setSelect(select, option);
        }"""
        ok = await self.page.evaluate(script, [label, expected])
        if ok:
            await self._wait_after_field_change()
            return
        if await self._set_select2_like(label, expected):
            await self._wait_after_field_change()
            return
        raise RuntimeError(f"Gagal memilih filter KPRO {label}: {expected}")

    async def _set_select2_like(self, label: str, expected: str) -> bool:
        try:
            opened = await self.page.evaluate(
                """(labelText) => {
                    const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                    const visible = (el) => {
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
                    };
                    const labelNorm = norm(labelText);
                    const nodes = [...document.querySelectorAll('label, span, div, p')]
                        .filter((el) => visible(el) && norm(el.textContent).replace(':', '').includes(labelNorm));
                    for (const node of nodes) {
                        let current = node;
                        for (let depth = 0; depth < 5 && current; depth += 1) {
                            const target = current.querySelector && current.querySelector('.select2-selection, .select2-choice, [role="combobox"]');
                            if (target && visible(target)) {
                                target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
                                target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
                                target.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                                if (typeof target.click === 'function') target.click();
                                return true;
                            }
                            current = current.parentElement;
                        }
                    }
                    return false;
                }""",
                label,
            )
            if not opened:
                return False
            await self._wait_soft(700)
            await self.page.keyboard.type(expected, delay=20)
            await self._wait_soft(500)
            await self.page.keyboard.press("Enter")
            return True
        except Exception:
            return False

    async def _set_date(self, label: str, value: str, *, index: int) -> None:
        if not value:
            return
        if await self._fill_date_input_like_user(value, index=index):
            await self._wait_after_field_change()
            return
        script = """([labelText, valueText, fallbackIndex]) => {
            const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            const isDateLike = (text) => /^\\d{4}-\\d{2}-\\d{2}$/.test(String(text || '').trim());
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const setInput = (input) => {
                input.focus();
                try {
                    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
                    if (setter) setter.call(input, valueText);
                    else input.value = valueText;
                } catch (_) {
                    input.value = valueText;
                }
                input.setAttribute('value', valueText);
                input.dispatchEvent(new Event('input', { bubbles: true }));
                input.dispatchEvent(new Event('change', { bubbles: true }));
                input.blur();
                return true;
            };
            const dateInputs = [...document.querySelectorAll('input')]
                .filter((input) => visible(input))
                .filter((input) => {
                    const blob = norm(`${input.name} ${input.id} ${input.placeholder} ${input.type}`);
                    return input.type === 'date'
                        || blob.includes('start')
                        || blob.includes('end')
                        || blob.includes('date')
                        || isDateLike(input.value)
                        || isDateLike(input.getAttribute('value'));
                });
            if (dateInputs[fallbackIndex]) return setInput(dateInputs[fallbackIndex]);

            const labelNorm = norm(labelText);
            const nodes = [...document.querySelectorAll('label, span, div, p, small')]
                .filter((el) => visible(el))
                .filter((el) => {
                    const text = norm(el.textContent).replace(':', '');
                    return text === labelNorm || text.includes(labelNorm);
                });
            for (const node of nodes) {
                let current = node;
                for (let depth = 0; depth < 6 && current; depth += 1) {
                    const input = current.querySelector && current.querySelector('input');
                    if (input && visible(input)) return setInput(input);
                    current = current.parentElement;
                }
                let sibling = node.nextElementSibling;
                for (let i = 0; i < 6 && sibling; i += 1) {
                    const input = sibling.matches && sibling.matches('input') ? sibling : sibling.querySelector && sibling.querySelector('input');
                    if (input && visible(input)) return setInput(input);
                    sibling = sibling.nextElementSibling;
                }
            }
            return false;
        }"""
        ok = await self.page.evaluate(script, [label, value, index])
        if not ok:
            raise RuntimeError(f"Gagal mengisi tanggal KPRO {label}: {value}")
        await self._wait_after_field_change()

    async def _fill_date_input_like_user(self, value: str, *, index: int) -> bool:
        """Fill KPRO date inputs through Playwright so the page framework stores it."""
        try:
            input_index = await self.page.evaluate(
                """(fallbackIndex) => {
                    const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                    const isDateLike = (text) => /^\\d{4}-\\d{2}-\\d{2}$/.test(String(text || '').trim());
                    const visible = (el) => {
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
                    };
                    const allInputs = [...document.querySelectorAll('input')];
                    const dateInputs = allInputs
                        .filter((input) => visible(input))
                        .filter((input) => {
                            const blob = norm(`${input.name} ${input.id} ${input.placeholder} ${input.type}`);
                            return input.type === 'date'
                                || blob.includes('start')
                                || blob.includes('end')
                                || blob.includes('date')
                                || isDateLike(input.value)
                                || isDateLike(input.getAttribute('value'));
                        });
                    const target = dateInputs[fallbackIndex];
                    return target ? allInputs.indexOf(target) : -1;
                }""",
                index,
            )
            if not isinstance(input_index, int) or input_index < 0:
                return False

            locator = self.page.locator("input").nth(input_index)
            await locator.scroll_into_view_if_needed(timeout=5000)
            await locator.click(timeout=5000)
            await locator.press("Control+A")
            await locator.type(value, delay=20)
            await locator.press("Tab")
            current = await locator.input_value(timeout=5000)
            return current == value
        except Exception:
            return False

    async def _ensure_date_values(self, start_value: str, end_value: str) -> None:
        script = """([startValue, endValue]) => {
            const norm = (text) => String(text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            const isDateLike = (text) => /^\\d{4}-\\d{2}-\\d{2}$/.test(String(text || '').trim());
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const dateInputs = [...document.querySelectorAll('input')]
                .filter((input) => visible(input))
                .filter((input) => {
                    const blob = norm(`${input.name} ${input.id} ${input.placeholder} ${input.type}`);
                    return input.type === 'date'
                        || blob.includes('start')
                        || blob.includes('end')
                        || blob.includes('date')
                        || isDateLike(input.value)
                        || isDateLike(input.getAttribute('value'));
                });
            return {
                found: dateInputs.length,
                start: dateInputs[0]?.value || '',
                end: dateInputs[1]?.value || '',
                ok: (dateInputs[0]?.value || '') === startValue && (dateInputs[1]?.value || '') === endValue,
            };
        }"""
        state = await self.page.evaluate(script, [start_value, end_value])
        if isinstance(state, dict) and state.get("ok"):
            return

        await self._set_date("Start", start_value, index=0)
        await self._set_date("End", end_value, index=1)
        state = await self.page.evaluate(script, [start_value, end_value])
        if isinstance(state, dict) and state.get("ok"):
            return

        found = state.get("found", "-") if isinstance(state, dict) else "-"
        current_start = state.get("start", "-") if isinstance(state, dict) else "-"
        current_end = state.get("end", "-") if isinstance(state, dict) else "-"
        raise RuntimeError(
            "Tanggal KPRO belum sesuai sebelum Submit. "
            f"Found={found}, Start={current_start}, End={current_end}"
        )

    async def _ensure_endstate_filters(
        self,
        expected: dict[str, str],
        *,
        date_start: str,
        date_end: str,
    ) -> None:
        """Verify the Fulfillment Endstate filter panel before Submit.

        KPRO has several dropdowns with the same option labels. The safest
        contract for this page is its visual order in the filter panel:
        Teritory, Area, Regional, Branch, Mode, then Transaksi, Product,
        Reseller, TBG, HOMEPASSID.
        """
        script = """([expected, dateStart, dateEnd]) => {
            const clean = (text) => String(text || '').replace(/\\s+/g, ' ').trim();
            const norm = (text) => clean(text).toLowerCase();
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const selectedText = (select) => {
                const opt = select.selectedOptions && select.selectedOptions[0];
                return clean(opt?.textContent || opt?.value || select.value || '');
            };
            const selects = [...document.querySelectorAll('select')]
                .filter(visible)
                .map((select) => ({ select, rect: select.getBoundingClientRect(), text: selectedText(select) }))
                .sort((a, b) => (Math.round(a.rect.top) - Math.round(b.rect.top)) || (a.rect.left - b.rect.left));
            const labels = ['Teritory', 'Area', 'Regional', 'Branch', 'Mode', 'Transaksi', 'Product', 'Reseller', 'TBG', 'HOMEPASSID'];
            const actual = {};
            labels.forEach((label, idx) => {
                actual[label] = selects[idx]?.text || '';
            });
            const mismatches = [];
            for (const label of labels) {
                const want = clean(expected[label]);
                if (!want) continue;
                const got = clean(actual[label]);
                if (norm(got) !== norm(want)) mismatches.push(`${label}: ${got || '-'} != ${want}`);
            }

            const dateInputs = [...document.querySelectorAll('input')]
                .filter(visible)
                .filter((input) => {
                    const blob = norm(`${input.name} ${input.id} ${input.placeholder} ${input.type}`);
                    return input.type === 'date'
                        || blob.includes('start')
                        || blob.includes('end')
                        || /^\\d{4}-\\d{2}-\\d{2}$/.test(clean(input.value));
                })
                .map((input) => clean(input.value));
            if ((dateInputs[0] || '') !== dateStart) mismatches.push(`Start: ${dateInputs[0] || '-'} != ${dateStart}`);
            if ((dateInputs[1] || '') !== dateEnd) mismatches.push(`End: ${dateInputs[1] || '-'} != ${dateEnd}`);

            return { ok: mismatches.length === 0, mismatches, actual, dateInputs };
        }"""
        state = await self.page.evaluate(script, [expected, date_start, date_end])
        if isinstance(state, dict) and state.get("ok"):
            return
        mismatches = state.get("mismatches", []) if isinstance(state, dict) else []
        detail = "; ".join(str(item) for item in mismatches) or "filter tidak terbaca"
        raise RuntimeError(f"Filter KPRO tidak sesuai sebelum Submit: {detail}")

    async def _click_submit(self) -> None:
        response_timeout_ms = max(self.timeout_ms, 180_000)
        clicked = False
        for selector in (
            "button:has-text('Submit')",
            "input[type='submit']",
            "input[type='button'][value*='Submit']",
            "a:has-text('Submit')",
        ):
            try:
                locator = self.page.locator(selector).first
                if await locator.count() > 0:
                    await locator.scroll_into_view_if_needed(timeout=5000)
                    async with self.page.expect_response(
                        lambda response: (
                            "/kpro/newteknisi/datafulendstate" in response.url
                            and response.request.method == "POST"
                        ),
                        timeout=response_timeout_ms,
                    ):
                        await locator.click(timeout=8000, force=True)
                    clicked = True
                    break
            except Exception:
                pass

        if clicked:
            await self._wait_after_navigation()
            return

        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const candidates = [...document.querySelectorAll('button, input[type="button"], input[type="submit"], a')]
                .filter((el) => visible(el));
            const target = candidates.find((el) => {
                const text = String(el.value || el.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                return text === 'submit' || text.includes('submit') || text.includes('tampilkan');
            });
            if (!target) return false;
            target.scrollIntoView({ block: 'center', inline: 'center' });
            target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
            target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
            target.dispatchEvent(new MouseEvent('click', { bubbles: true }));
            if (typeof target.click === 'function') target.click();
            return true;
        }"""
        ok = await self.page.evaluate(script)
        if not ok:
            raise RuntimeError("Tombol Submit KPRO tidak ditemukan.")
        await self._wait_after_navigation()

    async def _ensure_result_scope(self, branch: str) -> None:
        """Reject a late national response before attempting the XLS export."""
        if not branch or branch.strip().upper() == "ALL":
            return
        state = await self.page.evaluate(
            """() => {
                const clean = (text) => String(text || '').replace(/\\s+/g, ' ').trim();
                const visible = (el) => {
                    const style = window.getComputedStyle(el);
                    const rect = el.getBoundingClientRect();
                    return style.display !== 'none' && style.visibility !== 'hidden'
                        && rect.width > 0 && rect.height > 0;
                };
                const tables = [...document.querySelectorAll('table')]
                    .filter(visible)
                    .sort((a, b) => b.querySelectorAll('td, th').length - a.querySelectorAll('td, th').length);
                const rows = tables[0] ? [...tables[0].querySelectorAll('tr')].filter(visible) : [];
                const labels = rows.map((row) => clean(row.querySelector('td, th')?.textContent || ''));
                return {
                    regionalRows: labels.filter((label) => /^REGIONAL\\s+\\d+$/i.test(label)),
                    stoRows: labels.filter((label) => /^[A-Z]{2,4}$/.test(label)),
                    tail: labels.slice(-5),
                };
            }"""
        )
        regional_rows = state.get("regionalRows", []) if isinstance(state, dict) else []
        sto_rows = state.get("stoRows", []) if isinstance(state, dict) else []
        if regional_rows or not sto_rows:
            tail = state.get("tail", []) if isinstance(state, dict) else []
            raise RuntimeError(
                "Hasil KPRO tidak mengikuti filter Branch "
                f"{branch}; respons nasional terlambat terdeteksi. "
                f"Baris akhir: {tail}"
            )

    async def _get_result_state(self) -> dict[str, Any]:
        script = """() => {
            const clean = (text) => String(text || '').replace(/\\s+/g, ' ').trim();
            const lower = (text) => clean(text).toLowerCase();
            const numeric = (text) => /^[-+]?\\d[\\d.,]*$/.test(clean(text));
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const visibleText = (el) => visible(el) ? lower(el.textContent || el.value || '') : '';
            const loadingSelectors = [
                '.blockUI', '.blockOverlay', '.loading', '.loader', '.preloader',
                '.spinner', '.spinner-border', '.modal-backdrop', '#modalOverlay',
                '[aria-busy="true"]'
            ];
            const loadingBySelector = loadingSelectors.some((selector) => {
                return [...document.querySelectorAll(selector)].some((el) => {
                    if (!visible(el)) return false;
                    const text = visibleText(el);
                    return !text || /please wait|loading|memuat|processing|harap tunggu/.test(text);
                });
            });
            const tables = [...document.querySelectorAll('table')]
                .filter(visible)
                .map((table) => {
                    const rows = [...table.querySelectorAll('tr')].filter(visible);
                    const score = rows.reduce((total, row) => total + row.querySelectorAll('td, th').length, 0);
                    return { table, rows, score };
                })
                .sort((a, b) => b.score - a.score);
            const rows = tables.length ? tables[0].rows : [];
            const body = lower(document.body?.textContent || '');
            const nasionalRow = [...rows].reverse().find((row) => /nasional/i.test(row.textContent || ''));
            let nasionalTotal = '';
            if (nasionalRow) {
                const numericCells = [...nasionalRow.querySelectorAll('td, th')]
                    .filter(visible)
                    .filter((cell) => numeric(cell.textContent));
                nasionalTotal = clean(numericCells[numericCells.length - 1]?.textContent || '');
            }
            return {
                loading: Boolean(loadingBySelector),
                hasRegional: body.includes('regional'),
                hasNasional: Boolean(nasionalRow),
                hasTotal: body.includes('total'),
                rowCount: rows.length,
                nasionalTotal,
                signature: `${rows.length}|${nasionalTotal}|${clean(nasionalRow?.textContent || '').slice(0, 250)}`
            };
        }"""
        try:
            state = await self.page.evaluate(script)
        except Exception:
            return {}
        return state if isinstance(state, dict) else {}

    async def _wait_for_kpro_idle(self, *, min_wait_ms: int = 900) -> None:
        await self._wait_soft(min_wait_ms)
        deadline = time.monotonic() + self.timeout_ms / 1000
        quiet_ticks = 0
        while time.monotonic() < deadline:
            state = await self._get_result_state()
            ready = (
                state.get("hasNasional")
                and state.get("hasRegional")
                and state.get("hasTotal")
                and bool(state.get("nasionalTotal"))
            )
            if state.get("loading"):
                quiet_ticks = 0
                await self._wait_soft(900)
                continue
            quiet_ticks += 1
            if quiet_ticks >= 2:
                return
            await self._wait_soft(700)

    async def _wait_for_result(self) -> None:
        deadline = time.monotonic() + self.timeout_ms / 1000
        last_state: dict[str, Any] = {}
        last_signature = ""
        stable_ticks = 0
        while time.monotonic() < deadline:
            state = await self._get_result_state()
            last_state = state
            ready = (
                state.get("hasNasional")
                and state.get("hasRegional")
                and state.get("hasTotal")
                and int(state.get("rowCount") or 0) >= 3
                and bool(state.get("nasionalTotal"))
            )
            signature = str(state.get("signature") or "")
            if ready and signature and signature == last_signature:
                stable_ticks += 1
            elif ready:
                stable_ticks = 1
                last_signature = signature
            else:
                stable_ticks = 0

            if stable_ticks >= 2:
                return
            await self._wait_soft(1200)
        raise RuntimeError(f"Hasil KPRO belum siap setelah Submit. Status terakhir: {last_state}")

    async def _find_bottom_right_total_target(self) -> dict[str, Any] | None:
        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const clean = (text) => String(text || '').replace(/\\s+/g, ' ').trim();
            const numeric = (text) => /^[-+]?\\d[\\d.,]*$/.test(clean(text));
            const targetInfo = (target) => {
                const clickable = target.querySelector('a, button, [onclick], [role="button"]') || target;
                clickable.scrollIntoView({ block: 'center', inline: 'center' });
                const rect = clickable.getBoundingClientRect();
                return {
                    x: rect.left + rect.width / 2,
                    y: rect.top + rect.height / 2,
                    text: clean(target.textContent),
                    rowLabel: 'NASIONAL',
                    columnLabel: 'Total',
                    tag: clickable.tagName,
                    clickableText: clean(clickable.textContent || clickable.value || ''),
                    href: clickable.getAttribute('href') || '',
                    onclick: clickable.getAttribute('onclick') || '',
                };
            };
            const tables = [...document.querySelectorAll('table')]
                .filter(visible)
                .map((table) => {
                    const rows = [...table.querySelectorAll('tr')].filter(visible);
                    const score = rows.reduce((total, row) => total + row.querySelectorAll('td, th').length, 0);
                    return { table, rows, score };
                })
                .sort((a, b) => b.score - a.score);
            for (const { table } of tables) {
                const rows = [...table.querySelectorAll('tr')].filter(visible);
                const cells = rows.flatMap((row) => [...row.querySelectorAll('td, th')].filter(visible));
                const totalHeaders = cells
                    .filter((cell) => /^total$/i.test(clean(cell.textContent)))
                    .map((cell) => ({ cell, rect: cell.getBoundingClientRect() }))
                    .sort((a, b) => b.rect.right - a.rect.right);
                const totalHeader = totalHeaders[0];

                const nasionalRows = rows.filter((row) => {
                    const rowCells = [...row.querySelectorAll('td, th')].filter(visible);
                    return rowCells.some((cell, idx) => idx <= 1 && /^nasional$/i.test(clean(cell.textContent)));
                });
                const nasionalRow = nasionalRows[nasionalRows.length - 1];
                if (!nasionalRow) continue;

                const numericCells = [...nasionalRow.querySelectorAll('td, th')]
                    .filter(visible)
                    .filter((cell) => numeric(cell.textContent))
                    .map((cell) => ({ cell, rect: cell.getBoundingClientRect() }));
                if (!numericCells.length) continue;

                // The KPRO table occasionally renders the Total header in a
                // different header row. The required export trigger is still
                // unambiguous: the rightmost numeric cell of NASIONAL.
                if (!totalHeader) {
                    numericCells.sort((a, b) => b.rect.right - a.rect.right);
                    return targetInfo(numericCells[0].cell);
                }

                const headerCenter = totalHeader.rect.left + totalHeader.rect.width / 2;
                const exact = numericCells.find((item) => headerCenter >= item.rect.left - 3 && headerCenter <= item.rect.right + 3);
                if (exact) return targetInfo(exact.cell);

                const rightAligned = numericCells
                    .filter((item) => Math.abs(item.rect.right - totalHeader.rect.right) <= Math.max(8, totalHeader.rect.width * 0.4))
                    .sort((a, b) => Math.abs(a.rect.right - totalHeader.rect.right) - Math.abs(b.rect.right - totalHeader.rect.right))[0];
                if (rightAligned) return targetInfo(rightAligned.cell);

                numericCells.sort((a, b) => b.rect.right - a.rect.right);
                return targetInfo(numericCells[0].cell);
            }
            return false;
        }"""
        try:
            target = await self.page.evaluate(script)
        except Exception:
            return None
        return target if isinstance(target, dict) else None

    async def _click_bottom_right_total(self) -> tuple[bool, Path | None]:
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        try:
            from playwright.async_api import TimeoutError as PlaywrightTimeoutError
        except Exception:
            PlaywrightTimeoutError = TimeoutError  # type: ignore

        async def save_download(download: Any) -> Path:
            suggested = re.sub(r"[^A-Za-z0-9._-]+", "_", download.suggested_filename or "kpro_download.xlsx")
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            download_path = self.screenshot_dir / f"{stamp}_{suggested}"
            await download.save_as(str(download_path))
            return download_path

        async def dom_click(x: float, y: float) -> bool:
            try:
                return bool(await self.page.evaluate(
                    """([x, y]) => {
                        const target = document.elementFromPoint(x, y);
                        if (!target) return false;
                        target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, clientX: x, clientY: y }));
                        target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, clientX: x, clientY: y }));
                        target.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: x, clientY: y }));
                        if (typeof target.click === 'function') target.click();
                        return true;
                    }""",
                    [x, y],
                ))
            except Exception:
                return False

        async def direct_anchor_click(target: dict[str, Any]) -> bool:
            href = str(target.get("href") or "").strip()
            onclick = str(target.get("onclick") or "").strip()
            text = str(target.get("clickableText") or target.get("text") or "").strip()
            try:
                return bool(
                    await self.page.evaluate(
                        """({href, onclick, text}) => {
                            const clean = (value) => String(value || '').replace(/\\s+/g, ' ').trim();
                            const links = [...document.querySelectorAll('a, button, [onclick], [role="button"]')];
                            const target = links.find((el) => {
                                if (href && el.getAttribute('href') === href) return true;
                                if (onclick && el.getAttribute('onclick') === onclick) return true;
                                return text && clean(el.textContent || el.value || '') === text;
                            });
                            if (!target) return false;
                            target.scrollIntoView({ block: 'center', inline: 'center' });
                            if (typeof target.click === 'function') {
                                target.click();
                                return true;
                            }
                            target.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                            return true;
                        }""",
                        {"href": href, "onclick": onclick, "text": text},
                    )
                )
            except Exception:
                return False

        try:
            timeout_seconds = int(os.getenv("KPRO_DOWNLOAD_TIMEOUT_SECONDS", "600"))
        except ValueError:
            timeout_seconds = 600
        timeout_ms = max(30_000, min(timeout_seconds, 900) * 1000)
        target = await self._find_bottom_right_total_target()
        if not target:
            return False, None

        x = float(target.get("x") or 0)
        y = float(target.get("y") or 0)
        if x <= 0 or y <= 0:
            return False, None

        # KPRO generates the XLS asynchronously after the exact NASIONAL x
        # Total click. Large result sets can take several minutes. Click once
        # only; repeated clicks create concurrent exports and make the result
        # slower or unreliable.
        try:
            async with self.page.expect_download(timeout=timeout_ms) as download_info:
                await self.page.mouse.click(x, y)
            return True, await save_download(await download_info.value)
        except PlaywrightTimeoutError:
            return True, None

    async def _extract_largest_table_values(self) -> list[list[str]]:
        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const clean = (text) => String(text || '').replace(/\\s+/g, ' ').trim();
            const tables = [...document.querySelectorAll('table')].filter(visible);
            const parsed = tables.map((table) => {
                const rows = [...table.querySelectorAll('tr')]
                    .filter(visible)
                    .map((tr) => [...tr.querySelectorAll('th, td')].filter(visible).map((cell) => clean(cell.textContent)))
                    .filter((row) => row.some(Boolean));
                const score = rows.reduce((total, row) => total + row.length, 0);
                return { rows, score };
            }).filter((item) => item.rows.length);
            parsed.sort((a, b) => b.score - a.score);
            return parsed.length ? parsed[0].rows : [];
        }"""
        try:
            values = await self.page.evaluate(script)
        except Exception:
            return []
        if not isinstance(values, list):
            return []
        normalized: list[list[str]] = []
        for row in values:
            if not isinstance(row, list):
                continue
            normalized.append([str(cell or "").strip() for cell in row])
        return normalized

    async def _wait_after_field_change(self) -> None:
        await self._wait_soft(500)
        try:
            await self.page.wait_for_load_state("networkidle", timeout=3500)
        except Exception:
            pass
        await self._wait_soft(500)

    async def _wait_after_navigation(self) -> None:
        await self._wait_soft(2200)
        try:
            await self.page.wait_for_load_state("networkidle", timeout=9000)
        except Exception:
            pass
        await self._wait_soft(1000)

    async def _wait_soft(self, ms: int = 1000) -> None:
        if self.page is not None:
            await self.page.wait_for_timeout(ms)

    async def _body_text(self) -> str:
        try:
            text = await self.page.locator("body").inner_text(timeout=3000)
            return (text or "").lower()
        except Exception:
            return ""
