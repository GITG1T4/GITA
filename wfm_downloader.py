import argparse
import json
import os
import re
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

from dotenv import load_dotenv
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SSO_LOGIN_URL = "https://insera-sso.telkom.co.id/jw/web/login"
DEFAULT_OSS_WELCOME_URL = (
    "https://oss-incident.telkom.co.id/jw/web/userview/"
    "ticketIncidentService/ticketIncidentService/_/welcome"
)
DEFAULT_WFM_WELCOME_URL = "https://wfm.telkom.co.id/jw/web/userview/new_wfm/v/_/welcome"
DEFAULT_WFM_WORKORDER_URL = "https://wfm.telkom.co.id/jw/web/userview/new_wfm/v/_/workorderlist"


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Unduh otomatis data workorder dari WFM dengan browser session tersimpan."
    )
    parser.add_argument(
        "--url",
        default=os.getenv("WFM_WORKORDER_URL", DEFAULT_WFM_WORKORDER_URL).strip() or DEFAULT_WFM_WORKORDER_URL,
    )
    parser.add_argument(
        "--login-url",
        default=os.getenv("WFM_LOGIN_URL", DEFAULT_SSO_LOGIN_URL).strip() or DEFAULT_SSO_LOGIN_URL,
    )
    parser.add_argument(
        "--oss-welcome-url",
        default=os.getenv("WFM_OSS_WELCOME_URL", DEFAULT_OSS_WELCOME_URL).strip() or DEFAULT_OSS_WELCOME_URL,
    )
    parser.add_argument(
        "--wfm-welcome-url",
        default=os.getenv("WFM_WELCOME_URL", DEFAULT_WFM_WELCOME_URL).strip() or DEFAULT_WFM_WELCOME_URL,
    )
    parser.add_argument("--username", default=os.getenv("WFM_USERNAME", "").strip())
    parser.add_argument("--password", default=os.getenv("WFM_PASSWORD", "").strip())
    parser.add_argument("--date-start", default=os.getenv("WFM_DATE_START", "").strip())
    parser.add_argument("--date-end", default=os.getenv("WFM_DATE_END", "").strip())
    parser.add_argument("--region-site", default=os.getenv("WFM_REGION_SITE", "").strip())
    parser.add_argument(
        "--download-dir",
        default=os.getenv("WFM_DOWNLOAD_DIR", "downloads/wfm").strip() or "downloads/wfm",
    )
    parser.add_argument(
        "--user-data-dir",
        default=os.getenv("WFM_USER_DATA_DIR", ".wfm-browser").strip() or ".wfm-browser",
    )
    parser.add_argument(
        "--storage-state",
        default=os.getenv("WFM_STORAGE_STATE", ".wfm-browser/storage_state.json").strip()
        or ".wfm-browser/storage_state.json",
    )
    parser.add_argument(
        "--session-only",
        action="store_true",
        help="Validasi/perbarui session WFM tanpa menjalankan Show dan download file.",
    )
    parser.add_argument(
        "--browser",
        default=os.getenv("WFM_BROWSER", "edge").strip().lower() or "edge",
        choices=["edge", "chrome", "chromium"],
        help="Browser untuk otomasi WFM. Gunakan edge agar memakai Microsoft Edge terpasang.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=env_bool("WFM_HEADLESS", False),
        help="Jalankan browser tanpa tampilan. Untuk login pertama biasanya biarkan non-headless.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=env_int("WFM_PAGE_TIMEOUT_SECONDS", 120),
        help="Timeout dalam detik untuk load halaman dan download.",
    )
    parser.add_argument(
        "--show-selector",
        default=os.getenv("WFM_SELECTOR_SHOW_BUTTON", "").strip(),
    )
    parser.add_argument(
        "--download-selector",
        default=os.getenv("WFM_SELECTOR_DOWNLOAD_BUTTON", "").strip(),
    )
    parser.add_argument(
        "--date-start-selector",
        default=os.getenv("WFM_SELECTOR_DATE_START", "").strip(),
    )
    parser.add_argument(
        "--date-end-selector",
        default=os.getenv("WFM_SELECTOR_DATE_END", "").strip(),
    )
    parser.add_argument(
        "--region-site-selector",
        default=os.getenv("WFM_SELECTOR_REGION_SITE", "").strip(),
    )
    parser.add_argument(
        "--keep-open",
        action="store_true",
        help="Biarkan browser tetap terbuka setelah download untuk inspeksi manual.",
    )
    parser.add_argument(
        "--fail-if-login-required",
        action="store_true",
        help="Gagal langsung jika halaman login muncul, tanpa menunggu input manual.",
    )
    return parser.parse_args()


def resolve_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path.resolve()


def click_first(page, selectors: list[str], label: str, *, use_dom_click: bool = False, force: bool = False) -> None:
    errors = []
    checked_frames: list[str] = []
    for frame in page.frames:
        checked_frames.append(frame.url or "(frame tanpa url)")
        for selector in selectors:
            if not selector:
                continue
            try:
                locator = frame.locator(selector).first
                if locator.count():
                    try:
                        locator.scroll_into_view_if_needed(timeout=2000)
                    except Exception:
                        pass
                    if use_dom_click:
                        locator.evaluate("(el) => el.click()")
                    else:
                        locator.click(force=force)
                    return
            except Exception as exc:  # pragma: no cover - best effort diagnostics
                errors.append(f"{frame.url} | {selector}: {exc}")
    joined = "\n".join(errors[-3:])
    frame_list = "\n".join(f"- {url}" for url in checked_frames[:10])
    raise RuntimeError(
        f"Tidak menemukan elemen {label}.\n"
        f"Frame yang dicek:\n{frame_list}\n"
        f"Detail terakhir:\n{joined}"
    )


def js_click_by_text(page, texts: list[str], label: str) -> None:
    script = """(texts) => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const wanted = texts.map((text) => String(text || '').trim().toLowerCase()).filter(Boolean);
        const candidates = [...document.querySelectorAll('button, input[type="button"], input[type="submit"], a, span')]
            .filter((el) => visible(el));
        for (const el of candidates) {
            const value = (el.value || el.textContent || '').trim().toLowerCase();
            if (wanted.some((text) => value === text || value.includes(text))) {
                el.click();
                return true;
            }
        }
        return false;
    }"""
    for frame in page.frames:
        try:
            if frame.evaluate(script, texts):
                return
        except Exception:
            continue
    raise RuntimeError(f"Tidak menemukan elemen {label} lewat pencarian teks.")


