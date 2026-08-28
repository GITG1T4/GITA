from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"
BACKUP_ROOT = ROOT / "backups" / "local_accounts"


ACCOUNT_CONFIG = {
    "1": {
        "name": "KPRO",
        "username_key": "KPRO_USERNAME",
        "password_key": "KPRO_PASSWORD",
        "session_keys": (("KPRO_STORAGE_STATE", "sessions/kpro_storage_state.json"),),
        "worker_script": "kpro_worker.py",
        "login_script": "kpro_local_login.py",
    },
    "2": {
        "name": "Ukur Massal",
        "username_key": "FFG_USERNAME",
        "password_key": "FFG_PASSWORD",
        "session_keys": (
            ("FFG_STORAGE_STATE_PATH", "sessions/ffg_storage_state.json"),
            ("FFG_BROWSER_PROFILE", "sessions/ffg_browser_profile"),
        ),
        "worker_script": "ffg_worker.py",
        "login_script": "ffg_local_login.py",
    },
}


def read_env_text(path: Path = ENV_PATH) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8-sig")


def env_values(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def update_env_text(text: str, updates: dict[str, str]) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    pending = dict(updates)
    output: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in pending:
                output.append(f"{key}={pending.pop(key)}")
                continue
        output.append(line)
    if pending:
        if output and output[-1].strip():
            output.append("")
        output.append("# Akun lokal worker; jangan commit file .env.")
        output.extend(f"{key}={value}" for key, value in pending.items())
    return newline.join(output) + newline


def resolve_project_path(value: str, default: str) -> Path:
    configured = Path((value or default).strip())
    resolved = configured.resolve() if configured.is_absolute() else (ROOT / configured).resolve()
    root = ROOT.resolve()
    if resolved == root or not resolved.is_relative_to(root):
        raise ValueError(f"Lokasi sesi di luar project tidak diizinkan: {resolved}")
    return resolved


def archive_paths(paths: Iterable[Path], system_name: str, stamp: str) -> Path | None:
    existing = [path for path in paths if path.exists()]
    if not existing:
        return None
    destination = BACKUP_ROOT / f"session-{system_name.lower().replace(' ', '-')}-{stamp}"
    destination.mkdir(parents=True, exist_ok=False)
    for source in existing:
        target = destination / source.name
        shutil.move(str(source), str(target))
    return destination


def backup_env(stamp: str, path: Path = ENV_PATH) -> Path | None:
    if not path.exists():
        return None
    destination = BACKUP_ROOT / f"env-{stamp}.bak"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, destination)
    return destination


def running_worker_pids(script_name: str) -> list[int]:
    if os.name != "nt":
        return []
    escaped = script_name.replace("'", "''")
    command = (
        "$selfPid=$PID; "
        "Get-CimInstance Win32_Process | "
        f"Where-Object {{ $_.ProcessId -ne $selfPid -and $_.CommandLine -like '*{escaped}*' }} | "
        "Select-Object -ExpandProperty ProcessId"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(value) for value in result.stdout.split() if value.isdigit()]


def prompt_credentials(name: str, current_username: str) -> tuple[str, str] | None:
    print(f"\nGANTI AKUN {name.upper()}")
    if current_username:
        print(f"Username saat ini: {current_username}")
    username = input("Username baru: ").strip()
    if not username:
        print("Dibatalkan: username tidak boleh kosong.")
        return None
    password = getpass.getpass("Password/passcode baru (tidak ditampilkan): ").strip()
    if not password:
        print("Dibatalkan: password tidak boleh kosong.")
        return None
    confirmation = getpass.getpass("Ulangi password/passcode: ").strip()
    if password != confirmation:
        print("Dibatalkan: konfirmasi password tidak sama.")
        return None
    return username, password


def change_account(choice: str) -> int:
    config = ACCOUNT_CONFIG[choice]
    name = str(config["name"])
    pids = running_worker_pids(str(config["worker_script"]))
    if pids:
        print(
            f"Worker {name} masih berjalan (PID: {', '.join(map(str, pids))}).\n"
            "Hentikan worker tersebut dahulu agar sesi akun lama tidak tetap dipakai, lalu jalankan alat ini lagi."
        )
        return 2

    text = read_env_text()
    values = env_values(text)
    credentials = prompt_credentials(name, values.get(str(config["username_key"]), ""))
    if credentials is None:
        return 1
    username, password = credentials
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    session_paths = [
        resolve_project_path(values.get(key, ""), default)
        for key, default in config["session_keys"]  # type: ignore[index]
    ]
    try:
        archived = archive_paths(session_paths, name, stamp)
    except OSError as exc:
        print(f"Gagal mengarsipkan sesi lama: {exc}")
        print("Pastikan browser/worker terkait sudah benar-benar ditutup.")
        return 2

    env_backup = backup_env(stamp)
    updated = update_env_text(
        text,
        {
            str(config["username_key"]): username,
            str(config["password_key"]): password,
        },
    )
    ENV_PATH.write_text(updated, encoding="utf-8")

    print(f"\nAkun {name} sudah diperbarui hanya di komputer ini.")
    if env_backup:
        print(f"Backup konfigurasi: {env_backup}")
    if archived:
        print(f"Sesi lama diarsipkan: {archived}")
    print("Password tidak ditampilkan dan file .env tidak masuk Git.")

    answer = input("Jalankan login ulang sekarang? [Y/n]: ").strip().lower()
    if answer not in {"", "y", "yes", "ya"}:
        print(f"Login nanti dapat dijalankan melalui {config['login_script']}.")
        return 0
    return subprocess.call([sys.executable, str(ROOT / str(config["login_script"]))], cwd=ROOT)


def main() -> int:
    print("=" * 52)
    print(" PENGELOLA AKUN LOKAL SA PALANGKARAYA")
    print(" Password hanya disimpan di .env lokal (diabaikan Git)")
    print("=" * 52)
    print("1. Ganti akun KPRO")
    print("2. Ganti akun Ukur Massal")
    print("0. Batal")
    choice = input("Pilih menu: ").strip()
    if choice == "0":
        return 0
    if choice not in ACCOUNT_CONFIG:
        print("Pilihan tidak valid.")
        return 1
    return change_account(choice)


if __name__ == "__main__":
    raise SystemExit(main())
