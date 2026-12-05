from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys
import time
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
        "login_script": "",
        "task_name": "SA Palangkaraya KPRO VPN Worker",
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
        "task_name": "SA Palangkaraya FFG VPN Worker",
    },
}

WORKER_MENU = {
    "3": ("1", "start"),
    "4": ("1", "stop"),
    "5": ("2", "start"),
    "6": ("2", "stop"),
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


def _run_powershell(command: str, timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def scheduled_task_state(task_name: str) -> str:
    if os.name != "nt" or not task_name:
        return ""
    escaped = task_name.replace("'", "''")
    try:
        result = _run_powershell(
            f"$task=Get-ScheduledTask -TaskName '{escaped}' -ErrorAction SilentlyContinue; "
            "if($task){$task.State}"
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def worker_status(choice: str) -> dict[str, object]:
    config = ACCOUNT_CONFIG[choice]
    pids = running_worker_pids(str(config["worker_script"]))
    return {
        "name": str(config["name"]),
        "running": bool(pids),
        "pids": pids,
        "task_state": scheduled_task_state(str(config.get("task_name") or "")),
    }


def print_worker_statuses() -> None:
    print("\nSTATUS WORKER")
    for choice in ("1", "2"):
        status = worker_status(choice)
        state = "ON" if status["running"] else "OFF"
        pid_text = ", ".join(map(str, status["pids"])) if status["pids"] else "-"
        task_text = f" | Scheduled Task: {status['task_state']}" if status["task_state"] else ""
        print(f"- {status['name']}: {state} | PID: {pid_text}{task_text}")


def _stop_process_tree(pid: int) -> bool:
    result = subprocess.run(
        ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    return result.returncode == 0


def stop_worker(choice: str) -> bool:
    config = ACCOUNT_CONFIG[choice]
    name = str(config["name"])
    task_name = str(config.get("task_name") or "")
    if task_name and os.name == "nt":
        escaped = task_name.replace("'", "''")
        try:
            _run_powershell(
                f"Stop-ScheduledTask -TaskName '{escaped}' -ErrorAction SilentlyContinue",
            )
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Gagal menghentikan Scheduled Task {name}: {exc}")
            return False

    pids = running_worker_pids(str(config["worker_script"]))
    pid_set = set(pids)
    root_pids = list(pids)
    if os.name == "nt" and pids:
        joined = ",".join(map(str, pids))
        try:
            result = _run_powershell(
                f"Get-CimInstance Win32_Process | Where-Object {{$_.ProcessId -in @({joined})}} | "
                "ForEach-Object {\"$($_.ProcessId) $($_.ParentProcessId)\"}"
            )
            parents = {
                int(parts[0]): int(parts[1])
                for line in result.stdout.splitlines()
                if len(parts := line.split()) == 2 and all(value.isdigit() for value in parts)
            }
            root_pids = [pid for pid in pids if parents.get(pid) not in pid_set]
        except (OSError, subprocess.SubprocessError):
            root_pids = list(pids)
    for pid in root_pids:
        _stop_process_tree(pid)

    for _ in range(10):
        if not running_worker_pids(str(config["worker_script"])):
            print(f"Worker {name} sudah OFF.")
            return True
        time.sleep(1)
    print(f"Worker {name} belum berhenti sepenuhnya.")
    return False


def _pythonw_path() -> Path:
    candidates = [
        ROOT / "venv" / "Scripts" / "pythonw.exe",
        ROOT / ".venv" / "Scripts" / "pythonw.exe",
        Path(sys.executable).with_name("pythonw.exe"),
    ]
    return next((path for path in candidates if path.exists()), Path(sys.executable))


def start_worker(choice: str) -> bool:
    config = ACCOUNT_CONFIG[choice]
    name = str(config["name"])
    if running_worker_pids(str(config["worker_script"])):
        print(f"Worker {name} sudah ON.")
        return True
    task_name = str(config.get("task_name") or "")
    if task_name and scheduled_task_state(task_name):
        escaped = task_name.replace("'", "''")
        try:
            result = _run_powershell(
                f"Start-ScheduledTask -TaskName '{escaped}' -ErrorAction Stop",
            )
            if result.returncode != 0:
                raise RuntimeError(result.stderr.strip() or "Scheduled Task gagal dijalankan")
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            print(f"Gagal menyalakan worker {name}: {exc}")
            return False
    else:
        flags = 0
        if os.name == "nt":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            subprocess.Popen(
                [str(_pythonw_path()), str(ROOT / str(config["worker_script"]))],
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=flags,
            )
        except OSError as exc:
            print(f"Gagal menyalakan worker {name}: {exc}")
            return False

    for _ in range(10):
        pids = running_worker_pids(str(config["worker_script"]))
        if pids:
            print(f"Worker {name} sudah ON (PID: {', '.join(map(str, pids))}).")
            return True
        time.sleep(1)
    print(f"Worker {name} belum terdeteksi setelah dinyalakan. Periksa log worker.")
    return False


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
        print(f"Worker {name} masih berjalan (PID: {', '.join(map(str, pids))}).")
        answer = input("Hentikan worker dan lanjutkan ganti akun? [Y/n]: ").strip().lower()
        if answer not in {"", "y", "yes", "ya"}:
            print("Ganti akun dibatalkan; worker tetap berjalan.")
            return 1
        if not stop_worker(choice):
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

    if not config["login_script"]:
        print(f"Login {name} dijalankan melalui n8n. Aktifkan worker setelah sesi diperbarui.")
        return 0
    answer = input("Jalankan login ulang sekarang? [Y/n]: ").strip().lower()
    if answer not in {"", "y", "yes", "ya"}:
        print(f"Login nanti dapat dijalankan melalui {config['login_script']}.")
        return 0
    login_result = subprocess.call([sys.executable, str(ROOT / str(config["login_script"]))], cwd=ROOT)
    if login_result != 0:
        print(f"Login {name} belum berhasil. Worker tetap OFF agar akun lama tidak digunakan.")
        return login_result
    restart = input(f"Login berhasil. Aktifkan worker {name} sekarang? [Y/n]: ").strip().lower()
    if restart in {"", "y", "yes", "ya"}:
        return 0 if start_worker(choice) else 2
    print(f"Worker {name} tetap OFF dan dapat dinyalakan dari menu pengelola akun.")
    return 0


def main() -> int:
    print("=" * 52)
    print(" PENGELOLA AKUN LOKAL SA PALANGKARAYA")
    print(" Password hanya disimpan di .env lokal (diabaikan Git)")
    print("=" * 52)
    print("1. Ganti akun KPRO")
    print("2. Ganti akun Ukur Massal")
    print("3. ON worker KPRO")
    print("4. OFF worker KPRO")
    print("5. ON worker FFG")
    print("6. OFF worker FFG")
    print("7. Lihat status semua worker")
    print("0. Batal")
    choice = input("Pilih menu: ").strip()
    if choice == "0":
        return 0
    if choice in ACCOUNT_CONFIG:
        return change_account(choice)
    if choice in WORKER_MENU:
        worker_choice, action = WORKER_MENU[choice]
        return 0 if (start_worker(worker_choice) if action == "start" else stop_worker(worker_choice)) else 2
    if choice == "7":
        print_worker_statuses()
        return 0
    print("Pilihan tidak valid.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