def js_click_exact_by_text(page, texts: list[str], label: str) -> None:
    script = """(texts) => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const wanted = texts.map((text) => String(text || '').trim().toLowerCase()).filter(Boolean);
        const candidates = [...document.querySelectorAll('button, input[type="button"], input[type="submit"], a, span')]
            .filter((el) => visible(el));
        for (const el of candidates) {
            const value = (el.value || el.textContent || '').trim().toLowerCase();
            if (wanted.includes(value)) {
                el.click();
                return true;
            }
        }
        return false;
    }"""
    for frame in page.frames:
        try:
            if frame.evaluate(script, texts):
                return
        except Exception:
            continue
    raise RuntimeError(f"Tidak menemukan elemen {label} lewat pencarian teks exact.")


def click_show_all_filter_if_present(page) -> bool:
    selectors = [
        "button:has-text('Show All Filter')",
        "input[value='Show All Filter']",
        "text=Show All Filter",
    ]
    for frame in page.frames:
        for selector in selectors:
            try:
                locator = frame.locator(selector).first
                if locator.count():
                    locator.scroll_into_view_if_needed(timeout=2000)
                    try:
                        locator.click(force=True, timeout=3000)
                    except Exception:
                        locator.evaluate("(el) => el.click()")
                    page.wait_for_timeout(900)
                    print("Show All Filter diklik untuk membuka field Workzone.")
                    return True
            except Exception:
                continue

    script = """() => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const candidates = [...document.querySelectorAll('button, input[type="button"], input[type="submit"], a, span, div')]
            .filter((el) => visible(el));
        const alreadyExpanded = candidates.some((el) => {
            const value = (el.value || el.textContent || '').trim().toLowerCase();
            return value === 'minimize';
        });
        if (alreadyExpanded) return false;
        for (const el of candidates) {
            const value = (el.value || el.textContent || '').trim().toLowerCase();
            if (value === 'show all filter') {
                const target = el.closest('button, a, input') || el;
                target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
                target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
                target.click();
                return true;
            }
        }
        return false;
    }"""
    for frame in page.frames:
        try:
            if frame.evaluate(script):
                page.wait_for_timeout(700)
                print("Show All Filter diklik untuk membuka field Workzone.")
                return True
        except Exception:
            continue
    return False


def wait_for_show_all_expanded(page, timeout_ms: int) -> bool:
    deadline = time.monotonic() + max(timeout_ms, 1000) / 1000
    script = """() => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const text = (document.body?.innerText || '').toLowerCase();
        if (text.includes('minimize')) return true;
        const inputs = [...document.querySelectorAll('input[type="text"], input:not([type])')]
            .filter((el) => visible(el));
        return inputs.some((input) => {
            const sample = [
                input.value || '',
                input.placeholder || '',
                input.name || '',
                input.id || '',
                input.className || '',
                input.parentElement ? input.parentElement.textContent || '' : '',
            ].join(' ').toLowerCase();
            return sample.includes('schedstart') || sample.includes('schedule start');
        });
    }"""
    while time.monotonic() < deadline:
        for frame in page.frames:
            try:
                if frame.evaluate(script):
                    return True
            except Exception:
                continue
        page.wait_for_timeout(350)
    return False


