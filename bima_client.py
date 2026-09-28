from __future__ import annotations

import base64
import hashlib
import hmac
import time
from urllib.parse import parse_qs, urlparse
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree


def generate_totp_code(secret_or_uri: str, *, timestamp: int | None = None) -> str:
    """Generate the current RFC 6238 six-digit code without logging the secret."""
    raw_value = (secret_or_uri or "").strip()
    if raw_value.lower().startswith("otpauth://"):
        raw_value = parse_qs(urlparse(raw_value).query).get("secret", [""])[0]
    normalized = "".join(raw_value.upper().split()).replace("-", "")
    if not normalized:
        raise ValueError("BIMA_TOTP_SECRET belum diisi.")
    try:
        key = base64.b32decode(normalized, casefold=True)
    except Exception as exc:
        raise ValueError("BIMA_TOTP_SECRET bukan secret Base32 atau URI otpauth yang valid.") from exc
    counter = int(timestamp if timestamp is not None else time.time()) // 30
    digest = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


@dataclass
class BimaAuthResult:
    status: str
    message: str = ""
    screenshot_path: Path | None = None
    current_url: str = ""


class BimaLoginSession:
    """Telegram-friendly B.I.M.A/WFM login flow.

    This uses a persistent browser profile so the normal WFM downloader can reuse
    the authenticated session from the same WFM_USER_DATA_DIR.
    """

    def __init__(
        self,
        *,
        login_url: str,
        workorder_url: str,
        oss_welcome_url: str,
        wfm_welcome_url: str,
        username: str,
        password: str,
        user_data_dir: Path,
        screenshot_dir: Path,
        storage_state_path: Path | None = None,
        browser_name: str = "edge",
        headless: bool = True,
        timeout_ms: int = 120_000,
    ) -> None:
        self.login_url = login_url
        self.workorder_url = workorder_url
        self.oss_welcome_url = oss_welcome_url
        self.wfm_welcome_url = wfm_welcome_url
        self.username = username
        self.password = password
        self.user_data_dir = Path(user_data_dir)
        self.storage_state_path = Path(storage_state_path) if storage_state_path else self.user_data_dir / "storage_state.json"
        self.screenshot_dir = Path(screenshot_dir)
        self.browser_name = (browser_name or "edge").strip().lower()
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.playwright: Any = None
        self.context: Any = None
        self.page: Any = None

    async def start(self) -> BimaAuthResult:
        open_error = await self._open_context()
        if open_error is not None:
            return open_error

        await self.page.goto(self.login_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        await self._wait_after_navigation()

        if await self._is_session_ready():
            return BimaAuthResult("success", "Session B.I.M.A/WFM masih aktif.", current_url=self.page.url)

        if not self.username or not self.password:
            screenshot_path = await self.capture_page("bima_login_missing_credentials")
            return BimaAuthResult(
                "error",
                "WFM_USERNAME atau WFM_PASSWORD belum diisi di .env.",
                screenshot_path=screenshot_path,
                current_url=self.page.url,
            )

        await self._fill_login_form()
        await self._accept_terms_if_present()
        try:
            await self._click_text(["Login", "Masuk", "Submit"])
            await self._wait_after_navigation()
        except Exception as exc:
            if not self._is_navigation_race(exc):
                raise
            await self._wait_after_navigation()

        if await self.is_otp_page():
            return BimaAuthResult("otp_required", "OTP B.I.M.A diperlukan.", current_url=self.page.url)

        if await self._is_session_ready():
            return BimaAuthResult("success", "Login B.I.M.A/WFM berhasil.", current_url=self.page.url)

        screenshot_path = await self.capture_page("bima_login_failed")
        return BimaAuthResult(
            "error",
            "Login B.I.M.A belum berhasil. Cek username/password, OTP, atau akses SSO.",
            screenshot_path=screenshot_path,
            current_url=self.page.url,
        )

    async def check_session_ready(self) -> BimaAuthResult:
        open_error = await self._open_context()
        if open_error is not None:
            return open_error

        try:
            await self.page.goto(self.workorder_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            await self._wait_after_navigation()
            if await self._is_session_ready():
                return BimaAuthResult("success", "Session B.I.M.A/WFM aktif.", current_url=self.page.url)
            if await self.is_otp_page():
                return BimaAuthResult(
                    "needs_login",
                    "Session B.I.M.A/WFM berada di halaman OTP. Jalankan /bimalogin ulang.",
                    current_url=self.page.url,
                )
            if await self.is_login_page():
                return BimaAuthResult(
                    "needs_login",
                    "Session B.I.M.A/WFM expired atau belum aktif. Jalankan /bimalogin ulang.",
                    current_url=self.page.url,
                )
            return BimaAuthResult(
                "error",
                "Status session B.I.M.A/WFM belum bisa dipastikan.",
                current_url=self.page.url,
            )
        finally:
            # A watchdog check is read-only.  The short-lived checker context
            # may only contain the SSO/login cookies after navigation.  Saving
            # that partial state here overwrites the reusable WFM cookies from
            # the real login/download context and makes the next download look
            # logged out.
            await self.close(save_storage_state=False)

    async def submit_otp(self, otp_text: str) -> BimaAuthResult:
        if self.page is None:
            return BimaAuthResult("error", "Session B.I.M.A belum dimulai.")

        otp_text = "".join(ch for ch in (otp_text or "") if ch.isdigit())
        if len(otp_text) < 4:
            return BimaAuthResult("otp_required", "OTP terlalu pendek. Kirim OTP terbaru.")

        try:
            await self._fill_otp(otp_text)
        except RuntimeError as exc:
            try:
                screenshot_path = await self.capture_page("bima_otp_field_not_ready")
            except Exception:
                screenshot_path = None
            return BimaAuthResult(
                "otp_required",
                f"Kolom OTP B.I.M.A belum siap atau tampilan SSO berubah. {str(exc)[:350]}",
                screenshot_path=screenshot_path,
                current_url=self.page.url,
            )

        try:
            await self._submit_otp_form()
            await self._wait_after_navigation()
        except Exception as exc:
            if not self._is_navigation_race(exc):
                raise
            await self._wait_after_navigation()

        if await self.is_otp_page():
            screenshot_path = await self.capture_page("bima_otp_rejected")
            return BimaAuthResult(
                "otp_required",
                "OTP belum diterima B.I.M.A. Pastikan memakai OTP terbaru dari HCM BOT dan belum expired.",
                screenshot_path=screenshot_path,
                current_url=self.page.url,
            )

        if await self.is_login_page():
            screenshot_path = await self.capture_page("bima_back_to_login")
            return BimaAuthResult(
                "error",
                "B.I.M.A kembali ke halaman login. Jalankan /bimalogin ulang.",
                screenshot_path=screenshot_path,
                current_url=self.page.url,
            )

        if await self._navigate_to_workorder():
            return BimaAuthResult(
                "success",
                "Login B.I.M.A berhasil dan session WFM sudah siap dipakai /downloadwfm.",
                current_url=self.page.url,
            )

        screenshot_path = await self.capture_page("bima_after_otp_unknown")
        return BimaAuthResult(
            "error",
            "OTP berhasil dikirim, tapi halaman Workorder belum terbuka.",
            screenshot_path=screenshot_path,
            current_url=self.page.url,
        )

    async def close(self, *, save_storage_state: bool = True) -> None:
        if self.context is not None:
            if save_storage_state:
                try:
                    self.storage_state_path.parent.mkdir(parents=True, exist_ok=True)
                    await self.context.storage_state(path=str(self.storage_state_path))
                except Exception:
                    pass
            try:
                await self.context.close()
            except Exception:
                pass
        if self.playwright is not None:
            try:
                await self.playwright.stop()
            except Exception:
                pass
        self.context = None
        self.playwright = None
        self.page = None

    async def _open_context(self) -> BimaAuthResult | None:
        from playwright.async_api import async_playwright

        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

        self.playwright = await async_playwright().start()
        launch_kwargs: dict[str, Any] = {
            "headless": self.headless,
            "accept_downloads": True,
            "viewport": {"width": 1440, "height": 920},
            "args": ["--window-size=1440,920"],
        }
        if self.browser_name == "edge":
            launch_kwargs["channel"] = "msedge"
        elif self.browser_name == "chrome":
            launch_kwargs["channel"] = "chrome"

        try:
            self.context = await self.playwright.chromium.launch_persistent_context(
                str(self.user_data_dir),
                **launch_kwargs,
            )
        except Exception as exc:
            message = self._format_launch_error(exc)
            await self.close()
            return BimaAuthResult("error", message)

        self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
        self.page.set_default_timeout(self.timeout_ms)
        return None

    async def capture_page(self, label: str) -> Path:
        if self.page is None:
            raise RuntimeError("Page B.I.M.A belum tersedia.")
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshot_dir / f"{label}_{int(time.time())}.png"
        await self.page.screenshot(path=str(path), full_page=False)
        return path

    async def download_workorders(
        self,
        *,
        date_start: str = "",
        date_end: str = "",
        region_site: str = "",
        download_dir: Path,
        timeout_ms: int | None = None,
    ) -> Path:
        if self.page is None:
            raise RuntimeError("Session B.I.M.A belum tersedia.")
        timeout_ms = timeout_ms or self.timeout_ms
        download_dir.mkdir(parents=True, exist_ok=True)
        if not await self._navigate_to_workorder():
            raise RuntimeError("Session sudah login, tetapi halaman Workorder List belum terbuka.")

        await self._click_show_all_filter_if_present()
        if region_site and not await self._wait_show_all_expanded(8_000):
            raise RuntimeError("Show All Filter belum terbuka, field Workzone belum bisa diisi.")

        filter_state = await self._fill_wfm_filters(date_start, date_end, region_site)
        missing = []
        if date_start and not filter_state.get("dateStart"):
            missing.append("Date Created From")
        if date_end and not filter_state.get("dateEnd"):
            missing.append("Date Created To")
        if region_site and not filter_state.get("workzone"):
            missing.append("Workzone")
        if missing:
            raise RuntimeError("Filter WFM belum terisi: " + ", ".join(missing))

        last_show_error: Exception | None = None
        for attempt in range(3):
            await self._click_show_button()
            await self._wait_after_navigation()
            try:
                workorder_state = await self._wait_for_workorder_loaded(timeout_ms)
                break
            except Exception as exc:
                last_show_error = exc
                if attempt >= 2:
                    raise
                await self.page.wait_for_timeout(1500)
        else:
            raise last_show_error or RuntimeError("Tombol Show belum menghasilkan data WFM.")
        if int(workorder_state.get("totalEntries", 0) or 0) <= 0:
            raise RuntimeError("Hasil Show WFM masih kosong, download tidak dilanjutkan.")

        download = None
        rename_filename = ""
        try:
            async with self.page.expect_download(timeout=min(timeout_ms, 8_000)) as download_info:
                await self._click_download_button()
            download = await download_info.value
        except Exception:
            if not await self._wait_for_rename_modal(4_000):
                await self._click_download_button()
            if not await self._wait_for_rename_modal(timeout_ms):
                raise RuntimeError("Popup Rename File tidak muncul dan download tidak dimulai.")
            rename_filename = await self._get_rename_filename()
            async with self.page.expect_download(timeout=timeout_ms) as download_info:
                await self._click_rename_save_button()
            download = await download_info.value

        suggested = self._normalize_filename(rename_filename or download.suggested_filename or "wfm_workorder.xlsx")
        if not suggested.lower().endswith(".xlsx"):
            suggested = f"{suggested}.xlsx"
        target_path = download_dir / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{suggested}"
        await download.save_as(str(target_path))
        if not self._xlsx_has_data_rows(target_path):
            raise RuntimeError(
                "File WFM berhasil dibuat, tetapi isinya masih kosong atau baru header. "
                "Kemungkinan hasil Show belum benar-benar selesai."
            )
        return target_path

    async def is_login_page(self) -> bool:
        if self.page is None:
            return False
        if await self.is_otp_page():
            return False
        url = (self.page.url or "").lower()
        if "/jw/web/login" in url or "j_spring_security_check" in url:
            return True
        text = await self._body_text()
        return "username" in text and "password" in text and ("bima" in text or "login" in text)

    async def is_otp_page(self) -> bool:
        if self.page is None:
            return False
        text = await self._body_text()
        if any(marker in text for marker in ("enter otp", "one time password", "ketik 6 kode", "masukan otp", "masukkan otp")):
            return True
        if await self._has_visible_locator(
            [
                "input[placeholder*='OTP' i]",
                "input[name*='otp' i]",
                "input[id*='otp' i]",
                "input[type='tel']",
            ]
        ):
            return True
        url = (self.page.url or "").lower()
        if "login_error=1" in url or "login_error" in url:
            if await self._has_visible_password_input():
                return False
            if await self._has_visible_otp_or_single_text_input():
                return True
            if "submit" in text and ("insera" in text or "default" in text or "bima" in text):
                return True
        try:
            count = await self.page.locator("input[placeholder*='OTP' i], input[name*='otp' i], input[id*='otp' i]").count()
            return count > 0
        except Exception:
            return False

    async def _is_session_ready(self) -> bool:
        if self.page is None:
            return False
        if await self.is_login_page() or await self.is_otp_page():
            return False
        return await self._navigate_to_workorder()

    async def _navigate_to_workorder(self) -> bool:
        if self.page is None:
            return False
        if await self._is_workorder_page():
            return True
        if await self.is_otp_page():
            return False

        # B.I.M.A SSO harus lewat portal OSS lebih dulu. Kalau langsung lompat
        # ke WFM, sebagian akun akan dianggap belum punya session dan balik login.
        if not await self._is_oss_welcome_page() and not await self._is_wfm_welcome_page():
            try:
                await self.page.goto(self.oss_welcome_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
                await self._wait_after_navigation()
            except Exception:
                pass

        if await self.is_otp_page() or await self.is_login_page():
            return False

        if await self._is_oss_welcome_page():
            await self._click_text(["B.I.M.A", "BIMA"])
            await self._wait_after_navigation()

        if await self.is_otp_page() or await self.is_login_page():
            return False

        if not await self._is_wfm_welcome_page() and not await self._is_workorder_page():
            try:
                await self.page.goto(self.wfm_welcome_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
                await self._wait_after_navigation()
            except Exception:
                pass

        if await self._is_wfm_welcome_page():
            await self._click_text(["WORKORDER", "WORK ORDER"])
            await self._wait_after_navigation()

        if not await self._is_workorder_page():
            try:
                await self.page.goto(self.workorder_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
                await self._wait_after_navigation()
            except Exception:
                pass

        return await self._is_workorder_page()

    async def _is_oss_welcome_page(self) -> bool:
        url = (self.page.url or "").lower()
        text = await self._body_text()
        return "oss-incident.telkom.co.id" in url or ("ticket incident" in text and "b.i.m.a" in text)

    async def _is_wfm_welcome_page(self) -> bool:
        if await self._is_page_not_found():
            return False
        url = (self.page.url or "").lower()
        text = await self._body_text()
        return "new_wfm" in url and ("welcome to new wfm" in text or "workorder" in text)

    async def _is_workorder_page(self) -> bool:
        if await self._is_page_not_found():
            return False
        url = (self.page.url or "").lower()
        if "workorderlist" in url:
            return True
        text = await self._body_text()
        return "workorder" in text and ("download file" in text or "date created" in text)

    async def _is_page_not_found(self) -> bool:
        text = await self._body_text()
        return "page not found" in text or "code 404" in text

    async def _fill_login_form(self) -> None:
        await self._fill_first(
            [
                "#j_username",
                "input[name='j_username']",
                "input[name='username']",
                "input[name='user']",
                "input[name='userid']",
                "input[placeholder*='username' i]",
                "input[type='text']",
            ],
            self.username,
        )
        await self._fill_first(
            [
                "#j_password",
                "input[name='j_password']",
                "input[name='password']",
                "input[placeholder*='password' i]",
                "input[type='password']",
            ],
            self.password,
        )

    async def _click_show_all_filter_if_present(self) -> bool:
        try:
            await self._click_text(["Show All Filter"])
            await self.page.wait_for_timeout(900)
            return True
        except Exception:
            return False

    async def _wait_show_all_expanded(self, timeout_ms: int) -> bool:
        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            state = await self._read_wfm_filter_state()
            if state.get("workzoneVisible"):
                return True
            await self.page.wait_for_timeout(500)
        return False

    async def _fill_wfm_filters(self, date_start: str, date_end: str, region_site: str) -> dict[str, Any]:
        script = """([dateStart, dateEnd, workzone]) => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const setValue = (el, value) => {
                if (!el || value === undefined || value === null || value === '') return false;
                el.focus();
                el.value = String(value);
                el.setAttribute('value', String(value));
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
                el.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }));
                el.dispatchEvent(new Event('blur', { bubbles: true }));
                return true;
            };
            const inputs = [...document.querySelectorAll('input')]
                .filter(visible)
                .filter((el) => !['hidden', 'checkbox', 'radio', 'submit', 'button', 'reset', 'file'].includes(String(el.type || 'text').toLowerCase()));
            const attrText = (el) => [
                el.name,
                el.id,
                el.placeholder,
                el.getAttribute('aria-label'),
                el.getAttribute('title'),
                el.className,
                el.parentElement ? el.parentElement.textContent : '',
                el.previousElementSibling ? el.previousElementSibling.textContent : '',
                el.nextElementSibling ? el.nextElementSibling.textContent : '',
            ].map((item) => String(item || '').toLowerCase()).join(' ');
            let dateTargets = [];
            const placeholderFrom = inputs.find((el) => String(el.placeholder || '').trim().toLowerCase() === 'from');
            const placeholderTo = inputs.find((el) => String(el.placeholder || '').trim().toLowerCase() === 'to');
            if (placeholderFrom && placeholderTo) {
                dateTargets = [placeholderFrom, placeholderTo];
            }
            if (dateTargets.length < 2) {
                dateTargets = inputs.filter((el) => {
                    const value = String(el.value || '').trim();
                    const text = attrText(el);
                    return /date created|date|created|\\bfrom\\b|\\bto\\b/.test(text) || /^\\d{4}-\\d{2}-\\d{2}$/.test(value);
                });
            }
            if (dateTargets.length < 2) {
                dateTargets = inputs
                    .map((input) => ({ input, rect: input.getBoundingClientRect() }))
                    .filter(({ rect }) => rect.left < 620 && rect.top < 280)
                    .sort((a, b) => a.rect.top - b.rect.top || a.rect.left - b.rect.left)
                    .map(({ input }) => input)
                    .slice(0, 2);
            }
            setValue(dateTargets[0], dateStart);
            setValue(dateTargets[1], dateEnd);

            let workzoneInput = inputs.find((el) => /work\\s*zone|workzone|workzon/.test(attrText(el)));
            const schedstartInput = inputs.find((input) => /schedstart|schedule start/.test(attrText(input)));
            const descriptionInput = inputs.find((input) => /description/.test(attrText(input)));
            if (!workzoneInput && schedstartInput && descriptionInput) {
                const schedRect = schedstartInput.getBoundingClientRect();
                const descRect = descriptionInput.getBoundingClientRect();
                const between = inputs
                    .map((input) => ({ input, rect: input.getBoundingClientRect() }))
                    .filter(({ rect }) =>
                        rect.left >= schedRect.right - 8
                        && rect.right <= descRect.left + 8
                        && Math.abs((rect.top + rect.bottom) / 2 - (descRect.top + descRect.bottom) / 2) <= 35
                    )
                    .sort((a, b) => a.rect.left - b.rect.left);
                if (between.length) workzoneInput = between[0].input;
            }
            setValue(workzoneInput, workzone);
            return {
                dateStart: dateTargets[0]?.value || '',
                dateEnd: dateTargets[1]?.value || '',
                workzone: workzoneInput?.value || '',
                workzoneVisible: Boolean(workzoneInput && visible(workzoneInput)),
            };
        }"""
        for frame in self._frames():
            try:
                state = await frame.evaluate(script, [date_start, date_end, region_site])
                if state and (state.get("dateStart") or state.get("dateEnd") or state.get("workzone")):
                    return state
            except Exception:
                continue
        return await self._read_wfm_filter_state()

    async def _read_wfm_filter_state(self) -> dict[str, Any]:
        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const inputs = [...document.querySelectorAll('input')].filter(visible);
            const dates = inputs.filter((el) => /^\\d{4}-\\d{2}-\\d{2}$/.test(String(el.value || '').trim()));
            const attrText = (el) => [
                el.name,
                el.id,
                el.placeholder,
                el.getAttribute('aria-label'),
                el.getAttribute('title'),
                el.className,
                el.parentElement ? el.parentElement.textContent : '',
                el.previousElementSibling ? el.previousElementSibling.textContent : '',
                el.nextElementSibling ? el.nextElementSibling.textContent : '',
            ].map((item) => String(item || '').toLowerCase()).join(' ');
            let workzoneInput = inputs.find((el) => /work\\s*zone|workzone|workzon/.test(attrText(el)));
            const schedstartInput = inputs.find((input) => /schedstart|schedule start/.test(attrText(input)));
            const descriptionInput = inputs.find((input) => /description/.test(attrText(input)));
            if (!workzoneInput && schedstartInput && descriptionInput) {
                const schedRect = schedstartInput.getBoundingClientRect();
                const descRect = descriptionInput.getBoundingClientRect();
                const between = inputs
                    .map((input) => ({ input, rect: input.getBoundingClientRect() }))
                    .filter(({ rect }) =>
                        rect.left >= schedRect.right - 8
                        && rect.right <= descRect.left + 8
                        && Math.abs((rect.top + rect.bottom) / 2 - (descRect.top + descRect.bottom) / 2) <= 35
                    )
                    .sort((a, b) => a.rect.left - b.rect.left);
                const candidate = between.find(({ input }) => String(input.value || '').trim()) || between[0];
                if (candidate) workzoneInput = candidate.input;
            }
            return {
                dateStart: dates[0]?.value || '',
                dateEnd: dates[1]?.value || '',
                workzone: workzoneInput?.value || '',
                workzoneVisible: Boolean(workzoneInput && visible(workzoneInput)),
            };
        }"""
        for frame in self._frames():
            try:
                state = await frame.evaluate(script)
                if state and (state.get("dateStart") or state.get("dateEnd") or state.get("workzoneVisible")):
                    return state
            except Exception:
                continue
        return {}

    async def _click_show_button(self) -> None:
        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none'
                    && style.visibility !== 'hidden'
                    && rect.width > 0
                    && rect.height > 0;
            };
            const fireClick = (el) => {
                const target = el.closest('button, a, input[type="button"], input[type="submit"]') || el;
                target.scrollIntoView({ block: 'center', inline: 'center' });
                const rect = target.getBoundingClientRect();
                const centerX = Math.max(1, Math.min(window.innerWidth - 1, rect.left + rect.width / 2));
                const centerY = Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height / 2));
                const pointTarget = document.elementFromPoint(centerX, centerY) || target;
                for (const eventName of ['mouseover', 'mousemove', 'mousedown', 'mouseup', 'click']) {
                    const event = new MouseEvent(eventName, {
                        bubbles: true,
                        cancelable: true,
                        view: window,
                        clientX: centerX,
                        clientY: centerY,
                    });
                    pointTarget.dispatchEvent(event);
                    if (pointTarget !== target) target.dispatchEvent(event);
                }
                if (typeof target.click === 'function') target.click();
            };
            const candidates = [...document.querySelectorAll('button, input[type="button"], input[type="submit"], a, span')]
                .filter((el) => visible(el))
                .map((el) => ({ el, rect: el.getBoundingClientRect(), text: (el.value || el.textContent || '').trim().toLowerCase() }))
                .filter(({ text }) => text === 'show')
                .sort((a, b) => b.rect.left - a.rect.left || b.rect.top - a.rect.top);
            if (!candidates.length) return false;
            fireClick(candidates[0].el);
            return true;
        }"""
        for frame in self._frames():
            try:
                if await frame.evaluate(script):
                    await self.page.wait_for_timeout(1800)
                    return
            except Exception:
                continue
        for frame in self._frames():
            for selector in ["input[value='Show']", "button:has-text('Show')", "text=Show"]:
                try:
                    locator = frame.locator(selector).first
                    if await locator.count() and await locator.is_visible(timeout=700):
                        await locator.click(timeout=5000, force=True)
                        await self.page.wait_for_timeout(1800)
                        return
                except Exception:
                    continue
        if await self._js_click_exact(["Show"], "button,input,a,span"):
            return
        await self._click_text(["Show"])

    async def _click_download_button(self) -> None:
        if await self._js_click_exact(["Download File"], "button,input,a"):
            return
        await self._click_text(["Download File"])

    async def _click_rename_save_button(self) -> None:
        if await self._js_click_exact(["Save"], ".modal button, [role='dialog'] button, button, input"):
            return
        await self._click_text(["Save"])

    async def _js_click_exact(self, labels: list[str], selector: str) -> bool:
        script = """([labels, selector]) => {
            const wanted = labels.map((label) => String(label || '').trim().toLowerCase()).filter(Boolean);
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const fireClick = (el) => {
                const target = el.closest('button, a, input[type="button"], input[type="submit"]') || el;
                target.scrollIntoView({ block: 'center', inline: 'center' });
                const rect = target.getBoundingClientRect();
                const centerX = Math.max(1, Math.min(window.innerWidth - 1, rect.left + rect.width / 2));
                const centerY = Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height / 2));
                const pointTarget = document.elementFromPoint(centerX, centerY) || target;
                for (const eventName of ['mouseover', 'mousemove', 'mousedown', 'mouseup', 'click']) {
                    const event = new MouseEvent(eventName, {
                        bubbles: true,
                        cancelable: true,
                        view: window,
                        clientX: centerX,
                        clientY: centerY,
                    });
                    pointTarget.dispatchEvent(event);
                    if (pointTarget !== target) target.dispatchEvent(event);
                }
                if (typeof target.click === 'function') target.click();
            };
            const candidates = [...document.querySelectorAll(selector)]
                .filter(visible)
                .map((el) => ({ el, rect: el.getBoundingClientRect(), text: String(el.value || el.textContent || '').trim().toLowerCase() }))
                .sort((a, b) => b.rect.left - a.rect.left || b.rect.top - a.rect.top);
            for (const { el, text } of candidates) {
                if (!wanted.includes(text)) continue;
                fireClick(el);
                return true;
            }
            return false;
        }"""
        for frame in self._frames():
            try:
                if await frame.evaluate(script, [labels, selector]):
                    return True
            except Exception:
                continue
        return False

    async def _get_workorder_state(self) -> dict[str, Any]:
        script = """() => {
            const bodyText = document.body?.innerText || '';
            const lowered = bodyText.toLowerCase();
            const match = bodyText.match(/Showing\\s+(\\d+)\\s+to\\s+(\\d+)\\s+of\\s+([\\d,]+)\\s+entries/i);
            const totalEntries = match ? parseInt((match[3] || '0').replace(/,/g, ''), 10) || 0 : 0;
            let rowCount = 0;
            for (const row of document.querySelectorAll('table tbody tr')) {
                const text = (row.textContent || '').trim().toLowerCase();
                const cells = row.querySelectorAll('td').length;
                if (!text) continue;
                if (text.includes('masukan filter terlebih dahulu')) continue;
                if (cells <= 1 && !/\\d/.test(text)) continue;
                rowCount += 1;
            }
            const overlay = document.querySelector('#modalOverlay');
            let overlayVisible = false;
            if (overlay) {
                const style = window.getComputedStyle(overlay);
                overlayVisible = style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0';
            }
            return {
                showingText: match ? match[0] : '',
                totalEntries,
                rowCount,
                overlayVisible,
                hasPlaceholder: lowered.includes('masukan filter terlebih dahulu'),
            };
        }"""
        for frame in self._frames():
            try:
                state = await frame.evaluate(script)
                if state and ("workorderlist" in (frame.url or "").lower() or state.get("showingText") or state.get("rowCount")):
                    return state
            except Exception:
                continue
        return {}

    async def _wait_for_workorder_loaded(self, timeout_ms: int) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_ms / 1000
        last_state: dict[str, Any] = {}
        stable_hits = 0
        while time.monotonic() < deadline:
            state = await self._get_workorder_state()
            data_ready = (
                not bool(state.get("hasPlaceholder"))
                and int(state.get("totalEntries", 0) or 0) > 0
                and int(state.get("rowCount", 0) or 0) > 0
            )
            same = (
                state.get("totalEntries") == last_state.get("totalEntries")
                and state.get("rowCount") == last_state.get("rowCount")
                and state.get("showingText") == last_state.get("showingText")
            )
            if data_ready:
                stable_hits = stable_hits + 1 if same else 1
                # Some WFM deployments leave #modalOverlay visible in CSS even
                # after DataTables has finished rendering. Stable counts are a
                # stronger completion signal than that stale overlay element.
                required_hits = 3 if bool(state.get("overlayVisible")) else 2
                if stable_hits >= required_hits:
                    return state
            else:
                stable_hits = 0
            last_state = state
            await self.page.wait_for_timeout(1200)
        raise RuntimeError(f"Hasil tombol Show belum selesai dimuat. Status terakhir: {last_state}")

    async def _wait_for_rename_modal(self, timeout_ms: int) -> bool:
        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            text = await self._body_text()
            if "rename file" in text:
                return True
            await self.page.wait_for_timeout(400)
        return False

    async def _get_rename_filename(self) -> str:
        selectors = [
            "div.modal input[type='text']",
            "div[role='dialog'] input[type='text']",
            ".modal-body input[type='text']",
        ]
        for frame in self._frames():
            for selector in selectors:
                try:
                    locator = frame.locator(selector).first
                    if await locator.count() and await locator.is_visible(timeout=700):
                        return str(await locator.input_value() or "").strip()
                except Exception:
                    continue
        return ""

    def _normalize_filename(self, name: str) -> str:
        return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(name or "export.xlsx"))

    def _xlsx_has_data_rows(self, path: Path) -> bool:
        namespace = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        with zipfile.ZipFile(path, "r") as archive:
            try:
                worksheet_xml = archive.read("xl/worksheets/sheet1.xml")
            except KeyError:
                return path.stat().st_size > 0
        root = ElementTree.fromstring(worksheet_xml)
        rows = root.findall(".//a:sheetData/a:row", namespace)
        return len(rows) > 1

    async def _fill_otp(self, value: str) -> None:
        selectors = [
            "input[name*='otp' i]",
            "input[id*='otp' i]",
            "input[placeholder*='OTP' i]",
            "input[autocomplete='one-time-code']",
            "input[inputmode='numeric']",
            "input[maxlength='1']",
            "input[type='tel']",
            "input[type='text']",
            "[contenteditable='true'][inputmode='numeric']",
        ]
        deadline = time.monotonic() + min(30, max(10, self.timeout_ms // 4000))
        while time.monotonic() < deadline:
            for frame in self._frames():
                for selector in selectors:
                    try:
                        locator = frame.locator(selector)
                        count = await locator.count()
                        visible_inputs = []
                        for index in range(count):
                            item = locator.nth(index)
                            if await item.is_visible(timeout=500):
                                visible_inputs.append(item)
                        if len(visible_inputs) >= len(value) and len(value) <= 8:
                            for digit, item in zip(value, visible_inputs):
                                await self._type_into_locator(item, digit)
                            return
                        if visible_inputs:
                            await self._type_into_locator(visible_inputs[0], value)
                            return
                    except Exception:
                        continue
            if await self._js_fill_otp(value):
                return
            if self.page is not None:
                await self.page.wait_for_timeout(750)
        current_url = self.page.url if self.page is not None else "-"
        raise RuntimeError(f"Field OTP tidak ditemukan setelah menunggu 30 detik. URL: {current_url}")

    async def _type_into_locator(self, locator: Any, value: str) -> None:
        await locator.click(timeout=5000)
        try:
            await locator.fill("")
        except Exception:
            pass
        try:
            await locator.press_sequentially(value, delay=70)
            return
        except Exception:
            pass
        try:
            await locator.type(value, delay=70)
            return
        except Exception:
            pass
        await locator.fill(value)
        await locator.dispatch_event("input")
        await locator.dispatch_event("change")

    async def _submit_otp_form(self) -> None:
        if self.page is None:
            return
        try:
            await self.page.keyboard.press("Enter")
            await self.page.wait_for_timeout(1800)
        except Exception:
            pass
        if not await self.is_otp_page():
            return
        await self._click_text(["Submit", "Kirim", "Masuk", "Login"])

    async def _js_fill_otp(self, value: str) -> bool:
        script = """(value) => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const deepElements = (root) => {
                const output = [...root.querySelectorAll('input, [contenteditable="true"]')];
                for (const element of root.querySelectorAll('*')) {
                    if (element.shadowRoot) output.push(...deepElements(element.shadowRoot));
                }
                return output;
            };
            const candidates = deepElements(document)
                .filter(visible)
                .filter((el) => !['hidden', 'checkbox', 'radio', 'submit', 'button'].includes(String(el.type || '').toLowerCase()));
            const lower = (el) => [
                el.name,
                el.id,
                el.placeholder,
                el.getAttribute('aria-label'),
                el.autocomplete,
                el.getAttribute('inputmode'),
                el.getAttribute('maxlength'),
            ].map((item) => String(item || '').toLowerCase()).join(' ');
            const otpCandidates = candidates.filter((el) => {
                const meta = lower(el);
                return meta.includes('otp') || meta.includes('one-time-code') || meta.includes('numeric') || meta.endsWith(' 1');
            });
            const targets = otpCandidates.length ? otpCandidates : candidates;
            if (!targets.length) return false;
            if (targets.length >= String(value).length && String(value).length <= 8) {
                [...String(value)].forEach((digit, index) => {
                    const input = targets[index];
                    if (!input) return;
                    input.focus();
                    if (input.isContentEditable) input.textContent = digit;
                    else input.value = digit;
                    input.dispatchEvent(new Event('input', { bubbles: true }));
                    input.dispatchEvent(new Event('change', { bubbles: true }));
                    input.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true, key: digit }));
                });
                return true;
            }
            const input = targets[0];
            input.focus();
            if (input.isContentEditable) input.textContent = String(value);
            else input.value = String(value);
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
            input.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true, key: String(value).slice(-1) || '0' }));
            input.blur();
            return true;
        }"""
        for frame in self._frames():
            try:
                if await frame.evaluate(script, value):
                    return True
            except Exception:
                continue
        return False

    async def _fill_first(self, selectors: list[str], value: str) -> bool:
        for frame in self._frames():
            for selector in selectors:
                try:
                    locator = frame.locator(selector).first
                    if await locator.count() and await locator.is_visible(timeout=1200):
                        await locator.fill(value)
                        await locator.dispatch_event("input")
                        await locator.dispatch_event("change")
                        return True
                except Exception:
                    continue
        return False

    async def _accept_terms_if_present(self) -> bool:
        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            for (const checkbox of [...document.querySelectorAll('input[type="checkbox"]')].filter(visible)) {
                if (!checkbox.checked) checkbox.click();
                checkbox.checked = true;
                checkbox.dispatchEvent(new Event('input', { bubbles: true }));
                checkbox.dispatchEvent(new Event('change', { bubbles: true }));
                return true;
            }
            return false;
        }"""
        for frame in self._frames():
            try:
                if await frame.evaluate(script):
                    return True
            except Exception:
                continue
        return False

    async def _click_text(self, labels: list[str]) -> bool:
        for frame in self._frames():
            for label in labels:
                locators = [
                    frame.get_by_role("button", name=label, exact=False),
                    frame.get_by_text(label, exact=True),
                    frame.locator(f"input[value*='{label}']").first,
                    frame.locator(f"button:has-text('{label}')").first,
                    frame.locator(f"a:has-text('{label}')").first,
                ]
                for locator in locators:
                    try:
                        if await locator.count() and await locator.first.is_visible(timeout=900):
                            await locator.first.click(timeout=5000)
                            return True
                    except Exception:
                        continue
        if await self._js_click_by_text(labels):
            return True
        raise RuntimeError(f"Tombol tidak ditemukan: {', '.join(labels)}")

    async def _js_click_by_text(self, labels: list[str]) -> bool:
        script = """(labels) => {
            const lowered = labels.map((label) => String(label || '').trim().toLowerCase()).filter(Boolean);
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const candidates = [...document.querySelectorAll('button, a, input, div, span')]
                .filter(visible);
            for (const el of candidates) {
                const text = String(el.value || el.textContent || '').trim().toLowerCase();
                if (!text) continue;
                if (lowered.some((label) => text === label || text.includes(label))) {
                    const target = el.closest('button, a, input') || el;
                    target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
                    target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
                    target.click();
                    return true;
                }
            }
            return false;
        }"""
        for frame in self._frames():
            try:
                if await frame.evaluate(script, labels):
                    return True
            except Exception:
                continue
        return False

    async def _body_text(self) -> str:
        if self.page is None:
            return ""
        chunks: list[str] = []
        for frame in self._frames():
            try:
                text = await frame.locator("body").inner_text(timeout=1500)
                if text:
                    chunks.append(text)
            except Exception:
                continue
        if chunks:
            return "\n".join(chunks).lower()
        try:
            return (await self.page.locator("body").inner_text(timeout=2500) or "").lower()
        except Exception:
            return ""

    def _frames(self) -> list[Any]:
        if self.page is None:
            return []
        try:
            return list(self.page.frames)
        except Exception:
            return []

    async def _has_visible_locator(self, selectors: list[str]) -> bool:
        for frame in self._frames():
            for selector in selectors:
                try:
                    locator = frame.locator(selector)
                    count = await locator.count()
                    for index in range(count):
                        if await locator.nth(index).is_visible(timeout=700):
                            return True
                except Exception:
                    continue
        return False

    async def _has_visible_password_input(self) -> bool:
        return await self._has_visible_locator(
            [
                "input[type='password']",
                "input[name*='password' i]",
                "input[id*='password' i]",
                "input[placeholder*='password' i]",
            ]
        )

    async def _has_visible_otp_or_single_text_input(self) -> bool:
        script = """() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            const bodyText = String(document.body?.innerText || '').toLowerCase();
            const inputs = [...document.querySelectorAll('input')]
                .filter(visible)
                .filter((el) => !['hidden', 'checkbox', 'radio', 'submit', 'button'].includes(String(el.type || '').toLowerCase()));
            if (!inputs.length) return false;
            const haystack = (el) => [
                el.name,
                el.id,
                el.placeholder,
                el.getAttribute('aria-label'),
                el.autocomplete,
            ].map((item) => String(item || '').toLowerCase()).join(' ');
            if (inputs.some((el) => haystack(el).includes('otp'))) return true;
            const hasPasswordWord = bodyText.includes('password') || bodyText.includes('username');
            const hasSubmitWord = bodyText.includes('submit') || bodyText.includes('kirim') || bodyText.includes('masuk');
            return inputs.length === 1 && hasSubmitWord && !hasPasswordWord;
        }"""
        for frame in self._frames():
            try:
                if await frame.evaluate(script):
                    return True
            except Exception:
                continue
        return False

    async def _wait_after_navigation(self) -> None:
        if self.page is None:
            return
        try:
            await self.page.wait_for_load_state("networkidle", timeout=min(self.timeout_ms, 20_000))
        except Exception:
            pass
        await self.page.wait_for_timeout(1200)

    def _is_navigation_race(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return (
            "execution context was destroyed" in text
            or "most likely because of a navigation" in text
            or ("navigation" in text and "context" in text)
        )

    def _format_launch_error(self, exc: Exception) -> str:
        text = str(exc)
        lowered = text.lower()
        profile_locked_markers = (
            "target page, context or browser has been closed",
            "processsingleton",
            "singletonlock",
            "user data directory is already in use",
            "profile appears to be in use",
        )
        if any(marker in lowered for marker in profile_locked_markers):
            return (
                "Profil browser WFM sedang dipakai atau terkunci.\n\n"
                "Biasanya karena Edge dari `wfm_downloader.py --keep-open` masih terbuka, "
                "atau ada proses Edge automation yang belum tertutup.\n\n"
                "Langkah cepat:\n"
                "1. Tekan Enter di terminal downloader yang masih menunggu.\n"
                "2. Tutup jendela Microsoft Edge automation kalau masih ada.\n"
                "3. Jalankan /bimalogin ulang.\n\n"
                f"Folder profil: {self.user_data_dir}"
            )
        return f"Gagal membuka browser B.I.M.A/WFM.\n{text[:600]}"
