from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
import os


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    access_reviewed: bool = False
    allowed_users: frozenset[int] = frozenset()
    private_root: Path = Path("instance/ont_mission")
    portal_url: str = ""
    tactical_enabled: bool = False
    reports_enabled: bool = False
    async_imports: bool = False

    @classmethod
    def from_env(cls):
        yes = lambda name: os.getenv(name, "false").lower() == "true"
        if not yes('ONT_ENABLED'):
            return cls()  # Malformed unused ONT env cannot prevent legacy bot startup.
        return cls(yes("ONT_ENABLED"), yes("ONT_PII_ACCESS_REVIEWED"),
                   frozenset(int(x.strip()) for x in os.getenv("ONT_ALLOWED_USER_IDS", "").split(",") if x.strip()),
                   Path(os.getenv("ONT_PRIVATE_ROOT", "instance/ont_mission")),
                   os.getenv("ONT_UPLOAD_PORTAL_URL", ""), yes("ONT_TACTICAL_ENABLED"), yes("ONT_REPORTS_ENABLED"),yes('ONT_ASYNC_IMPORTS'))

    def authorize_upload(self, user_id, private, existing_authorized):
        return bool(self.enabled and self.access_reviewed and private and existing_authorized and user_id in self.allowed_users)

    def safe_portal(self):
        url = urlparse(self.portal_url)
        return self.portal_url if url.scheme == "https" and url.hostname and not url.username and not url.password else ""