def click_show_button(page) -> None:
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
            for (const eventName of ['mouseover', 'mousedown', 'mouseup', 'click']) {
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
    for frame in page.frames:
        try:
            if frame.evaluate(script):
                print("Tombol Show diklik.")
                page.wait_for_timeout(1200)
                return
        except Exception:
            continue
    click_first(
        page,
        ["input[value='Show']", "button:text-is('Show')"],
        "tombol Show",
        use_dom_click=False,
        force=True,
    )
    print("Tombol Show diklik.")


def try_fill_selector(page, selector: str, value: str) -> bool:
    if not selector or not value:
        return False
    for frame in page.frames:
        locator = frame.locator(selector).first
        if not locator.count():
            continue
        locator.fill(value)
        locator.dispatch_event("change")
        locator.dispatch_event("input")
        return True
    return False


def fill_date_inputs_by_pattern(page, start_value: str, end_value: str) -> bool:
    if not start_value and not end_value:
        return False
    script = """([startValue, endValue]) => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const setValue = (input, value) => {
            input.focus();
            input.value = value;
            input.setAttribute('value', value);
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
            input.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }));
            input.dispatchEvent(new Event('blur', { bubbles: true }));
        };
        const allInputs = [...document.querySelectorAll('input')]
            .filter((el) => {
                const type = (el.getAttribute('type') || 'text').toLowerCase();
                return visible(el)
                    && !['hidden', 'checkbox', 'radio', 'button', 'submit', 'reset', 'file'].includes(type);
            });
        let inputs = [];
        const placeholderFrom = allInputs.find((el) => (el.placeholder || '').trim().toLowerCase() === 'from');
        const placeholderTo = allInputs.find((el) => (el.placeholder || '').trim().toLowerCase() === 'to');
        if (placeholderFrom && placeholderTo) {
            inputs = [placeholderFrom, placeholderTo];
        }
        const labelNodes = [...document.querySelectorAll('label, span, div, td, th, p')]
            .filter((el) => visible(el) && (el.textContent || '').trim().toLowerCase().includes('date created'));
        for (const labelNode of inputs.length >= 2 ? [] : labelNodes) {
            const labelRect = labelNode.getBoundingClientRect();
            const sameLine = allInputs
                .map((input) => ({ input, rect: input.getBoundingClientRect() }))
                .filter(({ rect }) =>
                    rect.left >= labelRect.left - 20
                    && rect.left <= labelRect.left + 520
                    && Math.abs((rect.top + rect.bottom) / 2 - (labelRect.top + labelRect.bottom) / 2) <= 35
                )
                .sort((a, b) => a.rect.left - b.rect.left)
                .map(({ input }) => input);
            if (sameLine.length >= 2) {
                inputs = sameLine.slice(0, 2);
                break;
            }
        }
        if (inputs.length < 2) {
            inputs = allInputs.filter((el) => {
                const sample = [
                    el.value || '',
                    el.placeholder || '',
                    el.name || '',
                    el.id || '',
                    el.className || '',
                ].join(' ').toLowerCase();
                return /\\bfrom\\b/.test(sample) || /\\bto\\b/.test(sample) || /date/.test(sample);
            });
        }
        if (inputs.length < 2) {
            const datepickerInputs = allInputs.filter((el) => {
                const rect = el.getBoundingClientRect();
                return rect.left < 620
                    && rect.top < 260
                    && (el.parentElement && el.parentElement.querySelector('img, button, i'));
            });
            if (datepickerInputs.length >= 2) {
                inputs = datepickerInputs.slice(0, 2);
            }
        }
        if (inputs.length < 2) {
            const topRowInputs = allInputs
                .map((input) => ({ input, rect: input.getBoundingClientRect() }))
                .filter(({ rect }) => rect.left < 620 && rect.top < 260)
                .sort((a, b) => a.rect.top - b.rect.top || a.rect.left - b.rect.left)
                .map(({ input }) => input);
            if (topRowInputs.length >= 2) {
                inputs = topRowInputs.slice(0, 2);
            }
        }
        if (inputs.length < 2) return false;
        if (startValue) {
            setValue(inputs[0], startValue);
        }
        if (endValue) {
            setValue(inputs[1], endValue);
        }
        return true;
    }"""
    for frame in page.frames:
        try:
            if frame.evaluate(script, [start_value, end_value]):
                return True
        except Exception:
            continue
    return False


def fill_region_site_by_label(page, region_site: str) -> bool:
    if not region_site:
        return False
    script = """(value) => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const setValue = (input, nextValue) => {
            input.focus();
            input.value = nextValue;
            input.setAttribute('value', nextValue);
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
            input.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }));
            input.dispatchEvent(new Event('blur', { bubbles: true }));
        };
        const inputs = [...document.querySelectorAll('input[type="text"], input:not([type])')]
            .filter((el) => visible(el));
        const sampleOf = (input) => [
            input.value || '',
            input.placeholder || '',
            input.name || '',
            input.id || '',
            input.className || '',
            input.parentElement ? input.parentElement.textContent || '' : '',
            input.previousElementSibling ? input.previousElementSibling.textContent || '' : '',
            input.nextElementSibling ? input.nextElementSibling.textContent || '' : '',
        ].join(' ').toLowerCase();

        const normalizedNeedles = ['workzone', 'work zone', 'workzon'];
        for (const input of inputs) {
            const samples = sampleOf(input);
            if (normalizedNeedles.some((needle) => samples.includes(needle))) {
                setValue(input, value);
                return true;
            }
        }

        const schedstartInput = inputs.find((input) => {
            const sample = sampleOf(input);
            return sample.includes('schedstart') || sample.includes('schedule start');
        });
        const descriptionInput = inputs.find((input) => {
            return sampleOf(input).includes('description');
        });

        if (schedstartInput && descriptionInput) {
            const schedRect = schedstartInput.getBoundingClientRect();
            const descRect = descriptionInput.getBoundingClientRect();
            const betweenSchedstartAndDescription = inputs
                .map((input) => ({ input, rect: input.getBoundingClientRect() }))
                .filter(({ rect }) =>
                    rect.left >= schedRect.right - 8
                    && rect.right <= descRect.left + 8
                    && Math.abs((rect.top + rect.bottom) / 2 - (descRect.top + descRect.bottom) / 2) <= 35
                )
                .sort((a, b) => a.rect.left - b.rect.left);
            if (betweenSchedstartAndDescription.length) {
                setValue(betweenSchedstartAndDescription[0].input, value);
                return true;
            }
        }
        return false;
    }"""
    for frame in page.frames:
        try:
            if frame.evaluate(script, region_site):
                return True
        except Exception:
            continue
    return False


def read_wfm_filter_state(page) -> dict[str, str | bool]:
    script = """() => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const textInputs = [...document.querySelectorAll('input')]
            .filter((el) => {
                const type = (el.getAttribute('type') || 'text').toLowerCase();
                return visible(el)
                    && !['hidden', 'checkbox', 'radio', 'button', 'submit', 'reset', 'file'].includes(type);
            });
        const labels = [...document.querySelectorAll('label, span, div, td, th, p')]
            .filter((el) => visible(el));
        const findInputsNearLabel = (needle, maxRight = 560) => {
            const matches = labels.filter((el) => (el.textContent || '').trim().toLowerCase().includes(needle));
            for (const label of matches) {
                const labelRect = label.getBoundingClientRect();
                const found = textInputs
                    .map((input) => ({ input, rect: input.getBoundingClientRect() }))
                    .filter(({ rect }) =>
                        rect.left >= labelRect.left - 20
                        && rect.left <= labelRect.left + maxRight
                        && Math.abs((rect.top + rect.bottom) / 2 - (labelRect.top + labelRect.bottom) / 2) <= 35
                    )
                    .sort((a, b) => a.rect.left - b.rect.left)
                    .map(({ input }) => input);
                if (found.length) return found;
            }
            return [];
        };

        let dateInputs = findInputsNearLabel('date created');
        const placeholderFrom = textInputs.find((input) => (input.placeholder || '').trim().toLowerCase() === 'from');
        const placeholderTo = textInputs.find((input) => (input.placeholder || '').trim().toLowerCase() === 'to');
        if (placeholderFrom && placeholderTo) {
            dateInputs = [placeholderFrom, placeholderTo];
        }
        if (dateInputs.length < 2) {
            dateInputs = textInputs.filter((input) => {
                const sample = [
                    input.value || '',
                    input.placeholder || '',
                    input.name || '',
                    input.id || '',
                    input.className || '',
                ].join(' ').toLowerCase();
                return /\\bfrom\\b/.test(sample) || /\\bto\\b/.test(sample) || /date/.test(sample);
            });
        }
        if (dateInputs.length < 2) {
            dateInputs = textInputs.filter((input) => /^\\d{4}-\\d{2}-\\d{2}$/.test((input.value || '').trim()));
        }
        if (dateInputs.length < 2) {
            const likelyDateInputs = textInputs
                .map((input) => ({ input, rect: input.getBoundingClientRect() }))
                .filter(({ rect, input }) =>
                    rect.left < 620
                    && rect.top < 260
                    && (input.value || '').trim()
                )
                .sort((a, b) => a.rect.top - b.rect.top || a.rect.left - b.rect.left)
                .map(({ input }) => input);
            if (likelyDateInputs.length >= 2) {
                dateInputs = likelyDateInputs.slice(0, 2);
            }
        }

        let workzone = '';
        const sampleOf = (input) => [
            input.value || '',
            input.placeholder || '',
            input.name || '',
            input.id || '',
            input.className || '',
            input.parentElement ? input.parentElement.textContent || '' : '',
            input.previousElementSibling ? input.previousElementSibling.textContent || '' : '',
            input.nextElementSibling ? input.nextElementSibling.textContent || '' : '',
        ].join(' ').toLowerCase();
        const workzoneInputs = findInputsNearLabel('workzone', 420);
        const workzoneCandidate = workzoneInputs.find((input) => (input.value || '').trim());
        if (workzoneCandidate) workzone = workzoneCandidate.value.trim();

        const schedstartInput = textInputs.find((input) => {
            const sample = sampleOf(input);
            return sample.includes('schedstart') || sample.includes('schedule start');
        });
        const descriptionInput = textInputs.find((input) => sampleOf(input).includes('description'));
        if (!workzone && schedstartInput && descriptionInput) {
            const schedRect = schedstartInput.getBoundingClientRect();
            const descRect = descriptionInput.getBoundingClientRect();
            const betweenSchedstartAndDescription = textInputs
                .map((input) => ({ input, rect: input.getBoundingClientRect() }))
                .filter(({ rect }) =>
                    rect.left >= schedRect.right - 8
                    && rect.right <= descRect.left + 8
                    && Math.abs((rect.top + rect.bottom) / 2 - (descRect.top + descRect.bottom) / 2) <= 35
                )
                .sort((a, b) => a.rect.left - b.rect.left)
                .map(({ input }) => input);
            const candidate = betweenSchedstartAndDescription.find((input) => (input.value || '').trim());
            if (candidate) workzone = candidate.value.trim();
        }

        return {
            dateStart: dateInputs[0] ? (dateInputs[0].value || '').trim() : '',
            dateEnd: dateInputs[1] ? (dateInputs[1].value || '').trim() : '',
            workzone,
            hasPlaceholder: (document.body?.innerText || '').toLowerCase().includes('masukan filter terlebih dahulu'),
        };
    }"""
    for frame in page.frames:
        try:
            state = frame.evaluate(script)
            if state and (state.get("dateStart") or state.get("dateEnd") or state.get("workzone")):
                return state
        except Exception:
            continue
    return {"dateStart": "", "dateEnd": "", "workzone": "", "hasPlaceholder": False}


def is_wfm_login_page(page) -> bool:
    current_url = (page.url or "").lower()
    if "workorderlist" in current_url:
        return False
    if any(
        marker in current_url
        for marker in (
            "/login",
            "login_error",
            "j_spring_security_check",
            "/otp",
            "otp",
            "insera-sso.telkom.co.id",
        )
    ):
        return True
    try:
        body_text = (page.locator("body").inner_text(timeout=2000) or "").lower()
        auth_markers = (
            "one time password",
            "otp",
            "ketik 6 kode",
            "username",
            "password",
            "terms of use",
        )
        if any(marker in body_text for marker in auth_markers):
            return True
        password_inputs = page.locator("input[type='password']")
        if password_inputs.count() and password_inputs.first.is_visible():
            return any(marker in body_text for marker in ("login", "username", "password", "bimas", "sso"))
    except Exception:
        pass
    return False


def is_wfm_otp_page(page) -> bool:
    current_url = (page.url or "").lower()
    if "workorderlist" in current_url:
        return False
    if "/otp" in current_url or "otp" in current_url:
        return True
    try:
        body_text = (page.locator("body").inner_text(timeout=2000) or "").lower()
        otp_markers = (
            "enter otp",
            "one time password",
            "ketik 6 kode",
            "masukan otp",
            "masukkan otp",
        )
        return any(marker in body_text for marker in otp_markers)
    except Exception:
        return False


def is_wfm_app_login_page(page) -> bool:
    current_url = (page.url or "").lower()
    return "wfm.telkom.co.id" in current_url and "/login" in current_url


def is_page_not_found(page) -> bool:
    try:
        body_text = (page.locator("body").inner_text(timeout=2000) or "").lower()
        return "page not found" in body_text or "code 404" in body_text
    except Exception:
        return False


def is_oss_welcome_page(page) -> bool:
    current_url = (page.url or "").lower()
    if "oss-incident.telkom.co.id" in current_url and "/_/welcome" in current_url:
        return True
    try:
        body_text = (page.locator("body").inner_text(timeout=2000) or "").lower()
        return "ticket incident" in body_text and "b.i.m.a" in body_text
    except Exception:
        return False


def is_wfm_welcome_page(page) -> bool:
    if is_page_not_found(page):
        return False
    current_url = (page.url or "").lower()
    if "wfm.telkom.co.id" in current_url and "/_/welcome" in current_url and not is_page_not_found(page):
        return True
    try:
        body_text = (page.locator("body").inner_text(timeout=2000) or "").lower()
        return "welcome to new wfm" in body_text and "workorder" in body_text
    except Exception:
        return False


def click_portal_item(page, labels: list[str], label: str) -> bool:
    script = """(labels) => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const wanted = labels.map((item) => String(item || '').trim().toLowerCase()).filter(Boolean);
        const candidates = [...document.querySelectorAll('a, button, input[type="button"], input[type="submit"], div, span, p, li')]
            .filter((el) => visible(el));

        const normalize = (text) => String(text || '')
            .replace(/\\s+/g, ' ')
            .trim()
            .toLowerCase();

        for (const el of candidates) {
            const value = normalize(el.value || el.textContent || el.getAttribute('title') || el.getAttribute('alt') || '');
            if (!wanted.some((needle) => value === needle || value.includes(needle))) continue;

            const target =
                el.closest('a, button, [onclick], .menu, .card, .btn, li, td, div')
                || el;
            target.scrollIntoView({ block: 'center', inline: 'center' });
            target.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
            target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
            target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
            target.click();
            return true;
        }
        return false;
    }"""
    for frame in page.frames:
        try:
            if frame.evaluate(script, labels):
                print(f"{label} diklik.")
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                page.wait_for_timeout(1200)
                return True
        except Exception:
            continue
    return False


def click_wfm_bima_sso_if_present(page) -> bool:
    script = """() => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const candidates = [...document.querySelectorAll('button, input[type="button"], input[type="submit"], a, span, div')]
            .filter((el) => visible(el));
        for (const el of candidates) {
            const value = (el.value || el.textContent || '').trim().toLowerCase();
            if (value.includes('login bimas sso') || value.includes('bimas sso')) {
                const target = el.closest('button, a, input') || el;
                target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
                target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
                target.click();
                return true;
            }
        }
        return false;
    }"""
    for frame in page.frames:
        try:
            if frame.evaluate(script):
                print("Tombol Login BIMAS SSO diklik dari halaman WFM.")
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                page.wait_for_timeout(1000)
                return True
        except Exception:
            continue
    return False


def is_wfm_workorder_page(page) -> bool:
    if is_page_not_found(page):
        return False
    current_url = (page.url or "").lower()
    if "workorderlist" in current_url:
        return True
    try:
        body_text = (page.locator("body").inner_text(timeout=2000) or "").lower()
        return "workorder" in body_text and ("download file" in body_text or "date created" in body_text)
    except Exception:
        return False


def goto_best_effort(page, url: str, timeout_ms: int, label: str) -> None:
    if not url:
        return
    print(f"Membuka {label}: {url}")
    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
    try:
        page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 15_000))
    except Exception:
        # WFM keeps long-running requests open.  DOM ready is enough for the
        # subsequent login and Workorder checks; waiting the full timeout here
        # turns a healthy session into a false login failure.
        print(f"{label} masih memiliki koneksi aktif; lanjut setelah DOM siap.")
    page.wait_for_timeout(1500)


