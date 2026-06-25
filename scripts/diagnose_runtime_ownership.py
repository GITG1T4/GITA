from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path

try:
    from dotenv import dotenv_values
except Exception:  # pragma: no cover - diagnostic helper
    dotenv_values = None


ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"


def _run(args: list[str]) -> str:
    try:
        return subprocess.check_output(args, cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return ""


def _load_env() -> dict[str, str]:
    if dotenv_values is None or not ENV_PATH.exists():
        return {}
    return {str(k): str(v or "") for k, v in dotenv_values(ENV_PATH).items()}


def _classify_url(value: str) -> str:
    value = (value or "").strip().lower()
    if not value:
        return "missing"
    if "supabase" in value or "pooler.supabase" in value:
        return "supabase"
    if "localhost" in value or "127.0.0.1" in value:
        return "local"
    if "arenhost" in value or "dirgantara" in value or "telkomak" in value:
        return "arenhost"
    if value.startswith(("postgres://", "postgresql://")):
        return "external-postgres"
    return "configured"


def _presence(value: str) -> str:
    return "set" if (value or "").strip() else "missing"


def _env_report(values: dict[str, str]) -> list[tuple[str, str]]:
    keys = [
        "DATABASE_URL",
        "SOURCE_DATABASE_URL",
        "TARGET_DATABASE_URL",
        "DB_SCHEMA",
        "DB_READ_ENABLED",
        "DB_WRITE_ENABLED",
        "KPRO_REMOTE_WORKER_ENABLED",
        "KPRO_WORKER_ID",
        "KPRO_WORKER_API_BASE_URL",
        "KPRO_WORKER_FORCE_DEFAULT_FILTERS",
        "KPRO_DEFAULT_TRANSAKSI",
        "KPRO_DEFAULT_PRODUCT",
        "KPRO_SYNC_TO_GSHEET",
        "WFM_AUTO_DOWNLOAD_ENABLED",
        "WFM_SYNC_TO_GSHEET",
        "TACTICAL_ATTENDANCE_SYNC_ENABLED",
        "OTP_RELAY_ENABLED",
        "WEB_PUBLIC_BASE_URL",
        "GSHEET_READ_FALLBACK_ENABLED",
        "GSHEET_WRITE_BACKUP_ENABLED",
        "FORM_ABSEN_GSHEET_WRITE_ENABLED",
    ]
    report: list[tuple[str, str]] = []
    for key in keys:
        value = values.get(key, "")
        if key.endswith("URL") or key in {"DATABASE_URL", "SOURCE_DATABASE_URL", "TARGET_DATABASE_URL"}:
            report.append((key, _classify_url(value)))
        elif any(secret in key for secret in ("TOKEN", "PASSWORD", "SECRET", "HASH", "KEY")):
            report.append((key, _presence(value)))
        else:
            report.append((key, value.strip() or "missing"))
    return report


def _process_report() -> list[str]:
    if platform.system().lower().startswith("win"):
        command = [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_Process | "
            "Where-Object { $_.Name -like 'python*' } | "
            "ForEach-Object { \"$($_.ProcessId) $($_.CommandLine)\" }",
        ]
    else:
        command = ["bash", "-lc", "ps -eo pid,args | grep -E '[p]ython|[p]assenger' || true"]
    output = _run(command)
    return [line for line in output.splitlines() if line.strip()]


def _session_report() -> list[tuple[str, str]]:
    session_paths = [
        ROOT / "sessions" / "tactical_storage_state.json",
        ROOT / "sessions" / "kpro_storage_state.json",
        ROOT / "sessions" / "otp_relay.session",
        ROOT / ".wfm-browser",
    ]
    rows: list[tuple[str, str]] = []
    for path in session_paths:
        if not path.exists():
            rows.append((str(path.relative_to(ROOT)), "missing"))
            continue
        try:
            mtime = path.stat().st_mtime
            import datetime as _dt

            rows.append(
                (
                    str(path.relative_to(ROOT)),
                    _dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
                )
            )
        except Exception:
            rows.append((str(path.relative_to(ROOT)), "present"))
    return rows


def main() -> int:
    env_values = _load_env()
    print("=== RUNTIME OWNERSHIP DIAGNOSTIC ===")
    print(f"cwd={ROOT}")
    print(f"python={sys.executable}")
    print(f"platform={platform.platform()}")
    print(f"git_branch={_run(['git', 'branch', '--show-current']) or 'unknown'}")
    print(f"git_commit={_run(['git', 'log', '-1', '--oneline']) or 'unknown'}")
    print(f"env_file={'present' if ENV_PATH.exists() else 'missing'}")
    print()

    print("[env sanitized]")
    for key, value in _env_report(env_values):
        print(f"{key}={value}")
    print()

    print("[session files]")
    for path, value in _session_report():
        print(f"{path}={value}")
    print()

    print("[python processes]")
    processes = _process_report()
    if not processes:
        print("none")
    else:
        for line in processes:
            print(line)
    print()

    print("[expected ownership]")
    print("ArenHost: web_app.py via passenger_wsgi.py, bot.py, otp_relay.py, WFM/BIMA if browser/network works")
    print("Local laptop VPN: kpro_worker.py and KPRO browser/download only")
    print("Shared DB: every runtime must point DATABASE_URL to the same production Postgres")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
