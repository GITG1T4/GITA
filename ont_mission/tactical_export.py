"""Unwired, opt-in ONT-only export adapter. Never submits a login form."""
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4
from .tactical_worker import NeedsInteractiveAuth


@dataclass(frozen=True)
class ExportPlan:
    export_url: str
    export_selector: str
    identity_selector: str
    dedicated_account_label: str
    selectors_reviewed: bool = False

    def validate(self):
        url=urlparse(self.export_url)
        if (not self.selectors_reviewed or url.scheme!='https' or url.hostname!='tacticalpro.co.id'
            or url.username or url.password or url.port not in (None,443) or url.fragment
            or not all(v.strip() for v in (self.export_selector,self.identity_selector,self.dedicated_account_label))):
            raise ValueError('ONT_EXPORT_SELECTOR_ACCOUNT_REVIEW_REQUIRED')
        return url


class DedicatedExportAdapter:
    def __init__(self, plan, playwright_factory=None):
        self.plan=plan
        self.factory=playwright_factory

    def download_existing_session(self,session,profile,downloads):
        self.plan.validate()  # Invalid/unreviewed plan must not start a browser.
        session,profile,downloads=map(Path,(session,profile,downloads))
        root=session.parent.parent.resolve()
        if (root.name!='ont_mission' or session.name!='ont_tactical_storage_state.json'
            or profile.resolve()!=root/'browser' or downloads.resolve()!=root/'downloads'
            or any(p.is_symlink() or not p.resolve().is_relative_to(root) for p in (session,profile,downloads))):
            raise ValueError('DEDICATED_ONT_PATHS_REQUIRED')
        if not session.is_file():raise NeedsInteractiveAuth()
        factory=self.factory
        if factory is None:
            from playwright.sync_api import sync_playwright
            factory=sync_playwright
        # New browser process and ephemeral profile, ONT-only storage state; no CDP attach,
        # persistent legacy profile, state save, login(), form fill or automatic reauthentication.
        with factory() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                context=browser.new_context(storage_state=str(session),accept_downloads=True)
                def guard(route):
                    if urlparse(route.request.url).hostname=='tacticalpro.co.id':route.continue_()
                    else:route.abort()
                context.route('**/*',guard)
                page=context.new_page()
                page.goto(self.plan.export_url,wait_until='domcontentloaded',timeout=30000)
                if page.url!=self.plan.export_url:raise NeedsInteractiveAuth()
                identity=page.locator(self.plan.identity_selector)
                if identity.count()!=1 or identity.inner_text(timeout=10000).strip()!=self.plan.dedicated_account_label:
                    raise NeedsInteractiveAuth()
                downloads.mkdir(parents=True,exist_ok=True,mode=0o700)
                with page.expect_download(timeout=60000) as pending:
                    page.locator(self.plan.export_selector).click(timeout=10000)
                download=pending.value
                if not (download.suggested_filename or '').lower().endswith('.xlsx'):
                    raise ValueError('ONT_EXPORT_XLSX_REQUIRED')
                target=downloads/(uuid4().hex+'.xlsx')
                try:
                    download.save_as(str(target));target.chmod(0o600)
                    if not 0<target.stat().st_size<=64*1024*1024:
                        raise ValueError('ONT_EXPORT_SIZE_INVALID')
                except Exception:
                    target.unlink(missing_ok=True)
                    raise
                return target
            finally:browser.close()