def navigate_to_workorder_via_portal(
    page,
    workorder_url: str,
    oss_welcome_url: str,
    wfm_welcome_url: str,
    timeout_ms: int,
) -> bool:
    if is_wfm_otp_page(page):
        print("Masih di halaman OTP. Selesaikan OTP dulu.")
        return False
    if is_wfm_workorder_page(page):
        return True

    if is_wfm_login_page(page) and not is_oss_welcome_page(page) and not is_wfm_welcome_page(page):
        print(f"Masih berada di halaman auth/login: {page.url}")
        return False

    # Kunci rute sesuai alur manual: OSS welcome -> klik B.I.M.A ->
    # WFM welcome -> klik WORKORDER -> Workorder List.
    if not is_oss_welcome_page(page) and not is_wfm_welcome_page(page):
        goto_best_effort(page, oss_welcome_url, timeout_ms, "halaman OSS Incident welcome")
        if is_wfm_otp_page(page):
            print("Masih di halaman OTP setelah membuka OSS welcome.")
            return False
        if is_wfm_login_page(page) and not is_oss_welcome_page(page) and not is_wfm_welcome_page(page):
            print(f"Sesi belum aktif saat membuka OSS welcome: {page.url}")
            return False

    if is_oss_welcome_page(page):
        print("Halaman OSS Incident welcome terdeteksi.")
        if not click_portal_item(page, ["b.i.m.a", "bima"], "Menu B.I.M.A"):
            raise RuntimeError("Menu B.I.M.A di halaman OSS Incident tidak ditemukan.")

    if not is_wfm_welcome_page(page) and not is_wfm_workorder_page(page):
        goto_best_effort(page, wfm_welcome_url, timeout_ms, "halaman welcome WFM")
        if is_wfm_otp_page(page) or is_wfm_login_page(page):
            print(f"Sesi WFM belum aktif setelah klik B.I.M.A: {page.url}")
            return False
        if is_page_not_found(page):
            print("Halaman welcome WFM 404, fallback langsung ke Workorder List.")
            goto_best_effort(page, workorder_url, timeout_ms, "halaman Workorder List")

    if is_wfm_welcome_page(page):
        print("Halaman welcome WFM terdeteksi.")
        if not click_portal_item(page, ["workorder", "work order"], "Menu WORKORDER"):
            print("Menu WORKORDER tidak ditemukan, fallback langsung ke Workorder List.")
            goto_best_effort(page, workorder_url, timeout_ms, "halaman Workorder List")

    if not is_wfm_workorder_page(page):
        goto_best_effort(page, workorder_url, timeout_ms, "halaman Workorder List")

    return is_wfm_workorder_page(page)


