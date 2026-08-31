from pathlib import Path

import pytest

from local_account_manager import (
    WORKER_MENU,
    archive_paths,
    resolve_project_path,
    update_env_text,
    worker_status,
)


def test_update_env_text_replaces_and_appends_without_touching_other_values():
    original = "KPRO_USERNAME=old\r\nUNCHANGED=value\r\n"

    updated = update_env_text(
        original,
        {"KPRO_USERNAME": "new", "KPRO_PASSWORD": "secret"},
    )

    assert "KPRO_USERNAME=new\r\n" in updated
    assert "KPRO_PASSWORD=secret\r\n" in updated
    assert "UNCHANGED=value\r\n" in updated
    assert "KPRO_USERNAME=old" not in updated


def test_resolve_project_path_rejects_outside_project():
    with pytest.raises(ValueError):
        resolve_project_path("C:/Windows/Temp/session.json", "ignored")


def test_archive_paths_moves_existing_file(tmp_path: Path):
    source = tmp_path / "session.json"
    source.write_text("session", encoding="utf-8")

    # archive_paths itself accepts resolved, already-validated paths.
    from local_account_manager import BACKUP_ROOT
    import local_account_manager

    previous = local_account_manager.BACKUP_ROOT
    local_account_manager.BACKUP_ROOT = tmp_path / "backup"
    try:
        destination = archive_paths([source], "KPRO", "20260828-120000")
    finally:
        local_account_manager.BACKUP_ROOT = previous

    assert destination is not None
    assert not source.exists()
    assert (destination / "session.json").read_text(encoding="utf-8") == "session"


def test_worker_menu_controls_both_kpro_and_ffg():
    assert WORKER_MENU == {
        "3": ("1", "start"),
        "4": ("1", "stop"),
        "5": ("2", "start"),
        "6": ("2", "stop"),
    }


def test_worker_status_reports_process_and_scheduled_task(monkeypatch):
    monkeypatch.setattr("local_account_manager.running_worker_pids", lambda script: [101, 102])
    monkeypatch.setattr("local_account_manager.scheduled_task_state", lambda task: "Running")

    status = worker_status("1")

    assert status["name"] == "KPRO"
    assert status["running"] is True
    assert status["pids"] == [101, 102]
    assert status["task_state"] == "Running"