def fill_first_available(page, selectors: list[str], value: str, label: str) -> bool:
    if not value:
        return False
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() and locator.is_visible():
                locator.fill(value)
                locator.dispatch_event("input")
                locator.dispatch_event("change")
                return True
        except Exception:
            continue
    print(f"Field {label} login tidak ditemukan untuk auto-login.")
    return False


def accept_login_terms_if_present(page) -> bool:
    script = """() => {
        const visible = (el) => {
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none'
                && style.visibility !== 'hidden'
                && rect.width > 0
                && rect.height > 0;
        };
        const markChecked = (checkbox) => {
            if (!checkbox.checked) {
                checkbox.click();
            }
            checkbox.checked = true;
            checkbox.dispatchEvent(new Event('input', { bubbles: true }));
            checkbox.dispatchEvent(new Event('change', { bubbles: true }));
            return true;
        };

        const checkboxes = [...document.querySelectorAll('input[type="checkbox"]')]
            .filter((el) => visible(el));
        if (!checkboxes.length) return false;

        for (const checkbox of checkboxes) {
            const id = checkbox.getAttribute('id') || '';
            const name = checkbox.getAttribute('name') || '';
            const label = id ? document.querySelector(`label[for="${CSS.escape(id)}"]`) : null;
            const nearby = [
                id,
                name,
                checkbox.value || '',
                label ? label.textContent || '' : '',
                checkbox.parentElement ? checkbox.parentElement.textContent || '' : '',
                checkbox.closest('label, div, p, span') ? checkbox.closest('label, div, p, span').textContent || '' : '',
            ].join(' ').toLowerCase();
            if (nearby.includes('agree') || nearby.includes('term') || nearby.includes('setuju')) {
                return markChecked(checkbox);
            }
        }

        if (checkboxes.length === 1) {
            return markChecked(checkboxes[0]);
        }
        return false;
    }"""
    for frame in page.frames:
        try:
            if frame.evaluate(script):
                print("Checkbox Terms login sudah dicentang otomatis.")
                return True
        except Exception:
            continue
    return False


def login_has_cleared(page, target_url: str, timeout_ms: int) -> bool:
    page.wait_for_timeout(1500)
    if is_wfm_workorder_page(page):
        return True
    if is_wfm_otp_page(page):
        return False
    try:
        print("Mengecek sesi WFM dengan membuka halaman Workorder...")
        page.goto(target_url, wait_until="networkidle", timeout=timeout_ms)
    except Exception:
        pass
    page.wait_for_timeout(1000)
    return is_wfm_workorder_page(page)


def try_open_workorder_with_current_session(page, target_url: str, timeout_ms: int) -> bool:
    if is_wfm_otp_page(page):
        print("Halaman OTP masih aktif. Selesaikan OTP dulu, script tidak akan pindah halaman.")
        return False
    if is_wfm_workorder_page(page):
        return True

    print("Mengecek sesi WFM dengan membuka halaman Workorder...")
    try:
        page.goto(target_url, wait_until="networkidle", timeout=timeout_ms)
    except Exception:
        pass
    page.wait_for_timeout(1500)
    if is_wfm_otp_page(page):
        print("Halaman OTP muncul. Isi OTP dan submit dulu sebelum tekan Enter lagi.")
        return False
    if is_wfm_workorder_page(page):
        return True

    if is_wfm_app_login_page(page):
        print("Masih di login WFM. Mencoba sambungkan session lewat tombol Login BIMAS SSO...")
        if click_wfm_bima_sso_if_present(page):
            page.wait_for_timeout(2000)
            if is_wfm_otp_page(page):
                print("Halaman OTP muncul. Isi OTP dan submit dulu sebelum tekan Enter lagi.")
                return False
            if is_wfm_workorder_page(page):
                return True
            try:
                page.goto(target_url, wait_until="networkidle", timeout=timeout_ms)
            except Exception:
                pass
            page.wait_for_timeout(1500)
            return is_wfm_workorder_page(page)

    return False


def wait_for_otp_to_finish(
    page,
    target_url: str,
    timeout_ms: int,
    oss_welcome_url: str = DEFAULT_OSS_WELCOME_URL,
    wfm_welcome_url: str = DEFAULT_WFM_WELCOME_URL,
) -> bool:
    if not is_wfm_otp_page(page):
        return False

    wait_ms = max(timeout_ms, 180_000)
    deadline = time.monotonic() + wait_ms / 1000
    print("Halaman OTP terdeteksi. Silakan isi OTP dan klik Submit di browser.")
    print("Script menunggu OTP selesai; jangan tekan Enter dulu sampai halaman OTP hilang.")
    last_url = ""
    while time.monotonic() < deadline:
        current_url = page.url or ""
        if current_url != last_url:
            print(f"Status auth WFM: {current_url}")
            last_url = current_url
        if is_wfm_workorder_page(page):
            return True
        if is_wfm_otp_page(page):
            page.wait_for_timeout(1000)
            continue
        page.wait_for_timeout(1500)
        return navigate_to_workorder_via_portal(
            page,
            target_url,
            oss_welcome_url,
            wfm_welcome_url,
            timeout_ms,
        )

    print("Timeout menunggu OTP selesai.")
    return False


def ensure_logged_in(
    page,
    username: str,
    password: str,
    target_url: str,
    timeout_ms: int,
    login_url: str = "",
    oss_welcome_url: str = DEFAULT_OSS_WELCOME_URL,
    wfm_welcome_url: str = DEFAULT_WFM_WELCOME_URL,
    fail_if_login_required: bool = False,
) -> None:
    if not is_wfm_login_page(page):
        return

    print(f"Halaman login WFM/SSO terdeteksi: {page.url}")
    clicked_wfm_sso = False
    if not is_wfm_otp_page(page) and is_wfm_app_login_page(page):
        clicked_wfm_sso = click_wfm_bima_sso_if_present(page)

    if fail_if_login_required:
        if not is_wfm_login_page(page):
            return
        if navigate_to_workorder_via_portal(page, target_url, oss_welcome_url, wfm_welcome_url, timeout_ms):
            return
        raise RuntimeError(
            "Sesi login WFM belum aktif atau sudah kedaluwarsa. "
            "Jalankan /bimalogin lewat chat private owner, masukkan OTP, lalu coba /downloadwfm lagi."
        )

    if (
        login_url
        and not clicked_wfm_sso
        and "wfm.telkom.co.id" not in (target_url or "").lower()
        and not is_wfm_otp_page(page)
        and (page.url or "").strip().lower() != login_url.strip().lower()
    ):
        try:
            page.goto(login_url, wait_until="networkidle", timeout=timeout_ms)
        except Exception:
            pass

    if username and password:
        print("Mencoba login otomatis dengan kredensial dari environment...")
        username_filled = fill_first_available(
            page,
            [
                "#j_username",
                "input[name='j_username']",
                "input[name='username']",
                "input[name='user']",
                "input[name='userid']",
                "input[type='text']",
            ],
            username,
            "username",
        )
        password_filled = fill_first_available(
            page,
            [
                "#j_password",
                "input[name='j_password']",
                "input[name='password']",
                "input[type='password']",
            ],
            password,
            "password",
        )
        if username_filled and password_filled:
            try:
                accept_login_terms_if_present(page)
                click_first(
                    page,
                    [
                        "#loginForm input[name='submit']",
                        "#loginForm button[type='submit']",
                        "input[type='submit']",
                        "button[type='submit']",
                        "button:has-text('Login')",
                        "button:has-text('Masuk')",
                        "text=Login BIMAS SSO",
                    ],
                    "tombol login WFM/SSO",
                    use_dom_click=True,
                )
                page.wait_for_load_state("networkidle", timeout=timeout_ms)
            except Exception as exc:
                print(f"Auto-login belum bisa klik tombol login: {exc}")

        page.wait_for_timeout(2000)
        if is_wfm_workorder_page(page):
            print("Login otomatis berhasil.")
            return
        if is_wfm_otp_page(page):
            if wait_for_otp_to_finish(page, target_url, timeout_ms, oss_welcome_url, wfm_welcome_url):
                print("Login OTP terdeteksi berhasil.")
                return
        else:
            print("Login otomatis belum sampai halaman Workorder, kemungkinan masih butuh OTP/manual.")

    print(
        "Login manual diperlukan. Centang Terms jika muncul, login, isi OTP sampai halaman "
        "Workorder terbuka, lalu kembali ke terminal ini."
    )
    while True:
        if wait_for_otp_to_finish(page, target_url, timeout_ms, oss_welcome_url, wfm_welcome_url):
            print("Login OTP terdeteksi berhasil.")
            return
        answer = input("Tekan Enter setelah login sukses, atau ketik 'batal' untuk berhenti: ").strip().lower()
        if answer == "batal":
            raise RuntimeError("Proses dihentikan saat menunggu login manual.")
        if navigate_to_workorder_via_portal(page, target_url, oss_welcome_url, wfm_welcome_url, timeout_ms):
            print("Login manual terdeteksi berhasil.")
            return
        print(f"Login/OTP masih terlihat atau belum punya akses Workorder. URL sekarang: {page.url}")


def apply_filters(page, args: argparse.Namespace) -> None:
    print("Menerapkan filter WFM...")
    click_show_all_filter_if_present(page)
    if args.region_site and not wait_for_show_all_expanded(page, 6000):
        raise RuntimeError(
            "Show All Filter belum terbuka, jadi field Workzone belum bisa diisi. "
            "Coba jalankan dengan --keep-open dan klik Show All Filter manual untuk memastikan tombolnya responsif."
        )

    date_start_done = try_fill_selector(page, args.date_start_selector, args.date_start)
    date_end_done = try_fill_selector(page, args.date_end_selector, args.date_end)
    if not (date_start_done and date_end_done):
        date_done = fill_date_inputs_by_pattern(page, args.date_start, args.date_end)
    else:
        date_done = True

    if not try_fill_selector(page, args.region_site_selector, args.region_site):
        region_done = fill_region_site_by_label(page, args.region_site)
    else:
        region_done = True

    page.wait_for_timeout(700)
    state = read_wfm_filter_state(page)
    if date_done:
        if args.date_start and not state.get("dateStart"):
            state["dateStart"] = args.date_start
        if args.date_end and not state.get("dateEnd"):
            state["dateEnd"] = args.date_end
    if region_done and args.region_site and not state.get("workzone"):
        state["workzone"] = args.region_site
    print(
        "Filter terbaca: "
        f"Date Created {state.get('dateStart') or '-'} s/d {state.get('dateEnd') or '-'} | "
        f"Workzone {state.get('workzone') or '-'}"
    )
    missing = []
    if args.date_start and not state.get("dateStart"):
        missing.append("Date Created From")
    if args.date_end and not state.get("dateEnd"):
        missing.append("Date Created To")
    if args.region_site and not state.get("workzone"):
        missing.append("Workzone/Region Site")
    if missing:
        raise RuntimeError(
            "Filter WFM belum benar-benar terisi: "
            + ", ".join(missing)
            + ". Coba jalankan dengan --keep-open lalu lihat apakah field di halaman sudah terisi."
        )
    if not date_done or not region_done:
        print("Sebagian filter diisi dengan fallback pembacaan posisi layar.")


def wait_for_results(page, timeout_ms: int) -> None:
    candidate_selectors = [
        "text=Download File",
        "input[value='Download File']",
        "button:has-text('Download File')",
    ]
    for frame in page.frames:
        for selector in candidate_selectors:
            try:
                frame.locator(selector).first.wait_for(state="visible", timeout=timeout_ms)
                return
            except Exception:
                continue


def wait_for_overlay_hidden(page, timeout_ms: int) -> None:
    page.wait_for_function(
        """() => {
            const overlay = document.querySelector('#modalOverlay');
            if (!overlay) return true;
            const style = window.getComputedStyle(overlay);
            return style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0';
        }""",
        timeout=timeout_ms,
    )


def get_workorder_state(page) -> dict[str, int | str | bool]:
    script = """() => {
        const bodyText = document.body?.innerText || '';
        const lowered = bodyText.toLowerCase();
        const match = bodyText.match(/Showing\\s+(\\d+)\\s+to\\s+(\\d+)\\s+of\\s+([\\d,]+)\\s+entries/i);
        const totalEntries = match ? parseInt((match[3] || '0').replace(/,/g, ''), 10) || 0 : 0;
        const startEntry = match ? parseInt(match[1] || '0', 10) || 0 : 0;
        const endEntry = match ? parseInt(match[2] || '0', 10) || 0 : 0;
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
        const hasPlaceholder = lowered.includes('masukan filter terlebih dahulu');
        return {
            showingText: match ? match[0] : '',
            totalEntries,
            startEntry,
            endEntry,
            rowCount,
            hasPlaceholder,
            overlayVisible,
        };
    }"""
    frame_candidates = list(page.frames)
    for frame in frame_candidates:
        if "workorderlist" in (frame.url or "").lower():
            try:
                return frame.evaluate(script)
            except Exception:
                continue
    return page.main_frame.evaluate(script)


def format_workorder_state(state: dict[str, int | str | bool]) -> str:
    return (
        f"showing='{state.get('showingText', '') or '-'}', "
        f"rows={state.get('rowCount', 0)}, "
        f"total={state.get('totalEntries', 0)}, "
        f"overlayVisible={state.get('overlayVisible', False)}, "
        f"placeholder={state.get('hasPlaceholder', False)}"
    )


def wait_for_workorder_loaded(page, timeout_ms: int) -> dict[str, int | str | bool]:
    deadline = time.monotonic() + max(timeout_ms, 1000) / 1000
    last_state: dict[str, int | str | bool] = {}
    stable_hits = 0
    while time.monotonic() < deadline:
        try:
            wait_for_overlay_hidden(page, min(timeout_ms, 10_000))
        except Exception:
            last_state = get_workorder_state(page)
            page.wait_for_timeout(1200)
            continue
        state = get_workorder_state(page)
        is_ready = (
            not bool(state.get("overlayVisible"))
            and not bool(state.get("hasPlaceholder"))
            and int(state.get("totalEntries", 0) or 0) > 0
            and int(state.get("rowCount", 0) or 0) > 0
        )
        same_as_last = (
            state.get("totalEntries") == last_state.get("totalEntries")
            and state.get("rowCount") == last_state.get("rowCount")
            and state.get("showingText") == last_state.get("showingText")
        )
        if is_ready:
            stable_hits = stable_hits + 1 if same_as_last else 1
            if stable_hits >= 2:
                return state
        else:
            stable_hits = 0
        last_state = state
        page.wait_for_timeout(1200)
    raise RuntimeError(
        "Hasil tombol Show belum selesai dimuat atau masih kosong. "
        f"Status terakhir: {format_workorder_state(last_state)}"
    )


def wait_for_any_selector(page, selectors: list[str], timeout_ms: int) -> bool:
    for frame in page.frames:
        for selector in selectors:
            try:
                frame.locator(selector).first.wait_for(state="visible", timeout=timeout_ms)
                return True
            except Exception:
                continue
    return False


def wait_for_rename_modal(page, timeout_ms: int) -> bool:
    title_selectors = [
        "text=Rename File",
        "text=Rename file",
    ]
    return wait_for_any_selector(page, title_selectors, min(timeout_ms, 8000))


def get_rename_filename(page) -> str:
    selectors = [
        "div.modal input[type='text']",
        "div[role='dialog'] input[type='text']",
        ".modal-body input[type='text']",
    ]
    for frame in page.frames:
        for selector in selectors:
            try:
                locator = frame.locator(selector).first
                if locator.count():
                    value = (locator.input_value() or "").strip()
                    if value:
                        return value
            except Exception:
                continue
    return ""


def click_rename_save_button(page) -> None:
    save_selectors = [
        ".modal button:has-text('Save')",
        "div[role='dialog'] button:has-text('Save')",
        "button:has-text('Save')",
        "input[value='Save']",
        "text=Save",
    ]
    try:
        click_first(page, save_selectors, "tombol Save pada popup Rename File", use_dom_click=True)
    except Exception:
        js_click_by_text(page, ["Save"], "tombol Save pada popup Rename File")


def normalize_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)


def xlsx_has_data_rows(path: Path) -> bool:
    namespace = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path, "r") as archive:
        try:
            worksheet_xml = archive.read("xl/worksheets/sheet1.xml")
        except KeyError:
            return False
    root = ElementTree.fromstring(worksheet_xml)
    rows = root.findall(".//a:sheetData/a:row", namespace)
    return len(rows) > 1


def save_debug_artifacts(page, download_dir: Path, label: str) -> None:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_label = normalize_filename(label or "debug")
    screenshot_path = download_dir / f"{timestamp}_{safe_label}.png"
    try:
        page.screenshot(path=str(screenshot_path), full_page=True)
        print(f"Screenshot debug tersimpan: {screenshot_path}")
    except Exception as exc:
        print(f"Gagal menyimpan screenshot debug: {exc}")


def save_storage_state(context, storage_state_path: Path) -> None:
    try:
        storage_state_path.parent.mkdir(parents=True, exist_ok=True)
        context.storage_state(path=str(storage_state_path))
        print(f"Storage state WFM diperbarui: {storage_state_path}")
    except Exception as exc:
        print(f"Gagal memperbarui storage state WFM: {exc}")


def safe_context_close(context, storage_state_path: Path | None = None) -> None:
    if storage_state_path is not None:
        save_storage_state(context, storage_state_path)
    try:
        context.close()
    except Exception as exc:
        print(f"Browser context sudah tertutup atau gagal ditutup aman: {exc}")


def download_workorders(args: argparse.Namespace) -> Path:
    if not args.url:
        raise RuntimeError("WFM_WORKORDER_URL belum diisi.")

    user_data_dir = resolve_path(args.user_data_dir)
    storage_state_path = resolve_path(args.storage_state)
    download_dir = resolve_path(args.download_dir)
    download_dir.mkdir(parents=True, exist_ok=True)
    timeout_ms = max(args.timeout, 10) * 1000

    show_selectors = [
        args.show_selector,
        "input[value='Show']",
        "button:has-text('Show')",
        "text=Show",
    ]
    download_selectors = [
        args.download_selector,
        "input[value='Download File']",
        "button:has-text('Download File')",
        "text=Download File",
    ]

    launch_options: dict[str, object] = {
        "user_data_dir": str(user_data_dir),
        "headless": args.headless,
        "accept_downloads": True,
        "viewport": {"width": 1440, "height": 900},
        "args": [
            "--window-size=1440,900",
            "--disable-extensions",
            "--disable-background-networking",
            "--renderer-process-limit=2",
        ],
    }
    if args.browser == "edge":
        launch_options["channel"] = "msedge"
    elif args.browser == "chrome":
        launch_options["channel"] = "chrome"

    with sync_playwright() as playwright:
        try:
            context = playwright.chromium.launch_persistent_context(**launch_options)
        except Exception as exc:
            if args.browser == "chromium":
                raise
            print(
                f"Browser {args.browser} belum bisa dibuka oleh Playwright ({exc}). "
                "Fallback ke chromium bawaan Playwright."
            )
            launch_options.pop("channel", None)
            context = playwright.chromium.launch_persistent_context(**launch_options)
        page = context.pages[0] if context.pages else context.new_page()
        if storage_state_path.exists():
            try:
                saved_state = json.loads(storage_state_path.read_text(encoding="utf-8"))
                cookies = saved_state.get("cookies") if isinstance(saved_state, dict) else None
                if isinstance(cookies, list) and cookies:
                    context.add_cookies(cookies)
                    print(f"Memuat {len(cookies)} cookie session WFM tersimpan.")
                origins = saved_state.get("origins") if isinstance(saved_state, dict) else None
                if isinstance(origins, list) and origins:
                    local_storage_by_origin = {
                        str(item.get("origin") or ""): item.get("localStorage") or []
                        for item in origins
                        if isinstance(item, dict) and item.get("origin")
                    }
                    encoded_state = json.dumps(local_storage_by_origin, ensure_ascii=False)
                    context.add_init_script(
                        "const state = " + encoded_state + ";"
                        "const entries = state[location.origin] || [];"
                        "for (const item of entries) localStorage.setItem(item.name, item.value);"
                    )
            except Exception as exc:
                print(f"Storage state WFM tidak dapat dimuat: {exc}")
        def dismiss_dialog(dialog) -> None:
            try:
                dialog.dismiss()
            except Exception:
                pass

        page.on("dialog", dismiss_dialog)
        try:
            page.set_default_timeout(timeout_ms)
            start_url = args.url if args.fail_if_login_required else (args.login_url or args.url)
            goto_best_effort(page, start_url, timeout_ms, "halaman awal WFM/SSO")
            ensure_logged_in(
                page,
                args.username,
                args.password,
                args.url,
                timeout_ms,
                login_url=args.login_url,
                oss_welcome_url=args.oss_welcome_url,
                wfm_welcome_url=args.wfm_welcome_url,
                fail_if_login_required=args.fail_if_login_required,
            )
            if not navigate_to_workorder_via_portal(
                page,
                args.url,
                args.oss_welcome_url,
                args.wfm_welcome_url,
                timeout_ms,
            ):
                raise RuntimeError(
                    "Login sudah dicoba, tetapi belum berhasil masuk ke halaman Workorder List."
                )
            final_url = page.url.lower()
            if is_wfm_login_page(page) or "j_spring_security_check" in final_url or not is_wfm_workorder_page(page):
                raise RuntimeError(
                    "Setelah login, WFM belum sampai ke halaman Workorder. "
                    "Sesi belum aktif, OTP belum selesai, atau akun belum punya akses Workorder."
                )

            if args.session_only:
                save_storage_state(context, storage_state_path)
                print("Session WFM masih aktif; keepalive selesai tanpa download.")
                safe_context_close(context)
                return storage_state_path

            apply_filters(page, args)
            click_show_button(page)
            try:
                page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 30_000))
            except Exception:
                pass
            workorder_state = wait_for_workorder_loaded(page, timeout_ms)
            print(f"Hasil Show siap: {format_workorder_state(workorder_state)}")
            wait_for_results(page, timeout_ms)
            wait_for_overlay_hidden(page, timeout_ms)
            page.wait_for_timeout(1500)

            print("Memulai proses download file WFM...")
            download = None
            rename_filename = ""
            try:
                with page.expect_download(timeout=min(timeout_ms, 6000)) as download_info:
                    click_first(page, download_selectors, "tombol Download File", use_dom_click=True)
                download = download_info.value
            except Exception:
                if not wait_for_rename_modal(page, 2500):
                    try:
                        click_first(page, download_selectors, "tombol Download File", use_dom_click=True)
                    except Exception:
                        js_click_by_text(page, ["Download File"], "tombol Download File")
                if not wait_for_rename_modal(page, timeout_ms):
                    raise RuntimeError(
                        "Popup Rename File tidak muncul dan browser juga tidak memulai download otomatis."
                    )
                rename_filename = get_rename_filename(page)
                with page.expect_download(timeout=timeout_ms) as download_info:
                    click_rename_save_button(page)
                download = download_info.value

            suggested_name = rename_filename or download.suggested_filename or "wfm_workorder.xlsx"
            suggested = normalize_filename(suggested_name)
            if not suggested.lower().endswith(".xlsx"):
                suggested = f"{suggested}.xlsx"
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target_path = download_dir / f"{timestamp}_{suggested}"
            download.save_as(str(target_path))
            if not xlsx_has_data_rows(target_path):
                raise RuntimeError(
                    "File WFM berhasil dibuat, tetapi isinya masih kosong atau baru berisi header. "
                    "Artinya hasil tombol Show belum benar-benar menghasilkan data yang siap diunduh."
                )
            print(f"Download selesai: {target_path}")

            if args.keep_open:
                print("Browser dibiarkan terbuka sesuai permintaan.")
                input("Tekan Enter untuk menutup browser...")
            safe_context_close(context, storage_state_path)
            return target_path
        except Exception:
            save_debug_artifacts(page, download_dir, "wfm_error")
            if args.keep_open:
                print("Browser tetap dibuka karena --keep-open aktif. Periksa field WFM di browser.")
                input("Tekan Enter untuk menutup browser...")
            safe_context_close(context)
            raise


def main() -> int:
    load_dotenv()
    args = parse_args()
    try:
        download_path = download_workorders(args)
    except Exception as exc:
        print(f"Gagal mengunduh data WFM: {exc}")
        return 1

    print()
    print("Ringkasan")
    print("============================")
    print(f"File tersimpan di: {download_path}")
    print("Kalau filter WFM berubah struktur HTML-nya, kamu bisa set selector manual di .env.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
