from __future__ import annotations

import json
import logging
import os
import re
import hashlib
import time
import uuid
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psycopg
from psycopg import sql


ROOT = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


def _env_value(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is not None:
        return value.strip()

    env_path = ROOT / ".env"
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not raw_line or raw_line.lstrip().startswith("#") or "=" not in raw_line:
                continue
            key, raw_value = raw_line.split("=", 1)
            if key.strip() == name:
                return raw_value.strip().strip("'\"")
    return default


def _env_bool(name: str, default: bool = False) -> bool:
    value = _env_value(name)
    if value == "":
        return default
    return value.lower() in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, default: int) -> int:
    value = _env_value(name)
    if value == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _schema_name() -> str:
    schema = _env_value("DB_SCHEMA", "bot_sa") or "bot_sa"
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema):
        raise ValueError("DB_SCHEMA tidak valid")
    return schema


def database_backend_info() -> dict[str, str]:
    """Return a secret-free description of the configured PostgreSQL backend."""
    parsed = urlparse(_env_value("DATABASE_URL"))
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        provider = "unconfigured"
        label = "Database belum dikonfigurasi"
    elif "supabase" in hostname:
        provider = "supabase"
        label = "Supabase PostgreSQL"
    elif hostname in {"localhost", "127.0.0.1", "::1"} or "arenhost" in hostname or "dirgantara" in hostname:
        provider = "arenhost"
        label = "PostgreSQL ArenHost"
    else:
        provider = "postgresql"
        label = "PostgreSQL eksternal"
    return {"provider": provider, "label": label}


def is_write_enabled() -> bool:
    return bool(
        _env_value("DATABASE_URL")
        and (_env_bool("DB_WRITE_ENABLED") or _env_bool("DB_DUAL_WRITE_ENABLED"))
    )


def is_read_enabled() -> bool:
    return bool(_env_value("DATABASE_URL") and _env_bool("DB_READ_ENABLED"))


def _connect() -> psycopg.Connection:
    database_url = _env_value("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL belum diisi")
    # Some shared-hosting resolvers do not expose a localhost DNS entry even
    # though PostgreSQL is listening on loopback. An IP literal avoids that
    # resolver failure without changing credentials or database selection.
    database_url = re.sub(
        r"(?i)(@|host=)localhost(?=[:/\s]|$)",
        lambda match: f"{match.group(1)}127.0.0.1",
        database_url,
    )
    connect_timeout = max(1, _env_int("DB_CONNECT_TIMEOUT_SECONDS", 5))
    statement_timeout = max(1000, _env_int("DB_STATEMENT_TIMEOUT_SECONDS", 15000))
    retry_count = max(1, _env_int("DB_CONNECT_RETRY_COUNT", 3))
    retry_delay = max(0.2, _env_int("DB_CONNECT_RETRY_DELAY_MS", 800) / 1000)
    sslmode = _env_value("DB_SSLMODE", "require") or "require"
    last_error: Exception | None = None
    for attempt in range(retry_count):
        try:
            return psycopg.connect(
                database_url,
                connect_timeout=connect_timeout,
                sslmode=sslmode,
                options=(
                    f"-c statement_timeout={statement_timeout} "
                    "-c timezone=Asia/Jakarta"
                ),
            )
        except psycopg.OperationalError as exc:
            last_error = exc
            if attempt >= retry_count - 1:
                break
            time.sleep(retry_delay * (attempt + 1))
    if last_error is not None:
        raise last_error
    raise RuntimeError("Koneksi database gagal")


def get_connection() -> psycopg.Connection:
    return _connect()


def run_migrations(migrations_dir: str | Path | None = None) -> list[str]:
    if not _env_value("DATABASE_URL"):
        raise RuntimeError("DATABASE_URL belum diisi")

    migration_roots: list[Path] = []
    if migrations_dir is not None:
        migration_roots.append(Path(migrations_dir))
    else:
        migration_roots.extend([ROOT / "migrations" / "supabase", ROOT / "migrations"])

    migration_files: list[Path] = []
    seen: set[Path] = set()
    for root in migration_roots:
        if not root.exists():
            continue
        for migration_file in sorted(root.glob("*.sql")):
            resolved = migration_file.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            migration_files.append(migration_file)

    if not migration_files:
        raise RuntimeError("Tidak ada file migration SQL")

    applied: list[str] = []
    with _connect() as conn:
        with conn.cursor() as cur:
            schema = _schema_name()
            cur.execute(sql.SQL("create schema if not exists {}").format(sql.Identifier(schema)))
            cur.execute(
                sql.SQL(
                    """
                    create table if not exists {}.schema_migrations (
                        version text primary key,
                        applied_at timestamptz not null default now()
                    )
                    """
                ).format(sql.Identifier(schema))
            )
            cur.execute(sql.SQL("select version from {}.schema_migrations").format(sql.Identifier(schema)))
            existing_versions = {str(row[0]) for row in cur.fetchall()}
            for migration_file in migration_files:
                version = migration_file.stem
                if version in existing_versions:
                    continue
                cur.execute(migration_file.read_text(encoding="utf-8"))
                cur.execute(
                    sql.SQL("insert into {}.schema_migrations (version) values (%s) on conflict do nothing").format(
                        sql.Identifier(schema)
                    ),
                    (version,),
                )
                existing_versions.add(version)
                applied.append(migration_file.name)
    return applied


def normalize_name(value: Any) -> str:
    text = str(value or "").strip().upper()
    return re.sub(r"\s+", " ", text)


def normalize_nik(value: Any) -> str:
    text = str(value or "").strip()
    return re.sub(r"\D+", "", text)


def _parse_local_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _parse_kpro_date(value: Any) -> date | None:
    parsed = _parse_local_datetime(value)
    return parsed.date() if parsed else None


def _parse_local_date(value: Any):
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    parsed_dt = _parse_local_datetime(text)
    return parsed_dt.date() if parsed_dt else None


def _date_only(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    parsed = _parse_local_date(value)
    if parsed is None:
        raise ValueError(f"Tanggal tidak valid: {value!r}")
    return parsed


def _json_dump(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False, default=str)


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    digits = re.sub(r"\D+", "", str(value))
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def _decimal_or_none(value: Any) -> int | None:
    return _int_or_none(value)


def _first_value(payload: dict[str, Any], *keys: str) -> str:
    lowered = {str(key).strip().lower(): value for key, value in payload.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _payload_request_time(payload: dict[str, Any]) -> datetime:
    return (
        _parse_local_datetime(
            _first_value(payload, "timestamp", "request_time", "request time", "waktu")
        )
        or datetime.now()
    )


def _payload_request_date(payload: dict[str, Any]) -> date | None:
    return _parse_local_date(_first_value(payload, "tanggal", "request_date", "request date", "tanggal input"))


def _month_range(year: int, month: int) -> tuple[date, date]:
    start = date(int(year), int(month), 1)
    if start.month == 12:
        end = date(start.year + 1, 1, 1)
    else:
        end = date(start.year, start.month + 1, 1)
    return start, end


def _get_or_create_technician_id(
    cur: psycopg.Cursor,
    schema: str,
    *,
    full_name: str,
    normalized_name: str,
    nik: str,
    job_id_real: str,
    stream: str,
    sto: str,
    telegram_username: str,
    telegram_user_id: str,
    raw: dict[str, Any],
) -> int | None:
    if not normalized_name:
        return None

    cur.execute(
        sql.SQL("select id from {}.technicians where normalized_name = %s").format(
            sql.Identifier(schema)
        ),
        (normalized_name,),
    )
    row = cur.fetchone()
    if row:
        technician_id = row[0]
        cur.execute(
            sql.SQL(
                """
                update {}.technicians
                set nik = coalesce(nullif(%s, ''), nik),
                    full_name = coalesce(nullif(%s, ''), full_name),
                    job_id_real = coalesce(nullif(%s, ''), job_id_real),
                    stream = coalesce(nullif(%s, ''), stream),
                    sto = coalesce(nullif(%s, ''), sto),
                    telegram_username = coalesce(nullif(%s, ''), telegram_username),
                    telegram_user_id = coalesce(nullif(%s, ''), telegram_user_id),
                    telegram_chat_id = coalesce(nullif(%s, ''), telegram_chat_id),
                    chat_id = coalesce(nullif(%s, ''), chat_id),
                    raw = raw || %s::jsonb
                where id = %s
                """
            ).format(sql.Identifier(schema)),
            (
                nik,
                full_name,
                job_id_real,
                stream,
                sto,
                telegram_username,
                telegram_user_id,
                telegram_user_id,
                telegram_user_id,
                _json_dump(raw),
                technician_id,
            ),
        )
        return technician_id

    cur.execute(
        sql.SQL(
            """
            insert into {}.technicians (
                nik, full_name, normalized_name, telegram_username, telegram_user_id,
                telegram_chat_id, chat_id, job_id_real, stream, sto, active, source, raw
            )
            values (
                nullif(%s, ''), %s, %s, nullif(%s, ''), nullif(%s, ''),
                nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                true, 'bot_dual_write', %s::jsonb
            )
            returning id
            """
        ).format(sql.Identifier(schema)),
        (
            nik,
            full_name,
            normalized_name,
            telegram_username,
            telegram_user_id,
            telegram_user_id,
            telegram_user_id,
            job_id_real,
            stream,
            sto,
            _json_dump(raw),
        ),
    )
    return cur.fetchone()[0]


def insert_attendance(
    form_data: dict[str, Any],
    *,
    source_sheet_row: int | None = None,
    raw_row: dict[str, Any] | None = None,
) -> bool:
    if not is_write_enabled():
        return False

    schema = _schema_name()
    full_name = str(form_data.get("nama_teknisi") or form_data.get("full_name") or "").strip()
    normalized_name = normalize_name(full_name)
    attendance_date = _parse_local_date(form_data.get("tanggal_absen"))
    if not full_name or attendance_date is None:
        raise ValueError("Data absen tidak lengkap untuk disimpan ke Postgres")

    input_time = _parse_local_datetime(form_data.get("waktu_input"))
    nik = str(form_data.get("nik") or "").strip()
    job_id_real = str(form_data.get("real_job") or form_data.get("job_id_real") or "").strip()
    stream = str(form_data.get("stream") or "").strip()
    sto = str(form_data.get("sto") or "").strip()
    telegram_username = str(form_data.get("telegram_user") or "").strip()
    telegram_user_id = str(form_data.get("telegram_id") or "").strip()
    raw_payload = {"form_data": form_data, "raw_row": raw_row or {}}
    status_waktu = str(form_data.get("status_waktu") or "").strip()
    status_absen = str(form_data.get("status_absen") or "").strip()
    is_late = "TELAT" in status_waktu.upper() or "TERLAMBAT" in status_waktu.upper() or "TELAT" in status_absen.upper()
    evident_file_name = str(form_data.get("evident_file_name") or "").strip()
    evident_path = str(form_data.get("evident_path") or "").strip()
    total_telat_text = str(form_data.get("jumlah_telat") or "0").strip() or "0"
    try:
        total_telat = int(total_telat_text)
    except ValueError:
        total_telat = 0

    with _connect() as conn:
        with conn.cursor() as cur:
            technician_id = _get_or_create_technician_id(
                cur,
                schema,
                full_name=full_name,
                normalized_name=normalized_name,
                nik=nik,
                job_id_real=job_id_real,
                stream=stream,
                sto=sto,
                telegram_username=telegram_username,
                telegram_user_id=telegram_user_id,
                raw={"last_attendance": form_data},
            )
            cur.execute(
                sql.SQL(
                    """
                    select id
                    from {}.attendance
                    where attendance_date = %s and normalized_name = %s
                    order by id desc
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (attendance_date, normalized_name),
            )
            existing = cur.fetchone()
            if existing:
                attendance_id = existing[0]
                cur.execute(
                    sql.SQL(
                        """
                        update {}.attendance
                        set input_time = coalesce(%s, input_time),
                            input_timestamp = coalesce(%s, input_timestamp, input_time),
                            technician_id = coalesce(%s, technician_id),
                            nik = coalesce(nullif(%s, ''), nik),
                            full_name = %s,
                            keterangan = nullif(%s, ''),
                            stream = nullif(%s, ''),
                            job_id_real = nullif(%s, ''),
                            status_waktu = nullif(%s, ''),
                            status_absen = nullif(%s, ''),
                            is_late = %s,
                            total_telat = %s,
                            evident_file_name = coalesce(nullif(%s, ''), evident_file_name),
                            evident_filename = coalesce(nullif(%s, ''), evident_filename, evident_file_name),
                            evident_path = coalesce(nullif(%s, ''), evident_path),
                            telegram_user_id = coalesce(nullif(%s, ''), telegram_user_id),
                            telegram_username = coalesce(nullif(%s, ''), telegram_username),
                            chat_id = coalesce(nullif(%s, ''), chat_id),
                            raw = raw || %s::jsonb,
                            raw_payload = raw_payload || %s::jsonb,
                            updated_at = now()
                        where id = %s
                        """
                    ).format(sql.Identifier(schema)),
                    (
                        input_time,
                        input_time,
                        technician_id,
                        nik,
                        full_name,
                        str(form_data.get("keterangan") or "").strip(),
                        stream,
                        job_id_real,
                        status_waktu,
                        status_absen,
                        is_late,
                        total_telat,
                        evident_file_name,
                        evident_file_name,
                        evident_path,
                        telegram_user_id,
                        telegram_username,
                        telegram_user_id,
                        _json_dump(raw_payload),
                        _json_dump(raw_payload),
                        attendance_id,
                    ),
                )
            else:
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.attendance (
                            attendance_date, input_time, input_timestamp, technician_id, nik, full_name,
                            normalized_name, keterangan, stream, job_id_real, status_waktu,
                            status_absen, is_late, total_telat, evident_file_name, evident_filename,
                            evident_path, telegram_user_id, telegram_username, chat_id, source,
                            source_sheet_row, raw, raw_payload
                        )
                        values (
                            %s, %s, %s, %s, nullif(%s, ''), %s, %s, nullif(%s, ''),
                            nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                            nullif(%s, ''), %s, %s, nullif(%s, ''), nullif(%s, ''),
                            nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                            'bot_dual_write', %s, %s::jsonb, %s::jsonb
                        )
                        returning id
                        """
                    ).format(sql.Identifier(schema)),
                    (
                        attendance_date,
                        input_time,
                        input_time,
                        technician_id,
                        nik,
                        full_name,
                        normalized_name,
                        str(form_data.get("keterangan") or "").strip(),
                        stream,
                        job_id_real,
                        status_waktu,
                        status_absen,
                        is_late,
                        total_telat,
                        evident_file_name,
                        evident_file_name,
                        evident_path,
                        telegram_user_id,
                        telegram_username,
                        telegram_user_id,
                        source_sheet_row,
                        _json_dump(raw_payload),
                        _json_dump(raw_payload),
                    ),
                )
                attendance_id = cur.fetchone()[0]

            if evident_file_name or evident_path:
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.attendance_files (
                            attendance_id, file_name, file_path, analysis
                        )
                        values (%s, nullif(%s, ''), nullif(%s, ''), %s::jsonb)
                        """
                    ).format(sql.Identifier(schema)),
                    (
                        attendance_id,
                        evident_file_name,
                        evident_path,
                        _json_dump({"file_unique_id": form_data.get("evident_unique_id", "")}),
                    ),
                )
    return True


def insert_bot_log(payload: dict[str, Any]) -> bool:
    if not is_write_enabled():
        return False

    schema = _schema_name()
    log_time = _parse_local_datetime(payload.get("timestamp")) or datetime.now()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.bot_logs (
                        log_time, command, message, status, detail, user_id,
                        username, full_name, chat_id, chat_type, raw
                    )
                    values (
                        %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), %s::jsonb
                    )
                    """
                ).format(sql.Identifier(schema)),
                (
                    log_time,
                    str(payload.get("command") or ""),
                    str(payload.get("message") or ""),
                    str(payload.get("status") or ""),
                    str(payload.get("detail") or ""),
                    str(payload.get("user_id") or ""),
                    str(payload.get("username") or ""),
                    str(payload.get("full_name") or ""),
                    str(payload.get("chat_id") or ""),
                    str(payload.get("chat_type") or ""),
                    _json_dump(payload),
                ),
            )
    return True


def fetch_bot_logs(
    *,
    command: str = "",
    status: str = "",
    limit: int = 200,
    offset: int = 0,
    since_hours: int | None = None,
) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    clauses: list[sql.SQL] = []
    params: list[Any] = []
    command_text = str(command or "").strip()
    status_text = str(status or "").strip().upper()
    if command_text:
        clauses.append(sql.SQL("command ilike %s"))
        params.append(f"%{command_text}%")
    if status_text:
        clauses.append(sql.SQL("upper(coalesce(status, '')) = %s"))
        params.append(status_text)
    if since_hours is not None:
        clauses.append(sql.SQL("log_time >= %s"))
        params.append(datetime.now() - timedelta(hours=max(1, int(since_hours))))
    where_sql = sql.SQL(" where ") + sql.SQL(" and ").join(clauses) if clauses else sql.SQL("")
    params.append(max(1, min(int(limit), 1000)))
    params.append(max(0, int(offset)))

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, log_time, command, message, status, detail, user_id,
                           username, full_name, chat_id, chat_type, raw, created_at
                    from {}.bot_logs
                    {where_sql}
                    order by log_time desc, id desc
                    limit %s offset %s
                    """
                ).format(sql.Identifier(schema), where_sql=where_sql),
                params,
            )
            columns = [desc.name for desc in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]
            for row in rows:
                log_time = row.get("log_time")
                row["log_time_text"] = log_time.strftime("%d/%m/%Y %H:%M:%S") if log_time else ""
            return rows


def get_bot_log_summary(*, since_hours: int = 24) -> dict[str, Any]:
    if not is_read_enabled():
        return {
            "total": 0,
            "success": 0,
            "error": 0,
            "hit": 0,
            "since_hours": since_hours,
        }

    schema = _schema_name()
    started_at = datetime.now() - timedelta(hours=max(1, int(since_hours)))
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select count(*),
                           count(*) filter (where upper(coalesce(status, '')) = 'SUCCESS'),
                           count(*) filter (where upper(coalesce(status, '')) in ('ERROR', 'FAILED', 'TIMEOUT')),
                           count(*) filter (where upper(coalesce(status, '')) = 'HIT')
                    from {}.bot_logs
                    where log_time >= %s
                    """
                ).format(sql.Identifier(schema)),
                (started_at,),
            )
            row = cur.fetchone() or (0, 0, 0, 0)
            return {
                "total": int(row[0] or 0),
                "success": int(row[1] or 0),
                "error": int(row[2] or 0),
                "hit": int(row[3] or 0),
                "since_hours": since_hours,
            }


def update_technician_contact(full_name: str, username: str = "", chat_id: str = "") -> bool:
    if not is_write_enabled():
        return False

    normalized_name = normalize_name(full_name)
    if not normalized_name or (not username and not chat_id):
        return False

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.technicians
                    set telegram_username = coalesce(nullif(%s, ''), telegram_username),
                        telegram_user_id = coalesce(nullif(%s, ''), telegram_user_id),
                        telegram_chat_id = coalesce(nullif(%s, ''), telegram_chat_id),
                        chat_id = coalesce(nullif(%s, ''), chat_id),
                        raw = raw || %s::jsonb
                    where normalized_name = %s
                    """
                ).format(sql.Identifier(schema)),
                (
                    username.strip().lstrip("@"),
                    chat_id.strip(),
                    chat_id.strip(),
                    chat_id.strip(),
                    _json_dump({"telegram_contact": {"username": username, "chat_id": chat_id}}),
                    normalized_name,
                ),
            )
            return cur.rowcount > 0


def get_technician_by_nik(nik: str) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None

    clean_nik = normalize_nik(nik)
    if not clean_nik:
        return None

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, nik, full_name, normalized_name, telegram_username,
                           telegram_user_id, telegram_chat_id, chat_id, job_id_real,
                           job_tactical, stream, sto, service_area, sub_area, sektor, mitra,
                           unit, craft, vehicle_plate, source_row, source_key, notes,
                           active, raw, extra_fields
                    from {}.technicians
                    where regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') = %s
                    order by active desc, id
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (clean_nik,),
            )
            row = cur.fetchone()
            if not row:
                return None
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, row))


def get_technician_by_chat_id(chat_id: str) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None

    clean_chat_id = str(chat_id or "").strip()
    if not clean_chat_id:
        return None

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, nik, full_name, normalized_name, telegram_username,
                           telegram_user_id, telegram_chat_id, chat_id, job_id_real,
                           job_tactical, stream, sto, service_area, sub_area, sektor, mitra,
                           unit, craft, vehicle_plate, source_row, source_key, notes,
                           active, raw, extra_fields
                    from {}.technicians
                    where telegram_chat_id = %s
                       or chat_id = %s
                       or telegram_user_id = %s
                    order by active desc, id
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (clean_chat_id, clean_chat_id, clean_chat_id),
            )
            row = cur.fetchone()
            if not row:
                return None
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, row))


def update_technician_contact_by_nik(nik: str, username: str = "", chat_id: str = "") -> bool:
    if not is_write_enabled():
        return False

    clean_nik = normalize_nik(nik)
    if not clean_nik or (not username and not chat_id):
        return False

    schema = _schema_name()
    clean_username = str(username or "").strip().lstrip("@")
    clean_chat_id = str(chat_id or "").strip()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.technicians
                    set telegram_username = coalesce(nullif(%s, ''), telegram_username),
                        telegram_user_id = coalesce(nullif(%s, ''), telegram_user_id),
                        telegram_chat_id = coalesce(nullif(%s, ''), telegram_chat_id),
                        chat_id = coalesce(nullif(%s, ''), chat_id),
                        raw = raw || %s::jsonb
                    where regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') = %s
                    """
                ).format(sql.Identifier(schema)),
                (
                    clean_username,
                    clean_chat_id,
                    clean_chat_id,
                    clean_chat_id,
                    _json_dump({"telegram_contact": {"username": clean_username, "chat_id": clean_chat_id}}),
                    clean_nik,
                ),
            )
            return cur.rowcount > 0


def _approval_key(nik: Any = "", chat_id: Any = "") -> str:
    clean_chat_id = str(chat_id or "").strip()
    if clean_chat_id:
        return f"chat:{clean_chat_id}"
    clean_nik = normalize_nik(nik)
    if clean_nik:
        return f"nik:{clean_nik}"
    return ""


def upsert_pending_account_approval(payload: dict[str, Any]) -> bool:
    if not is_write_enabled():
        return False

    nik = str(payload.get("nik") or payload.get("NIK") or "").strip()
    if not normalize_nik(nik):
        raise ValueError("NIK pending approval tidak valid")

    schema = _schema_name()
    chat_id = str(
        payload.get("telegram_chat_id")
        or payload.get("chat_id")
        or payload.get("user_id")
        or ""
    ).strip()
    username = str(payload.get("telegram_username") or payload.get("username") or "").strip().lstrip("@")
    approval_key = str(payload.get("approval_key") or _approval_key(nik, chat_id)).strip()
    requested_at = _parse_local_datetime(payload.get("requested_at") or payload.get("timestamp")) or datetime.now()

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.pending_account_approvals (
                        approval_key, nik, sto, service_area, telegram_username,
                        telegram_chat_id, full_name, status, requested_at, raw_payload
                    )
                    values (
                        nullif(%s, ''), %s, nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), %s, %s, %s::jsonb
                    )
                    on conflict (approval_key) where approval_key is not null and btrim(approval_key) <> ''
                    do update set
                        nik = excluded.nik,
                        sto = coalesce(excluded.sto, pending_account_approvals.sto),
                        service_area = coalesce(excluded.service_area, pending_account_approvals.service_area),
                        telegram_username = coalesce(excluded.telegram_username, pending_account_approvals.telegram_username),
                        telegram_chat_id = coalesce(excluded.telegram_chat_id, pending_account_approvals.telegram_chat_id),
                        full_name = coalesce(excluded.full_name, pending_account_approvals.full_name),
                        status = case
                            when pending_account_approvals.status in ('APPROVED', 'REJECTED') then pending_account_approvals.status
                            else excluded.status
                        end,
                        requested_at = least(pending_account_approvals.requested_at, excluded.requested_at),
                        raw_payload = pending_account_approvals.raw_payload || excluded.raw_payload,
                        updated_at = now()
                    """
                ).format(sql.Identifier(schema)),
                (
                    approval_key,
                    nik,
                    str(payload.get("sto") or ""),
                    str(payload.get("service_area") or payload.get("service area") or ""),
                    username,
                    chat_id,
                    str(payload.get("full_name") or payload.get("requester_full_name") or ""),
                    str(payload.get("status") or "PENDING").strip().upper() or "PENDING",
                    requested_at,
                    _json_dump(payload),
                ),
            )
    return True


def fetch_pending_account_approvals(limit: int = 200) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.pending_account_approvals
                    where upper(coalesce(status, 'PENDING')) = 'PENDING'
                    order by requested_at desc, id desc
                    limit %s
                    """
                ).format(sql.Identifier(schema)),
                (max(1, int(limit)),),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def get_pending_account_approval(identifier: str) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None

    lookup = str(identifier or "").strip()
    clean_nik = normalize_nik(lookup)
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.pending_account_approvals
                    where upper(coalesce(status, 'PENDING')) = 'PENDING'
                      and (
                        approval_key = %s
                        or telegram_chat_id = %s
                        or regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') = %s
                      )
                    order by requested_at desc, id desc
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (lookup, lookup, clean_nik),
            )
            row = cur.fetchone()
            if not row:
                return None
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, row))


def resolve_pending_account_approval(
    identifier: str,
    status: str,
    *,
    reason: str = "",
    actor_user_id: str = "",
    actor_username: str = "",
    actor_full_name: str = "",
) -> bool:
    if not is_write_enabled():
        return False

    lookup = str(identifier or "").strip()
    clean_nik = normalize_nik(lookup)
    clean_status = str(status or "").strip().upper()
    if clean_status not in {"APPROVED", "REJECTED"}:
        raise ValueError("Status resolve pending approval tidak valid")

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.pending_account_approvals
                    set status = %s,
                        resolved_at = now(),
                        resolved_by_user_id = nullif(%s, ''),
                        resolved_by_username = nullif(%s, ''),
                        resolved_by_full_name = nullif(%s, ''),
                        reason = nullif(%s, ''),
                        raw_payload = raw_payload || %s::jsonb
                    where upper(coalesce(status, 'PENDING')) = 'PENDING'
                      and (
                        approval_key = %s
                        or telegram_chat_id = %s
                        or regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') = %s
                      )
                    """
                ).format(sql.Identifier(schema)),
                (
                    clean_status,
                    str(actor_user_id or ""),
                    str(actor_username or "").lstrip("@"),
                    str(actor_full_name or ""),
                    reason,
                    _json_dump(
                        {
                            "resolved": {
                                "status": clean_status,
                                "reason": reason,
                                "actor_user_id": actor_user_id,
                                "actor_username": actor_username,
                                "actor_full_name": actor_full_name,
                            }
                        }
                    ),
                    lookup,
                    lookup,
                    clean_nik,
                ),
            )
            return cur.rowcount > 0


def fetch_technicians(
    active_only: bool = True,
    *,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    predicates: list[str] = []
    if active_only:
        predicates.append("active is true")
    if not include_archived:
        predicates.append("archived_at is null")
    where_clause = f"where {' and '.join(predicates)}" if predicates else ""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, nik, full_name, normalized_name, telegram_username,
                           telegram_user_id, telegram_chat_id, chat_id, job_id_real,
                           job_tactical, stream, sto, service_area, sub_area, sektor, mitra,
                           unit, craft, vehicle_plate, source_row, source_key, notes,
                           active, archived_at, archived_by, archive_reason,
                           raw, extra_fields
                    from {}.technicians
                    {where_clause}
                    order by full_name
                    """
                ).format(
                    sql.Identifier(schema),
                    where_clause=sql.SQL(where_clause),
                )
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def _attendance_row_to_dict(columns: list[str], row: tuple[Any, ...]) -> dict[str, Any]:
    payload = dict(zip(columns, row))
    if payload.get("input_time") is None and payload.get("input_timestamp") is not None:
        payload["input_time"] = payload["input_timestamp"]
    if not payload.get("evident_file_name") and payload.get("evident_filename"):
        payload["evident_file_name"] = payload["evident_filename"]
    if payload.get("input_time") is not None:
        payload["input_time_text"] = payload["input_time"].strftime("%d/%m/%Y %H:%M:%S")
    else:
        payload["input_time_text"] = ""
    if payload.get("attendance_date") is not None:
        payload["attendance_date_text"] = payload["attendance_date"].strftime("%d/%m/%Y")
    else:
        payload["attendance_date_text"] = ""
    return payload


def fetch_attendance_for_date(target_date: Any) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    target = _date_only(target_date)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, attendance_date, input_time, input_timestamp, technician_id, nik, full_name,
                           normalized_name, keterangan, stream, job_id_real, status_waktu,
                           status_absen, is_late, total_telat, evident_file_name, evident_filename,
                           evident_path, evident_drive_url, telegram_user_id, telegram_username,
                           chat_id, chat_type, source, source_sheet_row, raw_payload
                    from {}.attendance
                    where attendance_date = %s
                    order by input_time desc nulls last, id desc
                    """
                ).format(sql.Identifier(schema)),
                (target,),
            )
            columns = [desc.name for desc in cur.description]
            return [_attendance_row_to_dict(columns, row) for row in cur.fetchall()]


def fetch_attendance_between_dates(start_date: Any, end_date: Any) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    start = _date_only(start_date)
    end = _date_only(end_date)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, attendance_date, input_time, input_timestamp, technician_id, nik, full_name,
                           normalized_name, keterangan, stream, job_id_real, status_waktu,
                           status_absen, is_late, total_telat, evident_file_name, evident_filename,
                           evident_path, evident_drive_url, telegram_user_id, telegram_username,
                           chat_id, chat_type, source, source_sheet_row, raw_payload
                    from {}.attendance
                    where attendance_date between %s and %s
                    order by attendance_date desc, input_time desc nulls last, id desc
                    """
                ).format(sql.Identifier(schema)),
                (start, end),
            )
            columns = [desc.name for desc in cur.description]
            return [_attendance_row_to_dict(columns, row) for row in cur.fetchall()]


def fetch_latest_attendance() -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select distinct on (coalesce(nullif(normalized_name, ''), full_name))
                           id, attendance_date, input_time, input_timestamp, technician_id, nik, full_name,
                           normalized_name, keterangan, stream, job_id_real, status_waktu,
                           status_absen, is_late, total_telat, evident_file_name, evident_filename,
                           evident_path, evident_drive_url, telegram_user_id, telegram_username,
                           chat_id, chat_type, source, source_sheet_row, raw_payload
                    from {}.attendance
                    order by coalesce(nullif(normalized_name, ''), full_name),
                             input_time desc nulls last, id desc
                    """
                ).format(sql.Identifier(schema))
            )
            columns = [desc.name for desc in cur.description]
            return [_attendance_row_to_dict(columns, row) for row in cur.fetchall()]


def fetch_recent_attendance_for_name(full_name: str, limit: int = 7) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    normalized_name = normalize_name(full_name)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, attendance_date, input_time, input_timestamp, technician_id, nik, full_name,
                           normalized_name, keterangan, stream, job_id_real, status_waktu,
                           status_absen, is_late, total_telat, evident_file_name, evident_filename,
                           evident_path, evident_drive_url, telegram_user_id, telegram_username,
                           chat_id, chat_type, source, source_sheet_row, raw_payload
                    from {}.attendance
                    where normalized_name = %s
                    order by input_time desc nulls last, id desc
                    limit %s
                    """
                ).format(sql.Identifier(schema)),
                (normalized_name, max(1, int(limit))),
            )
            columns = [desc.name for desc in cur.description]
            return [_attendance_row_to_dict(columns, row) for row in cur.fetchall()]


def fetch_recent_attendance_for_technician(
    technician_id: int,
    nik: str = "",
    limit: int = 7,
) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    clean_nik = normalize_nik(nik)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, attendance_date, input_time, input_timestamp, technician_id, nik, full_name,
                           normalized_name, keterangan, stream, job_id_real, status_waktu,
                           status_absen, is_late, total_telat, evident_file_name, evident_filename,
                           evident_path, evident_drive_url, telegram_user_id, telegram_username,
                           chat_id, chat_type, source, source_sheet_row, raw_payload
                    from {}.attendance
                    where technician_id = %s
                       or (%s <> '' and regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') = %s)
                    order by input_time desc nulls last, id desc
                    limit %s
                    """
                ).format(sql.Identifier(schema)),
                (int(technician_id), clean_nik, clean_nik, max(1, int(limit))),
            )
            columns = [desc.name for desc in cur.description]
            return [_attendance_row_to_dict(columns, row) for row in cur.fetchall()]


def fetch_active_technicians() -> list[dict[str, Any]]:
    return fetch_technicians(active_only=True)


def fetch_briefing_attendance_for_date(target_date: Any) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []
    target = _parse_local_date(target_date)
    if target is None:
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select b.*, t.nik, t.full_name, t.job_id_real, t.sto, t.service_area,
                           t.telegram_username, t.telegram_chat_id
                    from {}.briefing_attendance b
                    join {}.technicians t on t.id = b.technician_id
                    where b.briefing_date = %s
                    order by t.service_area, t.sto, t.job_id_real, t.full_name
                    """
                ).format(sql.Identifier(schema), sql.Identifier(schema)),
                (target,),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


TECHNICIAN_DEPENDENCY_QUERIES = {
    "absensi": "select count(*) from {schema}.attendance where technician_id = %s",
    "status_tactical": "select count(*) from {schema}.tactical_daily_status where technician_id = %s",
    "alker": "select count(*) from {schema}.technician_assets where technician_id = %s",
    "briefing": "select count(*) from {schema}.briefing_attendance where technician_id = %s",
    "penugasan": (
        "select count(*) from {schema}.work_order_assignments "
        "where main_technician_id = %s or partner_technician_id = %s"
    ),
    "progres_pekerjaan": "select count(*) from {schema}.work_order_updates where technician_id = %s",
    "alias_identitas": (
        "select count(*) from {schema}.technician_identity_aliases "
        "where active_technician_id = %s or legacy_technician_id = %s"
    ),
}


def fetch_technician_dependency_counts(technician_id: int) -> dict[str, int]:
    """Return operational rows that make permanent deletion unsafe."""
    if not is_read_enabled():
        return {}
    schema = _schema_name()
    result: dict[str, int] = {}
    with _connect() as conn:
        with conn.cursor() as cur:
            for label, query in TECHNICIAN_DEPENDENCY_QUERIES.items():
                placeholders = query.count("%s")
                try:
                    cur.execute(
                        sql.SQL(query).format(schema=sql.Identifier(schema)),
                        tuple(int(technician_id) for _ in range(placeholders)),
                    )
                    result[label] = int((cur.fetchone() or [0])[0] or 0)
                except psycopg.errors.UndefinedTable:
                    conn.rollback()
                    result[label] = 0
    return result


def archive_technician(
    technician_id: int,
    *,
    reason: str,
    changed_by: str,
) -> dict[str, Any] | None:
    if not is_write_enabled():
        return None
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise ValueError("Alasan arsip wajib diisi")
    before = get_technician_by_id(technician_id)
    if not before:
        return None
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.technicians
                    set active = false,
                        archived_at = now(),
                        archived_by = nullif(%s, ''),
                        archive_reason = %s,
                        updated_at = now()
                    where id = %s
                    returning *
                    """
                ).format(sql.Identifier(schema)),
                (str(changed_by or ""), clean_reason, int(technician_id)),
            )
            row = cur.fetchone()
            after = dict(zip([desc.name for desc in cur.description], row)) if row else None
            if after:
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.technician_profile_audit (
                            technician_id, changed_by, change_source, before_data, after_data
                        ) values (%s, nullif(%s, ''), 'WEB_ARCHIVE', %s::jsonb, %s::jsonb)
                        """
                    ).format(sql.Identifier(schema)),
                    (int(technician_id), str(changed_by or ""), _json_dump(before), _json_dump(after)),
                )
            return after


def restore_archived_technician(technician_id: int, *, changed_by: str) -> dict[str, Any] | None:
    if not is_write_enabled():
        return None
    before = get_technician_by_id(technician_id)
    if not before:
        return None
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.technicians
                    set archived_at = null, archived_by = null, archive_reason = null,
                        updated_at = now()
                    where id = %s
                    returning *
                    """
                ).format(sql.Identifier(schema)),
                (int(technician_id),),
            )
            row = cur.fetchone()
            after = dict(zip([desc.name for desc in cur.description], row)) if row else None
            if after:
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.technician_profile_audit (
                            technician_id, changed_by, change_source, before_data, after_data
                        ) values (%s, nullif(%s, ''), 'WEB_RESTORE', %s::jsonb, %s::jsonb)
                        """
                    ).format(sql.Identifier(schema)),
                    (int(technician_id), str(changed_by or ""), _json_dump(before), _json_dump(after)),
                )
            return after


def permanently_delete_technician(
    technician_id: int,
    *,
    confirmation: str,
    reason: str,
    changed_by: str,
) -> dict[str, Any]:
    """Delete only an archived technician with no operational dependencies."""
    if not is_write_enabled():
        raise ValueError("Penulisan database tidak aktif")
    technician = get_technician_by_id(technician_id)
    if not technician:
        raise ValueError("Data teknisi tidak ditemukan")
    if not technician.get("archived_at"):
        raise ValueError("Teknisi harus diarsipkan sebelum dapat dihapus permanen")
    expected = normalize_nik(technician.get("nik")) or normalize_name(technician.get("full_name"))
    supplied = normalize_nik(confirmation) if normalize_nik(technician.get("nik")) else normalize_name(confirmation)
    if not expected or supplied != expected:
        raise ValueError("Konfirmasi harus sama dengan NIK atau nama teknisi")
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise ValueError("Alasan hapus permanen wajib diisi")
    dependencies = fetch_technician_dependency_counts(technician_id)
    blockers = {key: value for key, value in dependencies.items() if value > 0}
    if blockers:
        detail = ", ".join(f"{key.replace('_', ' ')} {value}" for key, value in blockers.items())
        raise ValueError(f"Hapus permanen ditolak karena masih ada relasi: {detail}")
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.technician_deletion_audit (
                        deleted_technician_id, nik, full_name, deleted_by, delete_reason, deleted_data
                    ) values (%s, nullif(%s, ''), %s, %s, %s, %s::jsonb)
                    """
                ).format(sql.Identifier(schema)),
                (
                    int(technician_id), str(technician.get("nik") or ""),
                    str(technician.get("full_name") or ""), str(changed_by or "OWNER"),
                    clean_reason, _json_dump(technician),
                ),
            )
            cur.execute(
                sql.SQL("delete from {}.technicians where id = %s").format(sql.Identifier(schema)),
                (int(technician_id),),
            )
    return {"technician": technician, "dependencies": dependencies}


def upsert_briefing_attendance(payload: dict[str, Any]) -> dict[str, Any]:
    if not is_write_enabled():
        raise RuntimeError("DB_WRITE_ENABLED belum aktif")
    target = _parse_local_date(payload.get("briefing_date"))
    technician_id = int(payload.get("technician_id") or 0)
    if target is None or technician_id <= 0:
        raise ValueError("Tanggal briefing dan teknisi wajib diisi")
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.briefing_attendance (
                        briefing_date, technician_id, submitted_at, evidence_file_name,
                        evidence_file_path, evidence_unique_id, evidence_sha256, mime_type,
                        metadata, validation_status, validation_reason, absence_reason,
                        absence_note, source
                    ) values (
                        %s, %s, %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), %s::jsonb, %s, nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), %s
                    )
                    on conflict (briefing_date, technician_id) do update set
                        submitted_at = coalesce(excluded.submitted_at, briefing_attendance.submitted_at),
                        evidence_file_name = coalesce(excluded.evidence_file_name, briefing_attendance.evidence_file_name),
                        evidence_file_path = coalesce(excluded.evidence_file_path, briefing_attendance.evidence_file_path),
                        evidence_unique_id = coalesce(excluded.evidence_unique_id, briefing_attendance.evidence_unique_id),
                        evidence_sha256 = coalesce(excluded.evidence_sha256, briefing_attendance.evidence_sha256),
                        mime_type = coalesce(excluded.mime_type, briefing_attendance.mime_type),
                        metadata = case when excluded.metadata = '{{}}'::jsonb then briefing_attendance.metadata else excluded.metadata end,
                        validation_status = excluded.validation_status,
                        validation_reason = excluded.validation_reason,
                        absence_reason = excluded.absence_reason,
                        absence_note = excluded.absence_note,
                        source = excluded.source,
                        updated_at = now()
                    returning *
                    """
                ).format(sql.Identifier(schema)),
                (
                    target,
                    technician_id,
                    payload.get("submitted_at"),
                    str(payload.get("evidence_file_name") or ""),
                    str(payload.get("evidence_file_path") or ""),
                    str(payload.get("evidence_unique_id") or ""),
                    str(payload.get("evidence_sha256") or ""),
                    str(payload.get("mime_type") or ""),
                    _json_dump(payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}),
                    str(payload.get("validation_status") or "NOT_SUBMITTED").strip().upper(),
                    str(payload.get("validation_reason") or ""),
                    str(payload.get("absence_reason") or ""),
                    str(payload.get("absence_note") or ""),
                    str(payload.get("source") or "BOT"),
                ),
            )
            row = cur.fetchone()
            return dict(zip([desc.name for desc in cur.description], row))


def briefing_evidence_exists(evidence_sha256: str = "", evidence_unique_id: str = "") -> bool:
    if not is_read_enabled():
        return False
    sha_value = str(evidence_sha256 or "").strip()
    unique_value = str(evidence_unique_id or "").strip()
    if not sha_value and not unique_value:
        return False
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select exists (
                        select 1 from {}.briefing_attendance
                        where (%s <> '' and evidence_sha256 = %s)
                           or (%s <> '' and evidence_unique_id = %s)
                    )
                    """
                ).format(sql.Identifier(schema)),
                (sha_value, sha_value, unique_value, unique_value),
            )
            return bool(cur.fetchone()[0])


def get_technician_by_name(full_name: str) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None

    schema = _schema_name()
    normalized_name = normalize_name(full_name)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, nik, full_name, normalized_name, telegram_username,
                           telegram_user_id, telegram_chat_id, chat_id, job_id_real,
                           job_tactical, stream, sto, service_area, sub_area, sektor, mitra,
                           unit, craft, vehicle_plate, source_row, source_key, notes,
                           active, raw, extra_fields
                    from {}.technicians
                    where normalized_name = %s
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (normalized_name,),
            )
            row = cur.fetchone()
            if not row:
                return None
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, row))


def get_technician_by_telegram_identity(chat_id: str = "", username: str = "") -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    normalized_chat_id = str(chat_id or "").strip()
    normalized_username = str(username or "").strip().lstrip("@").lower()
    if not normalized_chat_id and not normalized_username:
        return []

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, nik, full_name, normalized_name, telegram_username,
                           telegram_user_id, telegram_chat_id, chat_id, job_id_real,
                           job_tactical, stream, sto, service_area, sub_area, sektor, mitra,
                           unit, craft, vehicle_plate, source_row, source_key, notes,
                           active, raw, extra_fields
                    from {}.technicians
                    where active is true
                      and (
                        (%s <> '' and (telegram_chat_id = %s or telegram_user_id = %s or chat_id = %s))
                        or
                        (%s <> '' and lower(regexp_replace(coalesce(telegram_username, ''), '^@', '')) = %s)
                      )
                    order by full_name
                    """
                ).format(sql.Identifier(schema)),
                (
                    normalized_chat_id,
                    normalized_chat_id,
                    normalized_chat_id,
                    normalized_chat_id,
                    normalized_username,
                    normalized_username,
                ),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def upsert_technician(payload: dict[str, Any]) -> int | None:
    if not is_write_enabled():
        return None

    full_name = str(payload.get("full_name") or payload.get("nama_teknisi") or payload.get("nama teknisi") or "").strip()
    if not full_name:
        raise ValueError("full_name teknisi wajib diisi")

    normalized_name = normalize_name(payload.get("normalized_name") or full_name)
    schema = _schema_name()
    nik = str(payload.get("nik") or "").strip()
    telegram_username = str(payload.get("telegram_username") or payload.get("username") or "").strip().lstrip("@")
    telegram_chat_id = str(payload.get("telegram_chat_id") or payload.get("telegram_user_id") or payload.get("chat_id") or "").strip()
    raw_payload = payload.get("raw") if isinstance(payload.get("raw"), dict) else payload
    active = bool(payload.get("active", True))
    source_key = str(payload.get("source_key") or "").strip()
    source_row = _int_or_none(payload.get("source_row"))
    clean_nik = normalize_nik(nik)

    with _connect() as conn:
        with conn.cursor() as cur:
            technician_id: int | None = None
            if clean_nik:
                cur.execute(
                    sql.SQL(
                        "select id from {}.technicians "
                        "where regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') = %s "
                        "order by active desc, id limit 1"
                    ).format(sql.Identifier(schema)),
                    (clean_nik,),
                )
                row = cur.fetchone()
                technician_id = int(row[0]) if row else None
            if technician_id is None and source_key:
                cur.execute(
                    sql.SQL("select id from {}.technicians where source_key = %s limit 1").format(
                        sql.Identifier(schema)
                    ),
                    (source_key,),
                )
                row = cur.fetchone()
                technician_id = int(row[0]) if row else None
            if technician_id is None:
                cur.execute(
                    sql.SQL(
                        """
                        select id
                        from {}.technicians
                        where normalized_name = %s
                          and (
                            %s = ''
                            or lower(regexp_replace(coalesce(telegram_username, ''), '^@', '')) = lower(%s)
                          )
                        order by active desc, id
                        limit 1
                        """
                    ).format(sql.Identifier(schema)),
                    (normalized_name, telegram_username, telegram_username),
                )
                row = cur.fetchone()
                technician_id = int(row[0]) if row else None

            values = (
                nik,
                full_name,
                normalized_name,
                telegram_username,
                telegram_chat_id,
                telegram_chat_id,
                telegram_chat_id,
                str(payload.get("job_id_real") or payload.get("real_job") or payload.get("job id real") or "").strip(),
                str(payload.get("job_tactical") or payload.get("job tactical") or "").strip(),
                str(payload.get("stream") or "").strip(),
                str(payload.get("sto") or "").strip(),
                str(payload.get("service_area") or payload.get("service area") or "").strip(),
                str(payload.get("sub_area") or payload.get("sub area") or "").strip(),
                str(payload.get("sektor") or "").strip(),
                str(payload.get("mitra") or "").strip(),
                str(payload.get("unit") or "").strip(),
                str(payload.get("craft") or "").strip(),
                str(payload.get("vehicle_plate") or payload.get("plat") or "").strip(),
                source_row,
                source_key,
                str(payload.get("notes") or "").strip(),
                active,
                str(payload.get("source") or "upsert").strip() or "upsert",
                _json_dump(raw_payload),
                _json_dump(payload.get("extra_fields") if isinstance(payload.get("extra_fields"), dict) else {}),
            )
            if technician_id is not None:
                cur.execute(
                    sql.SQL(
                        """
                        update {}.technicians set
                            nik = coalesce(nullif(%s, ''), nik),
                            full_name = %s,
                            normalized_name = %s,
                            telegram_username = coalesce(nullif(%s, ''), telegram_username),
                            telegram_user_id = coalesce(nullif(%s, ''), telegram_user_id),
                            telegram_chat_id = coalesce(nullif(%s, ''), telegram_chat_id),
                            chat_id = coalesce(nullif(%s, ''), chat_id),
                            job_id_real = coalesce(nullif(%s, ''), job_id_real),
                            job_tactical = coalesce(nullif(%s, ''), job_tactical),
                            stream = coalesce(nullif(%s, ''), stream),
                            sto = coalesce(nullif(%s, ''), sto),
                            service_area = coalesce(nullif(%s, ''), service_area),
                            sub_area = coalesce(nullif(%s, ''), sub_area),
                            sektor = coalesce(nullif(%s, ''), sektor),
                            mitra = coalesce(nullif(%s, ''), mitra),
                            unit = coalesce(nullif(%s, ''), unit),
                            craft = coalesce(nullif(%s, ''), craft),
                            vehicle_plate = coalesce(nullif(%s, ''), vehicle_plate),
                            source_row = coalesce(%s, source_row),
                            source_key = coalesce(nullif(%s, ''), source_key),
                            notes = coalesce(nullif(%s, ''), notes),
                            active = %s,
                            source = %s,
                            raw = raw || %s::jsonb,
                            extra_fields = extra_fields || %s::jsonb,
                            updated_at = now()
                        where id = %s
                        returning id
                        """
                    ).format(sql.Identifier(schema)),
                    (*values, technician_id),
                )
                row = cur.fetchone()
                return int(row[0]) if row else technician_id

            cur.execute(
                sql.SQL(
                    """
                    insert into {}.technicians (
                        nik, full_name, normalized_name, telegram_username, telegram_user_id,
                        telegram_chat_id, chat_id, job_id_real, job_tactical, stream, sto,
                        service_area, sub_area, sektor, mitra, unit, craft, vehicle_plate,
                        source_row, source_key, notes, active, source, raw, extra_fields
                    )
                    values (
                        nullif(%s, ''), %s, %s, nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), %s, nullif(%s, ''), nullif(%s, ''), %s, %s,
                        %s::jsonb, %s::jsonb
                    )
                    returning id
                    """
                ).format(sql.Identifier(schema)),
                values,
            )
            row = cur.fetchone()
            return int(row[0]) if row else None


def get_technician_by_id(technician_id: int) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select * from {}.technicians where id = %s limit 1").format(
                    sql.Identifier(schema)
                ),
                (int(technician_id),),
            )
            row = cur.fetchone()
            if not row:
                return None
            return dict(zip([desc.name for desc in cur.description], row))


def replace_technician_assets(
    technician_id: int,
    assets: dict[str, Any],
    *,
    source: str = "DATA",
) -> int:
    if not is_write_enabled():
        return 0
    schema = _schema_name()
    saved = 0
    with _connect() as conn:
        with conn.cursor() as cur:
            for asset_name, asset_value in assets.items():
                name = str(asset_name or "").strip()
                if not name:
                    continue
                asset_key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
                value = str(asset_value or "").strip()
                status = value.upper() if value.upper() in {"ADA", "TIDAK ADA", "RUSAK", "HILANG"} else ""
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.technician_assets (
                            technician_id, asset_key, asset_name, asset_value, asset_status, source, raw
                        )
                        values (%s, %s, %s, nullif(%s, ''), nullif(%s, ''), %s, %s::jsonb)
                        on conflict (technician_id, asset_key)
                        do update set
                            asset_name = excluded.asset_name,
                            asset_value = excluded.asset_value,
                            asset_status = excluded.asset_status,
                            source = excluded.source,
                            raw = excluded.raw,
                            updated_at = now()
                        """
                    ).format(sql.Identifier(schema)),
                    (
                        int(technician_id),
                        asset_key,
                        name,
                        value,
                        status,
                        str(source or "DATA"),
                        _json_dump({"value": value}),
                    ),
                )
                saved += 1
    return saved


def fetch_technician_assets(technician_id: int) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, technician_id, asset_key, asset_name, asset_value,
                           asset_status, source, updated_at
                    from {}.technician_assets
                    where technician_id = %s
                    order by asset_name
                    """
                ).format(sql.Identifier(schema)),
                (int(technician_id),),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


TECHNICIAN_IDENTITY_MERGE_FIELDS = (
    "telegram_username",
    "telegram_user_id",
    "telegram_chat_id",
    "chat_id",
    "job_id_real",
    "job_tactical",
    "stream",
    "sto",
    "service_area",
    "sub_area",
    "sektor",
    "mitra",
    "unit",
    "craft",
    "vehicle_plate",
    "notes",
)

TECHNICIAN_IDENTITY_PROTECTED_RAW_KEYS = {
    "no", "nama", "nama teknisi", "nik", "username", "telegram username",
    "chat id", "telegram user id", "job id real", "real job", "job tactical",
    "job id tactical", "stream", "sto", "sub area", "service area", "sektor",
    "mitra", "unit", "craft", "plat kbm", "catatan",
}


def _normalized_raw_key(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("_", " ").strip().lower())


def _has_profile_value(value: Any) -> bool:
    return bool(str(value or "").strip())


def build_technician_identity_merge_preview(
    active: dict[str, Any],
    legacy: dict[str, Any],
    active_assets: list[dict[str, Any]],
    legacy_assets: list[dict[str, Any]],
) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    for field in TECHNICIAN_IDENTITY_MERGE_FIELDS:
        active_value = active.get(field)
        legacy_value = legacy.get(field)
        if not _has_profile_value(active_value) and _has_profile_value(legacy_value):
            action = "COPY"
        elif _has_profile_value(active_value) and _has_profile_value(legacy_value) and str(active_value).strip() != str(legacy_value).strip():
            action = "KEEP_ACTIVE_CONFLICT"
        else:
            action = "KEEP_ACTIVE"
        fields.append({"field": field, "active": active_value, "legacy": legacy_value, "action": action})

    active_asset_by_key = {str(row.get("asset_key") or ""): row for row in active_assets}
    assets: list[dict[str, Any]] = []
    for legacy_asset in legacy_assets:
        key = str(legacy_asset.get("asset_key") or "")
        active_asset = active_asset_by_key.get(key, {})
        active_value = active_asset.get("asset_value")
        legacy_value = legacy_asset.get("asset_value")
        if not active_asset or (not _has_profile_value(active_value) and _has_profile_value(legacy_value)):
            action = "COPY"
        elif _has_profile_value(active_value) and _has_profile_value(legacy_value) and str(active_value).strip() != str(legacy_value).strip():
            action = "KEEP_ACTIVE_CONFLICT"
        else:
            action = "KEEP_ACTIVE"
        assets.append({
            "asset_key": key,
            "asset_name": legacy_asset.get("asset_name"),
            "active": active_value,
            "legacy": legacy_value,
            "action": action,
        })

    active_raw = active.get("raw") if isinstance(active.get("raw"), dict) else {}
    legacy_raw = legacy.get("raw") if isinstance(legacy.get("raw"), dict) else {}
    data_fields: list[dict[str, Any]] = []
    for key, legacy_value in legacy_raw.items():
        if (
            str(key).startswith("_")
            or _normalized_raw_key(key) in TECHNICIAN_IDENTITY_PROTECTED_RAW_KEYS
            or _normalized_raw_key(key) in {"last attendance", "telegram contact"}
            or not _has_profile_value(legacy_value)
        ):
            continue
        active_value = active_raw.get(key)
        if key not in active_raw or (not _has_profile_value(active_value) and _has_profile_value(legacy_value)):
            action = "COPY"
        elif _has_profile_value(active_value) and _has_profile_value(legacy_value) and active_value != legacy_value:
            action = "KEEP_ACTIVE_CONFLICT"
        else:
            action = "KEEP_ACTIVE"
        data_fields.append({"field": key, "active": active_value, "legacy": legacy_value, "action": action})
    return {
        "active_technician_id": active.get("id"),
        "legacy_technician_id": legacy.get("id"),
        "active_nik": active.get("nik"),
        "legacy_nik": legacy.get("nik"),
        "fields": fields,
        "assets": assets,
        "data_fields": data_fields,
    }


def fetch_technician_identity_merge_candidates(active_technician_id: int) -> list[dict[str, Any]]:
    active = get_technician_by_id(active_technician_id)
    if not active or not active.get("normalized_name"):
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select * from {}.technicians
                    where id <> %s and normalized_name = %s
                      and coalesce(nik, '') <> coalesce(%s, '')
                    order by active desc, updated_at desc, id desc
                    """
                ).format(sql.Identifier(schema)),
                (int(active_technician_id), active.get("normalized_name"), active.get("nik")),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def preview_technician_identity_merge(active_technician_id: int, legacy_technician_id: int) -> dict[str, Any]:
    active = get_technician_by_id(active_technician_id)
    legacy = get_technician_by_id(legacy_technician_id)
    if not active or not legacy:
        raise ValueError("Master teknisi aktif atau NIK lama tidak ditemukan")
    if int(active_technician_id) == int(legacy_technician_id):
        raise ValueError("Master aktif dan NIK lama harus berbeda")
    if active.get("normalized_name") != legacy.get("normalized_name"):
        raise ValueError("Nama teknisi berbeda; tautan identitas dibatalkan")
    return build_technician_identity_merge_preview(
        active,
        legacy,
        fetch_technician_assets(active_technician_id),
        fetch_technician_assets(legacy_technician_id),
    )


def merge_technician_identity(
    active_technician_id: int,
    legacy_technician_id: int,
    *,
    changed_by: str = "",
) -> dict[str, Any]:
    if not is_write_enabled():
        raise RuntimeError("DB_WRITE_ENABLED belum aktif")
    preview = preview_technician_identity_merge(active_technician_id, legacy_technician_id)
    copied_fields = [row["field"] for row in preview["fields"] if row["action"] == "COPY"]
    copied_assets = [row["asset_key"] for row in preview["assets"] if row["action"] == "COPY"]
    copied_data_fields = [row["field"] for row in preview["data_fields"] if row["action"] == "COPY"]
    conflicts = [
        row for row in preview["fields"] + preview["assets"] + preview["data_fields"]
        if row["action"] == "KEEP_ACTIVE_CONFLICT"
    ]
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select * from {}.technicians where id in (%s, %s) for update").format(sql.Identifier(schema)),
                (int(active_technician_id), int(legacy_technician_id)),
            )
            locked_rows = cur.fetchall()
            columns = [desc.name for desc in cur.description]
            locked = {int(row[0]): dict(zip(columns, row)) for row in locked_rows}
            active = locked.get(int(active_technician_id))
            legacy = locked.get(int(legacy_technician_id))
            if not active or not legacy or active.get("normalized_name") != legacy.get("normalized_name"):
                raise ValueError("Identitas teknisi berubah saat diproses; silakan periksa ulang")

            if copied_fields:
                assignments = [
                    sql.SQL("{} = coalesce(nullif(btrim(coalesce({}, '')), ''), nullif(%s, ''))").format(
                        sql.Identifier(field), sql.Identifier(field)
                    )
                    for field in copied_fields
                ]
                params = [str(legacy.get(field) or "").strip() for field in copied_fields]
                params.append(int(active_technician_id))
                cur.execute(
                    sql.SQL("update {}.technicians set ").format(sql.Identifier(schema))
                    + sql.SQL(", ").join(assignments)
                    + sql.SQL(", updated_at = now() where id = %s"),
                    params,
                )

            for asset_key in copied_assets:
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.technician_assets (
                            technician_id, asset_key, asset_name, asset_value, asset_status, source, raw
                        )
                        select %s, asset_key, asset_name, asset_value, asset_status,
                               'IDENTITY_MERGE', raw || %s::jsonb
                        from {}.technician_assets
                        where technician_id = %s and asset_key = %s
                        on conflict (technician_id, asset_key) do update set
                            asset_name = excluded.asset_name,
                            asset_value = excluded.asset_value,
                            asset_status = excluded.asset_status,
                            source = excluded.source,
                            raw = excluded.raw,
                            updated_at = now()
                        where nullif(btrim(coalesce(technician_assets.asset_value, '')), '') is null
                        """
                    ).format(sql.Identifier(schema), sql.Identifier(schema)),
                    (
                        int(active_technician_id),
                        _json_dump({"legacy_technician_id": int(legacy_technician_id), "legacy_nik": legacy.get("nik")}),
                        int(legacy_technician_id),
                        asset_key,
                    ),
                )

            if copied_data_fields:
                raw_patch = {
                    key: (legacy.get("raw") if isinstance(legacy.get("raw"), dict) else {}).get(key)
                    for key in copied_data_fields
                }
                active_columns = active.get("raw", {}).get("_source_columns", []) if isinstance(active.get("raw"), dict) else []
                legacy_columns = legacy.get("raw", {}).get("_source_columns", []) if isinstance(legacy.get("raw"), dict) else []
                if isinstance(active_columns, list) or isinstance(legacy_columns, list):
                    raw_patch["_source_columns"] = list(dict.fromkeys(
                        [str(item) for item in (active_columns if isinstance(active_columns, list) else [])]
                        + [str(item) for item in (legacy_columns if isinstance(legacy_columns, list) else []) if _normalized_raw_key(item) not in TECHNICIAN_IDENTITY_PROTECTED_RAW_KEYS]
                    ))
                cur.execute(
                    sql.SQL(
                        "update {}.technicians set raw = %s::jsonb || coalesce(raw, '{{}}'::jsonb), updated_at = now() where id = %s"
                    ).format(sql.Identifier(schema)),
                    (_json_dump(raw_patch), int(active_technician_id)),
                )

            result = {
                "rule": "FILL_EMPTY_PRESERVE_ACTIVE",
                "active_technician_id": int(active_technician_id),
                "legacy_technician_id": int(legacy_technician_id),
                "active_nik": active.get("nik"),
                "legacy_nik": legacy.get("nik"),
                "copied_fields": copied_fields,
                "copied_assets": copied_assets,
                "copied_data_fields": copied_data_fields,
                "conflicts_preserved": conflicts,
            }
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.technician_identity_aliases (
                        active_technician_id, legacy_technician_id, legacy_nik, merged_by, merge_result
                    ) values (%s, %s, nullif(%s, ''), nullif(%s, ''), %s::jsonb)
                    on conflict (legacy_technician_id) do update set
                        active_technician_id = excluded.active_technician_id,
                        legacy_nik = excluded.legacy_nik,
                        merged_by = excluded.merged_by,
                        merge_result = excluded.merge_result,
                        created_at = now()
                    """
                ).format(sql.Identifier(schema)),
                (int(active_technician_id), int(legacy_technician_id), legacy.get("nik"), changed_by, _json_dump(result)),
            )
            cur.execute(
                sql.SQL(
                    """
                    update {}.technicians
                    set active = false,
                        extra_fields = coalesce(extra_fields, '{{}}'::jsonb) || %s::jsonb,
                        updated_at = now()
                    where id = %s
                    """
                ).format(sql.Identifier(schema)),
                (_json_dump({"identity_status": "LEGACY_NIK", "active_technician_id": int(active_technician_id)}), int(legacy_technician_id)),
            )
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.technician_profile_audit (
                        technician_id, changed_by, change_source, before_data, after_data
                    ) values (%s, nullif(%s, ''), 'IDENTITY_MERGE', %s::jsonb, %s::jsonb)
                    """
                ).format(sql.Identifier(schema)),
                (int(active_technician_id), changed_by, _json_dump(active), _json_dump(result)),
            )
            return result


def update_technician_profile(
    technician_id: int,
    payload: dict[str, Any],
    *,
    changed_by: str = "",
) -> dict[str, Any] | None:
    if not is_write_enabled():
        return None
    before = get_technician_by_id(technician_id)
    if not before:
        return None

    allowed = {
        "nik",
        "full_name",
        "telegram_username",
        "telegram_chat_id",
        "job_id_real",
        "job_tactical",
        "stream",
        "sto",
        "service_area",
        "sub_area",
        "sektor",
        "mitra",
        "unit",
        "craft",
        "vehicle_plate",
        "notes",
        "active",
    }
    clean: dict[str, Any] = {}
    for key in allowed:
        if key not in payload:
            continue
        clean[key] = payload[key] if key == "active" else str(payload[key] or "").strip()
    if "full_name" in clean and not clean["full_name"]:
        raise ValueError("Nama teknisi wajib diisi")
    if "full_name" in clean:
        clean["normalized_name"] = normalize_name(clean["full_name"])

    schema = _schema_name()
    assignments: list[sql.SQL] = []
    params: list[Any] = []
    for key, value in clean.items():
        assignments.append(sql.SQL("{} = %s").format(sql.Identifier(key)))
        params.append(value)
    if not assignments:
        return before
    assignments.append(sql.SQL("updated_at = now()"))
    params.append(int(technician_id))
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("update {}.technicians set ").format(sql.Identifier(schema))
                + sql.SQL(", ").join(assignments)
                + sql.SQL(" where id = %s returning *"),
                params,
            )
            row = cur.fetchone()
            after = dict(zip([desc.name for desc in cur.description], row)) if row else None
            if after:
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.technician_profile_audit (
                            technician_id, changed_by, change_source, before_data, after_data
                        )
                        values (%s, nullif(%s, ''), 'WEB', %s::jsonb, %s::jsonb)
                        """
                    ).format(sql.Identifier(schema)),
                    (
                        int(technician_id),
                        str(changed_by or ""),
                        _json_dump(before),
                        _json_dump(after),
                    ),
                )
            return after


TACTICAL_UNSUBMITTED_CODES = {
    "",
    "-",
    "X",
    "❌",
    "BELUM",
    "BELUM ABSEN",
    "BELUM ADA STATUS",
    "TIDAK ABSEN",
    "ABSENT",
}
TACTICAL_WORKING_CODES = {"MASUK", "HADIR"}
TACTICAL_KNOWN_STATUS_CODES = {"MASUK", "LIBUR", "CUTI", "IZIN", "SAKIT"}


def normalize_tactical_attendance_code(value: Any) -> str:
    return " ".join(str(value or "").strip().upper().split())


def tactical_status_is_submitted(value: Any) -> bool:
    return normalize_tactical_attendance_code(value) not in TACTICAL_UNSUBMITTED_CODES


def tactical_status_is_present(value: Any) -> bool:
    return normalize_tactical_attendance_code(value) in TACTICAL_WORKING_CODES


def tactical_status_category(value: Any) -> str:
    code = normalize_tactical_attendance_code(value)
    if code in TACTICAL_UNSUBMITTED_CODES:
        return "BELUM ADA STATUS"
    if code in TACTICAL_KNOWN_STATUS_CODES:
        return code
    return "STATUS LAINNYA"


def tactical_row_is_submitted(row: dict[str, Any] | None, target_date: Any = None) -> bool:
    """Return True only when a Tactical status has row-level evidence for the date.

    Tactical exports can contain a default ``LIBUR`` value even though the row
    has never been synchronized.  Working statuses may be proven by either the
    presence timestamp or the row sync timestamp.  Non-working statuses must
    have their own sync timestamp; a fresh timestamp from another row is never
    accepted.
    """
    if not row:
        return False
    code = normalize_tactical_attendance_code(row.get("attendance_code") or row.get("absen"))
    if code in TACTICAL_UNSUBMITTED_CODES:
        return False

    try:
        expected_date = _date_only(target_date or row.get("status_date"))
    except (TypeError, ValueError):
        return False

    presence_at = row.get("presence_at") or row.get("presence at")
    last_sync_at = row.get("last_sync_at") or row.get("last sync at")
    if not isinstance(presence_at, (date, datetime)):
        presence_at = _parse_local_datetime(presence_at)
    if not isinstance(last_sync_at, (date, datetime)):
        last_sync_at = _parse_local_datetime(last_sync_at)

    evidence_at = presence_at or last_sync_at if code in TACTICAL_WORKING_CODES else last_sync_at
    return bool(evidence_at and _date_only(evidence_at) == expected_date)


def tactical_row_status_category(row: dict[str, Any] | None, target_date: Any = None) -> str:
    if not tactical_row_is_submitted(row, target_date):
        return "BELUM ADA STATUS"
    return tactical_status_category((row or {}).get("attendance_code") or (row or {}).get("absen"))


def upsert_tactical_daily_status(payload: dict[str, Any]) -> int | None:
    if not is_write_enabled():
        return None
    nik = str(payload.get("nik") or payload.get("NIK") or "").strip()
    clean_nik = normalize_nik(nik)
    if not clean_nik:
        raise ValueError("NIK Tactical wajib berupa angka")
    status_date = _date_only(
        payload.get("status_date")
        or payload.get("presence_at")
        or payload.get("last_sync_at")
        or datetime.now()
    )
    attendance_code = normalize_tactical_attendance_code(
        payload.get("attendance_code") or payload.get("absen")
    )
    # `is_present` means physically working. LIBUR/CUTI/IZIN/SAKIT are valid
    # attendance submissions, but must never be stored as physical presence.
    is_present = tactical_status_is_present(attendance_code)
    technician = get_technician_by_nik(clean_nik)
    technician_id = technician.get("id") if technician else None
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.tactical_daily_status (
                        status_date, technician_id, nik, full_name, reg, witel, service_area,
                        sektor, sto, new_tactical, unit, craft, attendance_code, is_present,
                        presence_at, last_sync_at, source, raw
                    )
                    values (
                        %s, %s, %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), %s, %s, %s,
                        %s, %s::jsonb
                    )
                    on conflict (status_date, nik)
                    do update set
                        technician_id = coalesce(excluded.technician_id, tactical_daily_status.technician_id),
                        full_name = coalesce(excluded.full_name, tactical_daily_status.full_name),
                        reg = coalesce(excluded.reg, tactical_daily_status.reg),
                        witel = coalesce(excluded.witel, tactical_daily_status.witel),
                        service_area = coalesce(excluded.service_area, tactical_daily_status.service_area),
                        sektor = coalesce(excluded.sektor, tactical_daily_status.sektor),
                        sto = coalesce(excluded.sto, tactical_daily_status.sto),
                        new_tactical = coalesce(excluded.new_tactical, tactical_daily_status.new_tactical),
                        unit = coalesce(excluded.unit, tactical_daily_status.unit),
                        craft = coalesce(excluded.craft, tactical_daily_status.craft),
                        attendance_code = excluded.attendance_code,
                        is_present = excluded.is_present,
                        presence_at = coalesce(excluded.presence_at, tactical_daily_status.presence_at),
                        last_sync_at = coalesce(excluded.last_sync_at, tactical_daily_status.last_sync_at),
                        source = excluded.source,
                        raw = excluded.raw,
                        updated_at = now()
                    returning id
                    """
                ).format(sql.Identifier(schema)),
                (
                    status_date,
                    technician_id,
                    clean_nik,
                    str(payload.get("full_name") or payload.get("nama_teknisi") or payload.get("nama teknisi") or ""),
                    str(payload.get("reg") or ""),
                    str(payload.get("witel") or ""),
                    str(payload.get("service_area") or payload.get("service area") or ""),
                    str(payload.get("sektor") or ""),
                    str(payload.get("sto") or ""),
                    str(payload.get("new_tactical") or payload.get("new tactical") or ""),
                    str(payload.get("unit") or ""),
                    str(payload.get("craft") or ""),
                    attendance_code,
                    is_present,
                    _parse_local_datetime(payload.get("presence_at") or payload.get("presence at")),
                    _parse_local_datetime(payload.get("last_sync_at") or payload.get("last sync at")),
                    str(payload.get("source") or "TACTICAL"),
                    _json_dump(payload),
                ),
            )
            row = cur.fetchone()
            return int(row[0]) if row else None


def upsert_tactical_daily_status_rows(payloads: list[dict[str, Any]]) -> int:
    if not is_write_enabled() or not payloads:
        return 0
    prepared: list[dict[str, Any]] = []
    for payload in payloads:
        clean_nik = normalize_nik(payload.get("nik") or payload.get("NIK"))
        if not clean_nik:
            continue
        attendance_code = normalize_tactical_attendance_code(
            payload.get("attendance_code") or payload.get("absen")
        )
        is_present = tactical_status_is_present(attendance_code)
        prepared.append(
            {
                **payload,
                "nik": clean_nik,
                "status_date": _date_only(
                    payload.get("status_date")
                    or payload.get("presence_at")
                    or payload.get("last_sync_at")
                    or datetime.now()
                ),
                "attendance_code": attendance_code,
                "is_present": is_present,
            }
        )
    if not prepared:
        return 0

    schema = _schema_name()
    nik_values = list({item["nik"] for item in prepared})
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') as clean_nik
                    from {}.technicians
                    where regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') = any(%s)
                    """
                ).format(sql.Identifier(schema)),
                (nik_values,),
            )
            technician_ids = {row[1]: row[0] for row in cur.fetchall()}
            statement = sql.SQL(
                """
                insert into {}.tactical_daily_status (
                    status_date, technician_id, nik, full_name, reg, witel, service_area,
                    sektor, sto, new_tactical, unit, craft, attendance_code, is_present,
                    presence_at, last_sync_at, source, raw
                )
                values (
                    %s, %s, %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                    nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                    nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), %s, %s, %s,
                    %s, %s::jsonb
                )
                on conflict (status_date, nik)
                do update set
                    technician_id = coalesce(excluded.technician_id, tactical_daily_status.technician_id),
                    full_name = coalesce(excluded.full_name, tactical_daily_status.full_name),
                    reg = coalesce(excluded.reg, tactical_daily_status.reg),
                    witel = coalesce(excluded.witel, tactical_daily_status.witel),
                    service_area = coalesce(excluded.service_area, tactical_daily_status.service_area),
                    sektor = coalesce(excluded.sektor, tactical_daily_status.sektor),
                    sto = coalesce(excluded.sto, tactical_daily_status.sto),
                    new_tactical = coalesce(excluded.new_tactical, tactical_daily_status.new_tactical),
                    unit = coalesce(excluded.unit, tactical_daily_status.unit),
                    craft = coalesce(excluded.craft, tactical_daily_status.craft),
                    attendance_code = excluded.attendance_code,
                    is_present = excluded.is_present,
                    presence_at = coalesce(excluded.presence_at, tactical_daily_status.presence_at),
                    last_sync_at = coalesce(excluded.last_sync_at, tactical_daily_status.last_sync_at),
                    source = excluded.source,
                    raw = excluded.raw,
                    updated_at = now()
                """
            ).format(sql.Identifier(schema))
            rows = [
                (
                    item["status_date"],
                    technician_ids.get(item["nik"]),
                    item["nik"],
                    str(item.get("full_name") or ""),
                    str(item.get("reg") or ""),
                    str(item.get("witel") or ""),
                    str(item.get("service_area") or ""),
                    str(item.get("sektor") or ""),
                    str(item.get("sto") or ""),
                    str(item.get("new_tactical") or ""),
                    str(item.get("unit") or ""),
                    str(item.get("craft") or ""),
                    item["attendance_code"],
                    item["is_present"],
                    item.get("presence_at"),
                    item.get("last_sync_at"),
                    str(item.get("source") or "TACTICAL"),
                    _json_dump(item.get("raw") or item),
                )
                for item in prepared
            ]
            cur.executemany(statement, rows)
    return len(prepared)


def fetch_tactical_status_for_date(target_date: Any) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.tactical_daily_status
                    where status_date = %s
                    order by full_name, nik
                    """
                ).format(sql.Identifier(schema)),
                (_date_only(target_date),),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def fetch_tactical_status_between_dates(start_date: Any, end_date: Any) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.tactical_daily_status
                    where status_date between %s and %s
                    order by status_date, full_name, nik
                    """
                ).format(sql.Identifier(schema)),
                (_date_only(start_date), _date_only(end_date)),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def fetch_latest_tactical_status() -> tuple[Any, list[dict[str, Any]]]:
    """Return the newest Tactical snapshot date and all rows in that snapshot."""
    if not is_read_enabled():
        return None, []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select max(status_date) from {}.tactical_daily_status").format(
                    sql.Identifier(schema)
                )
            )
            row = cur.fetchone()
            latest_date = row[0] if row else None
            if latest_date is None:
                return None, []
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.tactical_daily_status
                    where status_date = %s
                    order by full_name, nik
                    """
                ).format(sql.Identifier(schema)),
                (latest_date,),
            )
            columns = [desc.name for desc in cur.description]
            return latest_date, [dict(zip(columns, item)) for item in cur.fetchall()]


def upsert_tactical_monthly_presence_rows(
    payloads: list[dict[str, Any]],
    *,
    batch: dict[str, Any],
) -> dict[str, Any]:
    if not is_write_enabled() or not payloads:
        return {"batch_id": None, "imported": 0, "status": "DISABLED"}
    schema = _schema_name()
    nik_values = sorted(
        {
            normalize_nik(item.get("nik"))
            for item in payloads
            if normalize_nik(item.get("nik"))
        }
    )
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') as clean_nik,
                           service_area, sto, job_id_real, mitra, active
                    from {}.technicians
                    where regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') = any(%s)
                    """
                ).format(sql.Identifier(schema)),
                (nik_values,),
            )
            technician_profiles = {
                row[1]: {
                    "id": row[0],
                    "service_area_db": row[2],
                    "sto_db": row[3],
                    "real_job_db": row[4],
                    "mitra_db": row[5],
                    "master_active": row[6],
                }
                for row in cur.fetchall()
            }
            import_status = str(batch.get("import_status") or "VALID")
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.tactical_monthly_import_batches (
                        period_start, source_file, source_sha256, source_url, filters,
                        technician_count, status_cell_count, known_status_count,
                        unknown_status_count, unknown_codes, import_status, message,
                        imported_by, finished_at
                    ) values (
                        %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), %s::jsonb,
                        %s, %s, %s, %s, %s, %s, nullif(%s, ''), nullif(%s, ''), now()
                    ) returning id
                    """
                ).format(sql.Identifier(schema)),
                (
                    _date_only(batch.get("period_start")),
                    str(batch.get("source_file") or ""),
                    str(batch.get("source_sha256") or ""),
                    str(batch.get("source_url") or ""),
                    _json_dump(batch.get("filters") or {}),
                    int(batch.get("technician_count") or 0),
                    int(batch.get("status_cell_count") or len(payloads)),
                    int(batch.get("known_status_count") or 0),
                    int(batch.get("unknown_status_count") or 0),
                    list(batch.get("unknown_codes") or []),
                    import_status,
                    str(batch.get("message") or ""),
                    str(batch.get("imported_by") or ""),
                ),
            )
            batch_id = int(cur.fetchone()[0])
            statement = sql.SQL(
                """
                insert into {}.tactical_monthly_presence (
                    batch_id, period_start, status_date, technician_id, nik, full_name,
                    service_area_db, sto_db, real_job_db, mitra_db, master_active,
                    reg, witel, sektor, sto, unit, craft, raw_code, normalized_status,
                    source, raw, source_synced_at
                ) values (
                    %s, %s, %s, %s, %s, nullif(%s, ''), nullif(%s, ''),
                    nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), %s,
                    nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                    nullif(%s, ''), nullif(%s, ''), %s, nullif(%s, ''), %s, %s::jsonb, now()
                )
                on conflict (status_date, nik) do update set
                    batch_id = excluded.batch_id,
                    period_start = excluded.period_start,
                    technician_id = coalesce(excluded.technician_id, tactical_monthly_presence.technician_id),
                    full_name = coalesce(excluded.full_name, tactical_monthly_presence.full_name),
                    service_area_db = coalesce(excluded.service_area_db, tactical_monthly_presence.service_area_db),
                    sto_db = coalesce(excluded.sto_db, tactical_monthly_presence.sto_db),
                    real_job_db = coalesce(excluded.real_job_db, tactical_monthly_presence.real_job_db),
                    mitra_db = coalesce(excluded.mitra_db, tactical_monthly_presence.mitra_db),
                    master_active = excluded.master_active,
                    reg = coalesce(excluded.reg, tactical_monthly_presence.reg),
                    witel = coalesce(excluded.witel, tactical_monthly_presence.witel),
                    sektor = coalesce(excluded.sektor, tactical_monthly_presence.sektor),
                    sto = coalesce(excluded.sto, tactical_monthly_presence.sto),
                    unit = coalesce(excluded.unit, tactical_monthly_presence.unit),
                    craft = coalesce(excluded.craft, tactical_monthly_presence.craft),
                    raw_code = excluded.raw_code,
                    normalized_status = excluded.normalized_status,
                    source = excluded.source,
                    raw = excluded.raw,
                    source_synced_at = now(),
                    updated_at = now()
                """
            ).format(sql.Identifier(schema))
            rows = []
            for item in payloads:
                clean_nik = normalize_nik(item.get("nik"))
                if not clean_nik:
                    continue
                profile = technician_profiles.get(clean_nik) or {}
                rows.append(
                    (
                        batch_id,
                        _date_only(item.get("period_start")),
                        _date_only(item.get("status_date")),
                        profile.get("id"),
                        clean_nik,
                        str(item.get("full_name") or ""),
                        str(profile.get("service_area_db") or ""),
                        str(profile.get("sto_db") or ""),
                        str(profile.get("real_job_db") or ""),
                        str(profile.get("mitra_db") or ""),
                        profile.get("master_active"),
                        str(item.get("reg") or ""),
                        str(item.get("witel") or ""),
                        str(item.get("sektor") or ""),
                        str(item.get("sto") or ""),
                        str(item.get("unit") or ""),
                        str(item.get("craft") or ""),
                        str(item.get("raw_code") or ""),
                        str(item.get("normalized_status") or ""),
                        str(item.get("source") or "TACTICAL_MONTHLY_XLS"),
                        _json_dump(item.get("raw") or item),
                    )
                )
            cur.executemany(statement, rows)
    return {"batch_id": batch_id, "imported": len(rows), "status": import_status}


def fetch_tactical_monthly_presence(period_start: Any) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []
    period = _date_only(period_start).replace(day=1)
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.tactical_monthly_presence
                    where period_start = %s
                    order by status_date, full_name, nik
                    """
                ).format(sql.Identifier(schema)),
                (period,),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def fetch_latest_tactical_monthly_batch(period_start: Any) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None
    period = _date_only(period_start).replace(day=1)
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.tactical_monthly_import_batches
                    where period_start = %s
                    order by created_at desc, id desc
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (period,),
            )
            row = cur.fetchone()
            if row is None:
                return None
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, row))


def upsert_tactical_master_rows(payloads: list[dict[str, Any]]) -> int:
    if not is_write_enabled() or not payloads:
        return 0
    schema = _schema_name()
    prepared: list[tuple[Any, ...]] = []
    for payload in payloads:
        clean_nik = normalize_nik(payload.get("nik") or payload.get("NIK"))
        if not clean_nik:
            continue
        raw = payload.get("raw") if isinstance(payload.get("raw"), dict) else payload
        prepared.append(
            (
                _date_only(payload.get("snapshot_date") or datetime.now()),
                clean_nik,
                str(payload.get("full_name") or ""),
                str(payload.get("sto_bd") or ""),
                str(payload.get("craft") or ""),
                str(payload.get("service_area") or ""),
                str(payload.get("unit") or ""),
                str(payload.get("mitra") or ""),
                str(payload.get("source") or "TACTICAL_MASTER_EXCEL"),
                _json_dump(raw),
            )
        )
    if not prepared:
        return 0
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                sql.SQL(
                    """
                    insert into {}.tactical_master_rows (
                        snapshot_date, nik, full_name, sto_bd, craft,
                        service_area, unit, mitra, source, raw
                    )
                    values (%s, %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                            nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), %s, %s::jsonb)
                    on conflict (snapshot_date, nik)
                    do update set
                        full_name = excluded.full_name,
                        sto_bd = excluded.sto_bd,
                        craft = excluded.craft,
                        service_area = excluded.service_area,
                        unit = excluded.unit,
                        mitra = excluded.mitra,
                        source = excluded.source,
                        raw = excluded.raw,
                        synced_at = now(),
                        updated_at = now()
                    """
                ).format(sql.Identifier(schema)),
                prepared,
            )
    return len(prepared)


def fetch_latest_tactical_master_rows() -> tuple[Any, list[dict[str, Any]]]:
    if not is_read_enabled():
        return None, []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select max(snapshot_date) from {}.tactical_master_rows").format(
                    sql.Identifier(schema)
                )
            )
            row = cur.fetchone()
            latest_date = row[0] if row else None
            if latest_date is None:
                return None, []
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.tactical_master_rows
                    where snapshot_date = %s
                    order by full_name, nik
                    """
                ).format(sql.Identifier(schema)),
                (latest_date,),
            )
            columns = [desc.name for desc in cur.description]
            return latest_date, [dict(zip(columns, item)) for item in cur.fetchall()]


def fetch_technician_360(technician_id: int, target_date: Any = None) -> dict[str, Any] | None:
    technician = get_technician_by_id(technician_id)
    if not technician:
        return None
    target = _date_only(target_date or datetime.now())
    schema = _schema_name()
    result: dict[str, Any] = {"technician": technician}
    result["assets"] = fetch_technician_assets(technician_id)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.tactical_daily_status
                    where status_date = %s
                      and (technician_id = %s or regexp_replace(nik, '\\D+', '', 'g') = %s)
                    order by is_present desc, last_sync_at desc nulls last
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (target, int(technician_id), normalize_nik(technician.get("nik"))),
            )
            row = cur.fetchone()
            result["tactical_today"] = dict(zip([desc.name for desc in cur.description], row)) if row else {}

            month_start = target.replace(day=1)
            cur.execute(
                sql.SQL(
                    """
                    select
                        count(*)::int as total,
                        count(*) filter (where upper(coalesce(keterangan, '')) like '%%HADIR%%')::int as hadir,
                        count(*) filter (where upper(coalesce(keterangan, '')) like '%%SAKIT%%')::int as sakit,
                        count(*) filter (where upper(coalesce(keterangan, '')) like '%%IZIN%%')::int as izin,
                        count(*) filter (where upper(coalesce(keterangan, '')) like '%%LIBUR%%')::int as libur,
                        count(*) filter (where is_late)::int as telat
                    from {}.attendance
                    where attendance_date between %s and %s
                      and (technician_id = %s or regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') = %s)
                    """
                ).format(sql.Identifier(schema)),
                (month_start, target, int(technician_id), normalize_nik(technician.get("nik"))),
            )
            result["attendance_month"] = dict(zip([desc.name for desc in cur.description], cur.fetchone()))

            cur.execute(
                sql.SQL(
                    """
                    select count(*)::int as total,
                           count(*) filter (where upper(coalesce(status, '')) in ('PENDING','APPROVED'))::int as active
                    from {}.surat_tugas_requests
                    where regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') like %s
                       or upper(coalesce(technician_names, '')) like %s
                    """
                ).format(sql.Identifier(schema)),
                (
                    f"%{normalize_nik(technician.get('nik'))}%",
                    f"%{str(technician.get('full_name') or '').upper()}%",
                ),
            )
            result["surat_tugas"] = dict(zip([desc.name for desc in cur.description], cur.fetchone()))

            cur.execute(
                sql.SQL(
                    """
                    select count(*)::int as total,
                           coalesce(sum(nominal), 0) as nominal_total,
                           max(nullif(plate, '')) as latest_plate
                    from {}.ops_requests
                    where regexp_replace(coalesce(nik, ''), '\\D+', '', 'g') like %s
                       or upper(coalesce(technician_names, '')) like %s
                    """
                ).format(sql.Identifier(schema)),
                (
                    f"%{normalize_nik(technician.get('nik'))}%",
                    f"%{str(technician.get('full_name') or '').upper()}%",
                ),
            )
            result["ops"] = dict(zip([desc.name for desc in cur.description], cur.fetchone()))

            cur.execute(
                sql.SQL(
                    """
                    select count(*)::int as total_orders,
                           count(*) filter (where upper(coalesce(status, '')) = 'COMPWORK')::int as compwork,
                           count(*) filter (where upper(coalesce(status, '')) = 'STARTWORK')::int as startwork,
                           count(*) filter (where upper(coalesce(status, '')) like '%%FAIL%%')::int as workfail
                    from {}.kpro_endstated_branch_rows
                    where upper(coalesce(technician_name, '')) like %s
                      and coalesce(tgl_re, tgl_update, updated_at::date) between %s and %s
                    """
                ).format(sql.Identifier(schema)),
                (f"%{str(technician.get('full_name') or '').upper()}%", month_start, target),
            )
            result["kpro_month"] = dict(zip([desc.name for desc in cur.description], cur.fetchone()))

            cur.execute(
                sql.SQL(
                    """
                    select count(*)::int as total,
                           count(*) filter (where active)::int as active
                    from {}.work_order_assignments
                    where main_technician_id = %s or partner_technician_id = %s
                    """
                ).format(sql.Identifier(schema)),
                (int(technician_id), int(technician_id)),
            )
            result["assignments"] = dict(zip([desc.name for desc in cur.description], cur.fetchone()))
    return result


def get_attendance_by_date(target_date: Any) -> list[dict[str, Any]]:
    return fetch_attendance_for_date(target_date)


def get_attendance_summary(target_date: Any) -> dict[str, Any]:
    technicians = fetch_active_technicians()
    attendance_rows = fetch_attendance_for_date(target_date)
    present_by_name: dict[str, dict[str, Any]] = {}
    for row in attendance_rows:
        normalized = str(row.get("normalized_name") or normalize_name(row.get("full_name"))).strip()
        if normalized and normalized not in present_by_name:
            present_by_name[normalized] = row

    total = len(technicians)
    present_count = len(present_by_name)
    absent = [item for item in technicians if str(item.get("normalized_name") or "") not in present_by_name]
    late_count = sum(
        1
        for row in present_by_name.values()
        if bool(row.get("is_late"))
        or "TELAT" in str(row.get("status_waktu") or row.get("status_absen") or "").upper()
        or "TERLAMBAT" in str(row.get("status_waktu") or "").upper()
    )
    on_time_count = max(present_count - late_count, 0)

    group_totals: dict[str, dict[str, int]] = {}
    for item in technicians:
        group = str(item.get("job_id_real") or item.get("stream") or "TIDAK DIKETAHUI").strip() or "TIDAK DIKETAHUI"
        bucket = group_totals.setdefault(group, {"total": 0, "present": 0, "late": 0})
        bucket["total"] += 1
        normalized = str(item.get("normalized_name") or "")
        if normalized in present_by_name:
            bucket["present"] += 1
            if present_by_name[normalized].get("is_late"):
                bucket["late"] += 1

    return {
        "date": _date_only(target_date),
        "total": total,
        "present": present_count,
        "absent": len(absent),
        "on_time": on_time_count,
        "late": late_count,
        "present_percent": round((present_count / total) * 100, 1) if total else 0.0,
        "absent_percent": round((len(absent) / total) * 100, 1) if total else 0.0,
        "groups": group_totals,
    }


def get_absent_technicians(target_date: Any) -> list[dict[str, Any]]:
    technicians = fetch_active_technicians()
    attendance_rows = fetch_attendance_for_date(target_date)
    present_names = {
        str(row.get("normalized_name") or normalize_name(row.get("full_name"))).strip()
        for row in attendance_rows
        if row.get("full_name") or row.get("normalized_name")
    }
    return [
        item
        for item in technicians
        if str(item.get("normalized_name") or "").strip() not in present_names
    ]


def insert_attendance_file(payload: dict[str, Any]) -> bool:
    if not is_write_enabled():
        return False

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.attendance_files (
                        attendance_id, file_name, file_path, mime_type,
                        drive_file_id, drive_url, analysis
                    )
                    values (%s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                            nullif(%s, ''), nullif(%s, ''), %s::jsonb)
                    """
                ).format(sql.Identifier(schema)),
                (
                    payload.get("attendance_id"),
                    str(payload.get("file_name") or payload.get("evident_filename") or ""),
                    str(payload.get("file_path") or payload.get("evident_path") or ""),
                    str(payload.get("mime_type") or ""),
                    str(payload.get("drive_file_id") or ""),
                    str(payload.get("drive_url") or ""),
                    _json_dump(payload.get("analysis") if isinstance(payload.get("analysis"), dict) else payload),
                ),
            )
    return True


def insert_integration_run(payload: dict[str, Any]) -> int | None:
    if not is_write_enabled():
        return None

    schema = _schema_name()
    run_time = _parse_local_datetime(payload.get("run_time")) or datetime.now()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.integration_runs (
                        run_time, integration, command, status, detail, file_name,
                        file_path, rows_read, rows_written, run_key, source, filters,
                        artifact_path, screenshot_path, sync_targets, raw
                    )
                    values (%s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                            nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                            %s, %s, nullif(%s, ''), nullif(%s, ''), %s::jsonb,
                            nullif(%s, ''), nullif(%s, ''), %s::jsonb, %s::jsonb)
                    on conflict (run_key) where run_key is not null and btrim(run_key) <> ''
                    do update set
                        run_time = excluded.run_time,
                        integration = excluded.integration,
                        command = excluded.command,
                        status = excluded.status,
                        detail = excluded.detail,
                        file_name = excluded.file_name,
                        file_path = excluded.file_path,
                        rows_read = excluded.rows_read,
                        rows_written = excluded.rows_written,
                        source = excluded.source,
                        filters = excluded.filters,
                        artifact_path = excluded.artifact_path,
                        screenshot_path = excluded.screenshot_path,
                        sync_targets = excluded.sync_targets,
                        raw = integration_runs.raw || excluded.raw
                    returning id
                    """
                ).format(sql.Identifier(schema)),
                (
                    run_time,
                    str(payload.get("integration") or payload.get("service") or ""),
                    str(payload.get("command") or ""),
                    str(payload.get("status") or ""),
                    str(payload.get("detail") or payload.get("message") or ""),
                    str(payload.get("file_name") or ""),
                    str(payload.get("file_path") or ""),
                    payload.get("rows_read"),
                    payload.get("rows_written"),
                    str(payload.get("run_key") or ""),
                    str(payload.get("source") or ""),
                    _json_dump(payload.get("filters") if isinstance(payload.get("filters"), dict) else {}),
                    str(payload.get("artifact_path") or ""),
                    str(payload.get("screenshot_path") or ""),
                    _json_dump(payload.get("sync_targets") if isinstance(payload.get("sync_targets"), list) else []),
                    _json_dump(payload),
                ),
            )
            row = cur.fetchone()
            return int(row[0]) if row else None


def enqueue_integration_job(payload: dict[str, Any]) -> dict[str, Any] | None:
    if not is_write_enabled():
        return None

    schema = _schema_name()
    job_type = str(payload.get("job_type") or "").strip().upper()
    if not job_type:
        raise ValueError("job_type wajib diisi")
    dedupe_key = str(payload.get("dedupe_key") or "").strip()
    with _connect() as conn:
        with conn.cursor() as cur:
            if dedupe_key:
                cur.execute(
                    sql.SQL(
                        """
                        select id, status, created_at
                        from {}.integration_job_queue
                        where dedupe_key = %s
                          and status in ('PENDING', 'RUNNING')
                        order by id desc
                        limit 1
                        """
                    ).format(sql.Identifier(schema)),
                    (dedupe_key,),
                )
                existing = cur.fetchone()
                if existing:
                    return {
                        "id": int(existing[0]),
                        "status": str(existing[1]),
                        "created_at": existing[2],
                        "existing": True,
                    }

            cur.execute(
                sql.SQL(
                    """
                    insert into {}.integration_job_queue (
                        job_type, status, priority, dedupe_key, requested_by,
                        requested_chat_id, requested_message_id, requested_thread_id,
                        payload, max_attempts, available_at
                    )
                    values (
                        %s, 'PENDING', %s, nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), %s, %s::jsonb, %s,
                        coalesce(%s, now())
                    )
                    returning id, status, created_at
                    """
                ).format(sql.Identifier(schema)),
                (
                    job_type,
                    int(payload.get("priority") or 100),
                    dedupe_key,
                    str(payload.get("requested_by") or ""),
                    str(payload.get("requested_chat_id") or ""),
                    str(payload.get("requested_message_id") or ""),
                    payload.get("requested_thread_id"),
                    _json_dump(payload.get("payload") if isinstance(payload.get("payload"), dict) else {}),
                    max(1, int(payload.get("max_attempts") or 3)),
                    payload.get("available_at"),
                ),
            )
            row = cur.fetchone()
            return {
                "id": int(row[0]),
                "status": str(row[1]),
                "created_at": row[2],
                "existing": False,
            } if row else None


def list_reporting_periods(limit: int = 24) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select period_month, status, validated_at, validated_by, fixed_at, fixed_by,
                           reopened_at, reopened_by, validation, row_counts, updated_at
                    from {}.reporting_period_controls
                    order by period_month desc
                    limit %s
                    """
                ).format(sql.Identifier(schema)),
                (max(1, min(int(limit), 120)),),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def fetch_reporting_fixed_rows(*, source: str = "") -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []
    schema = _schema_name()
    source_text = str(source or "").strip().upper()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select raw_object, source, period_month, fixed_at
                    from {}.reporting_fixed_rows
                    where (%s = '' or upper(source) = %s)
                    order by period_month, id
                    """
                ).format(sql.Identifier(schema)),
                (source_text, source_text),
            )
            rows = []
            for raw_object, row_source, period_month, fixed_at in cur.fetchall():
                item = dict(raw_object or {})
                item.setdefault("_fixed_source", row_source)
                item.setdefault("_fixed_period", period_month.isoformat() if period_month else "")
                item.setdefault("imported_at", fixed_at)
                rows.append(item)
            return rows


def save_reporting_period_validation(period_month: date, *, actor: str, validation: dict[str, Any]) -> dict[str, Any]:
    if not is_write_enabled():
        raise RuntimeError("Database write belum aktif")
    schema = _schema_name()
    month = date(period_month.year, period_month.month, 1)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.reporting_period_controls (
                        period_month, status, validated_at, validated_by, validation, row_counts
                    ) values (%s, 'ACTIVE', now(), %s, %s::jsonb, %s::jsonb)
                    on conflict (period_month) do update set
                        validated_at = now(), validated_by = excluded.validated_by,
                        validation = excluded.validation, row_counts = excluded.row_counts,
                        updated_at = now()
                    returning period_month, status, validated_at, validated_by, validation, row_counts
                    """
                ).format(sql.Identifier(schema)),
                (month, actor, _json_dump(validation), _json_dump(validation.get("row_counts") or {})),
            )
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, cur.fetchone()))


def fix_reporting_period(
    period_month: date,
    *,
    actor: str,
    validation: dict[str, Any],
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    if not is_write_enabled():
        raise RuntimeError("Database write belum aktif")
    if not validation.get("eligible"):
        raise ValueError("Periode belum layak FIXED; masih ada order yang perlu diperiksa")
    schema = _schema_name()
    month = date(period_month.year, period_month.month, 1)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.reporting_period_controls (
                        period_month, status, validated_at, validated_by, fixed_at, fixed_by,
                        validation, row_counts
                    ) values (%s, 'FIXED', now(), %s, now(), %s, %s::jsonb, %s::jsonb)
                    on conflict (period_month) do update set
                        status = 'FIXED', validated_at = now(), validated_by = excluded.validated_by,
                        fixed_at = now(), fixed_by = excluded.fixed_by, validation = excluded.validation,
                        row_counts = excluded.row_counts, updated_at = now()
                    """
                ).format(sql.Identifier(schema)),
                (month, actor, actor, _json_dump(validation), _json_dump(validation.get("row_counts") or {})),
            )
            cur.execute(
                sql.SQL("delete from {}.reporting_fixed_rows where period_month = %s").format(sql.Identifier(schema)),
                (month,),
            )
            for row in rows:
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.reporting_fixed_rows(period_month, source, canonical_id, raw_object)
                        values (%s, %s, %s, %s::jsonb)
                        on conflict(period_month, source, canonical_id) do update set
                            raw_object = excluded.raw_object, fixed_at = now()
                        """
                    ).format(sql.Identifier(schema)),
                    (month, row["source"], row["canonical_id"], _json_dump(row["raw_object"])),
                )
    return {"period_month": month.isoformat(), "status": "FIXED", "rows_saved": len(rows)}


def reopen_reporting_period(period_month: date, *, actor: str) -> dict[str, Any]:
    if not is_write_enabled():
        raise RuntimeError("Database write belum aktif")
    schema = _schema_name()
    month = date(period_month.year, period_month.month, 1)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.reporting_period_controls(period_month, status, reopened_at, reopened_by)
                    values (%s, 'ACTIVE', now(), %s)
                    on conflict(period_month) do update set
                        status = 'ACTIVE', reopened_at = now(), reopened_by = excluded.reopened_by,
                        updated_at = now()
                    """
                ).format(sql.Identifier(schema)),
                (month, actor),
            )
            cur.execute(
                sql.SQL("delete from {}.reporting_fixed_rows where period_month = %s").format(sql.Identifier(schema)),
                (month,),
            )
    return {"period_month": month.isoformat(), "status": "ACTIVE"}


def earliest_active_reporting_date(default_date: date) -> date:
    """Return the first day after the latest uninterrupted FIXED month sequence."""
    if not is_read_enabled():
        return default_date
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "select period_month from {}.reporting_period_controls where status = 'FIXED' order by period_month"
                ).format(sql.Identifier(schema))
            )
            fixed = {row[0] for row in cur.fetchall()}
    cursor = date(default_date.year, default_date.month, 1)
    while cursor in fixed:
        cursor = date(cursor.year + (1 if cursor.month == 12 else 0), 1 if cursor.month == 12 else cursor.month + 1, 1)
    return cursor


def claim_integration_job(
    worker_id: str,
    *,
    job_types: list[str] | tuple[str, ...],
) -> dict[str, Any] | None:
    if not is_write_enabled():
        return None

    clean_types = [str(item or "").strip().upper() for item in job_types if str(item or "").strip()]
    if not clean_types:
        return None
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    with candidate as (
                        select id
                        from {}.integration_job_queue
                        where status = 'PENDING'
                          and available_at <= now()
                          and attempts < max_attempts
                          and job_type = any(%s)
                        order by priority asc,
                                 case when job_type = 'FFG_MEASURE'
                                      then coalesce(payload->>'as_of', '') end desc nulls last,
                                 created_at asc, id asc
                        for update skip locked
                        limit 1
                    )
                    update {}.integration_job_queue jobs
                    set status = 'RUNNING',
                        worker_id = %s,
                        attempts = jobs.attempts + 1,
                        claimed_at = now(),
                        heartbeat_at = now(),
                        updated_at = now()
                    from candidate
                    where jobs.id = candidate.id
                    returning jobs.*
                    """
                ).format(sql.Identifier(schema), sql.Identifier(schema)),
                (clean_types, str(worker_id or "worker")),
            )
            row = cur.fetchone()
            if not row:
                return None
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, row))


def heartbeat_integration_job(job_id: int, worker_id: str) -> bool:
    if not is_write_enabled():
        return False
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.integration_job_queue
                    set heartbeat_at = now(), updated_at = now()
                    where id = %s and worker_id = %s and status = 'RUNNING'
                    """
                ).format(sql.Identifier(schema)),
                (int(job_id), str(worker_id)),
            )
            return bool(cur.rowcount)


def complete_integration_job(job_id: int, worker_id: str, result: dict[str, Any] | None = None) -> bool:
    if not is_write_enabled():
        return False
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.integration_job_queue
                    set status = 'SUCCESS',
                        result = %s::jsonb,
                        last_error = null,
                        completed_at = now(),
                        heartbeat_at = now(),
                        updated_at = now()
                    where id = %s and worker_id = %s and status = 'RUNNING'
                    """
                ).format(sql.Identifier(schema)),
                (_json_dump(result or {}), int(job_id), str(worker_id)),
            )
            return bool(cur.rowcount)


def fail_integration_job(
    job_id: int,
    worker_id: str,
    error: str,
    *,
    retry_delay_seconds: int = 60,
    retryable: bool = True,
) -> bool:
    if not is_write_enabled():
        return False
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.integration_job_queue
                    set status = case
                            when %s and attempts < max_attempts then 'PENDING'
                            else 'ERROR'
                        end,
                        available_at = case
                            when %s and attempts < max_attempts
                            then now() + (%s::int * interval '1 second')
                            else available_at
                        end,
                        last_error = %s,
                        worker_id = case
                            when %s and attempts < max_attempts then null
                            else worker_id
                        end,
                        completed_at = case
                            when %s and attempts < max_attempts then null
                            else now()
                        end,
                        updated_at = now()
                    where id = %s and worker_id = %s and status = 'RUNNING'
                    """
                ).format(sql.Identifier(schema)),
                (
                    bool(retryable),
                    bool(retryable),
                    max(5, int(retry_delay_seconds)),
                    str(error or "")[:2000],
                    bool(retryable),
                    bool(retryable),
                    int(job_id),
                    str(worker_id),
                ),
            )
            return bool(cur.rowcount)


def recover_stale_integration_jobs(*, stale_minutes: int = 30) -> int:
    if not is_write_enabled():
        return 0
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.integration_job_queue
                    set status = case when attempts < max_attempts then 'PENDING' else 'ERROR' end,
                        worker_id = null,
                        available_at = now(),
                        last_error = coalesce(last_error, '') || ' [worker heartbeat timeout]',
                        completed_at = case when attempts < max_attempts then null else now() end,
                        updated_at = now()
                    where status = 'RUNNING'
                      and coalesce(heartbeat_at, claimed_at, updated_at)
                          < now() - (%s::int * interval '1 minute')
                    """
                ).format(sql.Identifier(schema)),
                (max(5, int(stale_minutes)),),
            )
            return int(cur.rowcount or 0)


def fetch_integration_runs(
    *,
    integration: str = "",
    status: str = "",
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    clauses: list[sql.SQL] = []
    params: list[Any] = []
    integration_text = str(integration or "").strip()
    status_text = str(status or "").strip().upper()
    if integration_text:
        clauses.append(sql.SQL("integration ilike %s"))
        params.append(f"%{integration_text}%")
    if status_text:
        clauses.append(sql.SQL("upper(coalesce(status, '')) = %s"))
        params.append(status_text)
    where_sql = sql.SQL(" where ") + sql.SQL(" and ").join(clauses) if clauses else sql.SQL("")
    params.append(max(1, min(int(limit), 1000)))
    params.append(max(0, int(offset)))

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, run_time, integration, command, status, detail,
                           file_name, file_path, rows_read, rows_written,
                           run_key, source, filters, artifact_path,
                           screenshot_path, sync_targets, raw, created_at
                    from {}.integration_runs
                    {where_sql}
                    order by run_time desc, id desc
                    limit %s offset %s
                    """
                ).format(sql.Identifier(schema), where_sql=where_sql),
                params,
            )
            columns = [desc.name for desc in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]
            for row in rows:
                run_time = row.get("run_time")
                row["run_time_text"] = run_time.strftime("%d/%m/%Y %H:%M:%S") if run_time else ""
            return rows


def fetch_latest_integration_runs() -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in fetch_integration_runs(limit=200):
        key = str(row.get("integration") or "").strip().upper()
        if key and key not in latest:
            latest[key] = row
    return latest


def fetch_latest_integration_jobs(
    job_types: list[str] | tuple[str, ...],
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []
    clean_types = [str(item or "").strip().upper() for item in job_types if str(item or "").strip()]
    if not clean_types:
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, job_type, status, attempts, max_attempts, dedupe_key,
                           requested_by, payload, result, last_error, created_at,
                           claimed_at, completed_at, updated_at
                    from {}.integration_job_queue
                    where job_type = any(%s)
                    order by created_at desc, id desc
                    limit %s
                    """
                ).format(sql.Identifier(schema)),
                (clean_types, max(1, min(int(limit), 200))),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def get_integration_run(run_id: int) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, run_time, integration, command, status, detail,
                           file_name, file_path, rows_read, rows_written,
                           run_key, source, filters, artifact_path,
                           screenshot_path, sync_targets, raw, created_at
                    from {}.integration_runs
                    where id = %s
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (int(run_id),),
            )
            row = cur.fetchone()
            if not row:
                return None
            columns = [desc.name for desc in cur.description]
            result = dict(zip(columns, row))
            run_time = result.get("run_time")
            result["run_time_text"] = run_time.strftime("%d/%m/%Y %H:%M:%S") if run_time else ""
            return result


def fetch_integration_data_rows(
    run_id: int,
    *,
    limit: int = 100,
    offset: int = 0,
    search: str = "",
) -> dict[str, Any]:
    if not is_read_enabled():
        return {"rows": [], "total": 0, "limit": limit, "offset": offset}

    schema = _schema_name()
    max_rows = max(1, min(int(limit), 500))
    start_offset = max(0, int(offset))
    clauses = [sql.SQL("run_id = %s")]
    params: list[Any] = [int(run_id)]
    search_text = str(search or "").strip()
    if search_text:
        clauses.append(sql.SQL("(raw_object::text ilike %s or raw_values::text ilike %s)"))
        params.extend([f"%{search_text}%", f"%{search_text}%"])
    where_sql = sql.SQL(" where ") + sql.SQL(" and ").join(clauses)

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select count(*) from {}.integration_data_rows {where_sql}").format(
                    sql.Identifier(schema),
                    where_sql=where_sql,
                ),
                params,
            )
            total = int(cur.fetchone()[0])
            cur.execute(
                sql.SQL(
                    """
                    select id, run_id, integration, source, row_number,
                           raw_values, raw_object, row_hash, imported_at
                    from {}.integration_data_rows
                    {where_sql}
                    order by row_number asc
                    limit %s offset %s
                    """
                ).format(sql.Identifier(schema), where_sql=where_sql),
                [*params, max_rows, start_offset],
            )
            columns = [desc.name for desc in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]
            for row in rows:
                imported_at = row.get("imported_at")
                row["imported_at_text"] = imported_at.strftime("%d/%m/%Y %H:%M:%S") if imported_at else ""
            return {"rows": rows, "total": total, "limit": max_rows, "offset": start_offset}


def fetch_bima_kpro_report_revision() -> dict[str, Any]:
    """Read snapshot/mapping versions without transferring raw order payloads."""
    if not is_read_enabled():
        raise RuntimeError("Database read belum aktif")
    schema = _schema_name()
    bima = ['BIMA', 'WFM', 'BIMA/WFM', 'WFM/BIMA', 'WFM_DOWNLOAD', 'BIMA_DOWNLOAD', 'AUTO_WFM_DOWNLOAD']
    kpro = ['KPRO', 'KPRO_DOWNLOAD', 'KPRO_ENDSTATE', 'KPRO_ENDSTATED', 'KPRO_FULFILLMENT_ENDSTATE', 'AUTO_KPRO_UPDATE']
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("""
                with latest as (
                    select upper(integration) integration, max(run_id) run_id
                    from {s}.integration_data_rows
                    where upper(integration) = any(%s)
                    group by upper(integration)
                )
                select 'snapshot', latest.integration, latest.run_id, count(*),
                       max(rows.id), max(rows.imported_at)
                from {s}.integration_data_rows rows join latest
                  on upper(rows.integration) = latest.integration and rows.run_id = latest.run_id
                group by latest.integration, latest.run_id
                union all
                select 'fixed', upper(source), 0, count(*), max(id), max(fixed_at)
                from {s}.reporting_fixed_rows where upper(source) in ('BIMA', 'KPRO')
                group by upper(source)
                union all
                select 'mapping', 'ENDSTATED', 0, count(*), 0, max(updated_at)
                from {s}.kpro_endstated_branch_rows where source = 'gsheet:ENDSTATED_BRANCH'
                union all
                select 'mapping', 'ODC', 0, count(*), 0, max(updated_at)
                from {s}.kpro_odc_area_mapping
                order by 1, 2
            """).format(s=sql.Identifier(schema)), (bima + kpro,))
            versions = cur.fetchall()
    latest_at = {'BIMA': None, 'KPRO': None}
    for kind, integration, _, _, _, stamp in versions:
        source = ('BIMA' if integration in bima else 'KPRO' if integration in kpro else None) if kind == 'snapshot' else integration if kind == 'fixed' else None
        if source in latest_at and stamp and (latest_at[source] is None or stamp > latest_at[source]):
            latest_at[source] = stamp
    from bima_hybrid_store import health
    hybrid = health(__import__(__name__))
    if hybrid.get('ready'):
        versions.append(('hybrid','BIMA_HYBRID',hybrid['generation'],hybrid['order_count'],0,hybrid.get('projected_revision')))
        source_stamps = [
            stamp for stamp in (hybrid.get('download_at'), hybrid.get('inject_at'))
            if stamp is not None
        ]
        if source_stamps:
            latest_at['BIMA'] = max(source_stamps)
    return {'versions': versions, 'latest_at': latest_at}


def fetch_latest_integration_data_rows(
    integration_names: list[str],
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Return up to ``limit`` rows from the latest run of each integration.

    The bound is per integration, not shared by all sources.  A shared LIMIT
    silently discarded the tail of BIMA whenever BIMA + KPRO exceeded 50k.
    """
    if not is_read_enabled():
        return []

    names = [str(name or "").strip().upper() for name in integration_names if str(name or "").strip()]
    if not names:
        return []

    from bima_hybrid_store import effective_rows
    from bima_hybrid import ALIASES
    hybrid = effective_rows(__import__(__name__), names, limit)
    if hybrid is not None:
        names = [name for name in names if name not in ALIASES]
        if not names:
            return hybrid
    schema = _schema_name()
    max_rows = None if limit is None else max(1, int(limit))
    placeholders = ", ".join(["%s"] * len(names))
    params: list[Any] = [*names]
    source_limit_sql = ""
    if max_rows is not None:
        source_limit_sql = "where source_rank <= %s"
        params.append(max_rows)

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    f"""
                    with latest as (
                        select upper(integration) as integration, max(run_id) as run_id
                        from {{}}.integration_data_rows
                        where upper(integration) in ({placeholders})
                        group by upper(integration)
                    )
                    , ranked as (
                        select rows.id, rows.run_id, rows.integration, rows.source, rows.row_number,
                               rows.raw_values, rows.raw_object, rows.row_hash, rows.imported_at,
                               row_number() over (
                                   partition by upper(rows.integration)
                                   order by rows.row_number asc
                               ) as source_rank
                        from {{}}.integration_data_rows rows
                        join latest
                          on upper(rows.integration) = latest.integration
                         and rows.run_id = latest.run_id
                    )
                    select id, run_id, integration, source, row_number,
                           raw_values, raw_object, row_hash, imported_at
                    from ranked
                    {source_limit_sql}
                    order by upper(integration), row_number asc
                    """
                ).format(sql.Identifier(schema), sql.Identifier(schema)),
                params,
            )
            columns = [desc.name for desc in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]
            for row in rows:
                imported_at = row.get("imported_at")
                row["imported_at_text"] = imported_at.strftime("%d/%m/%Y %H:%M:%S") if imported_at else ""
            return (hybrid or []) + rows


def fetch_latest_integration_snapshot(
    integration_names: list[str],
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Return rows from the single newest run across equivalent integration names."""
    if not is_read_enabled():
        return []
    names = [str(name or "").strip().upper() for name in integration_names if str(name or "").strip()]
    if not names:
        return []
    from bima_hybrid import ALIASES
    from bima_hybrid_store import effective_rows
    if set(names) <= ALIASES:
        hybrid = effective_rows(__import__(__name__), names, limit)
        if hybrid is not None:
            return hybrid
    schema = _schema_name()
    max_rows = None if limit is None else max(1, int(limit))
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    with latest as (
                        select integration, run_id, max(imported_at) as imported_at
                        from {}.integration_data_rows
                        where upper(integration) = any(%s)
                        group by integration, run_id
                        order by imported_at desc
                        limit 1
                    )
                    select rows.id, rows.run_id, rows.integration, rows.source,
                           rows.row_number, rows.raw_values, rows.raw_object,
                           rows.row_hash, rows.imported_at
                    from {}.integration_data_rows rows
                    join latest
                      on rows.integration = latest.integration
                     and rows.run_id = latest.run_id
                    order by rows.row_number asc
                    limit %s
                    """
                ).format(sql.Identifier(schema), sql.Identifier(schema)),
                (names, max_rows),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


KPRO_PROCESSED_CTE = """
with base as (
    select
        rows.id,
        rows.run_id,
        rows.row_number,
        rows.raw_object,
        nullif(rows.raw_object->>'STO', '') as sto2,
        nullif(rows.raw_object->>'DISTRICT_TIF', '') as service_area,
        coalesce(nullif(rows.raw_object->>'REGIONAL BARU', ''), nullif(rows.raw_object->>'REGIONAL_TIF', '')) as branch,
        coalesce(nullif(rows.raw_object->>'DATEL BARU', ''), nullif(rows.raw_object->>'DATEL LAMA', '')) as sub_branch,
        nullif(rows.raw_object->>'STATUS', '') as status,
        nullif(rows.raw_object->>'ERRORCODE', '') as errorcode,
        nullif(rows.raw_object->>'SUBERRORCODE', '') as suberrorcode,
        nullif(rows.raw_object->>'STATUS_TASK', '') as status_task,
        nullif(rows.raw_object->>'STATUS_ODP', '') as status_odp,
        nullif(rows.raw_object->>'SCORDERNO', '') as scorderno,
        nullif(rows.raw_object->>'PRODUCT', '') as product,
        nullif(rows.raw_object->>'PACKAGE_NAME', '') as package_name,
        nullif(rows.raw_object->>'ODP_NAME', '') as odp,
        nullif(rows.raw_object->>'WONUM', '') as wonum,
        nullif(rows.raw_object->>'CHIEF_CODE', '') as technician_nik,
        nullif(rows.raw_object->>'CHIEF_NAME', '') as technician_name,
        nullif(rows.raw_object->>'CUSTOMER_NAME', '') as customer_name,
        case
            when coalesce(rows.raw_object->>'DATECREATED', '') ~ '^\\d{4}-\\d{2}-\\d{2}'
            then (rows.raw_object->>'DATECREATED')::timestamp
            else null
        end as datecreated_ts,
        case
            when coalesce(rows.raw_object->>'TGL_PI_AKHIR', '') ~ '^\\d{4}-\\d{2}-\\d{2}'
            then (rows.raw_object->>'TGL_PI_AKHIR')::timestamp
            when coalesce(rows.raw_object->>'TGL_PI_AWAL', '') ~ '^\\d{4}-\\d{2}-\\d{2}'
            then (rows.raw_object->>'TGL_PI_AWAL')::timestamp
            else null
        end as tgl_pi_ts,
        case
            when coalesce(rows.raw_object->>'TGL_MANJA', '') ~ '^\\d{4}-\\d{2}-\\d{2}'
            then (rows.raw_object->>'TGL_MANJA')::timestamp
            else null
        end as tgl_manja_ts,
        case
            when coalesce(rows.raw_object->>'STATUSDATE', '') ~ '^\\d{4}-\\d{2}-\\d{2}'
            then (rows.raw_object->>'STATUSDATE')::timestamp
            else null
        end as statusdate_ts,
        sto_map.service_area as mapped_service_area,
        sto_map.branch as mapped_branch,
        sto_map.sub_branch as mapped_sub_branch,
        odc_map.area as mapped_area
    from {schema}.integration_data_rows rows
    left join {schema}.kpro_sto_mapping sto_map
        on upper(nullif(rows.raw_object->>'STO', '')) = sto_map.sto2
    left join {schema}.kpro_odc_area_mapping odc_map
        on upper(
            case
                when coalesce(rows.raw_object->>'ODP_NAME', '') = '' then ''
                else replace(split_part(split_part(rows.raw_object->>'ODP_NAME', ' ', 1), '/', 1), 'ODP-', 'ODC-')
            end
        ) = odc_map.odc
    where rows.run_id = %s
),
processed as (
    select
        id,
        run_id,
        row_number,
        raw_object,
        sto2,
        coalesce(mapped_service_area, service_area, '-') as service_area,
        coalesce(mapped_branch, branch, '-') as branch,
        coalesce(mapped_sub_branch, sub_branch, '-') as sub_branch,
        coalesce(
            mapped_area,
            nullif(raw_object->>'TERRITORY_TIF', ''),
            nullif(raw_object->>'DISTRICT BARU', ''),
            nullif(raw_object->>'DISTRICT LAMA', ''),
            '-'
        ) as area,
        status,
        errorcode,
        suberrorcode,
        status_task,
        status_odp,
        scorderno,
        product,
        package_name,
        odp,
        wonum,
        technician_nik,
        technician_name,
        customer_name,
        datecreated_ts,
        tgl_pi_ts,
        tgl_manja_ts,
        statusdate_ts,
        case
            when status = 'WORKFAIL' then coalesce(errorcode, status)
            else coalesce(status, '-')
        end as new_status,
        case
            when status = 'STARTWORK' and coalesce(status_odp, '') = '' and coalesce(status_task, '') = '' then 'ODP VALIDASI'
            else coalesce(status, '-')
        end as validation,
        case
            when status = 'COMPWORK' then 'COMPLETE'
            when status in ('CANCLWORK', 'WORKFAIL') then coalesce(errorcode, 'KENDALA')
            when status = 'STARTWORK' and coalesce(status_odp, '') = '' and coalesce(status_task, '') = '' then 'ODP VALIDASI'
            else coalesce(status, '-')
        end as status_progress,
        case
            when status = 'COMPWORK' then 'COMPLETED PS HI'
            when coalesce(errorcode, '') ilike '%%PELANGGAN%%' then 'KENDALA PELANGGAN'
            when coalesce(errorcode, '') ilike '%%TEKNIK%%' then 'KENDALA TEKNIK'
            when status in ('CANCLWORK', 'WORKFAIL') then 'KENDALA LAINNYA'
            when status in ('STARTWORK', 'APPOINTMENT') then 'ANTRIAN PROGRES'
            else coalesce(status, '-')
        end as grouping,
        case
            when tgl_manja_ts is null then '-'
            when tgl_manja_ts::date = current_date then 'MANJA HI'
            when tgl_manja_ts::date = current_date + 1 then 'MANJA +'
            when tgl_manja_ts::date = current_date + 2 then 'MANJA ++'
            when tgl_manja_ts::date < current_date then 'LEWAT MANJA'
            else 'MANJA +++'
        end as histori_manja,
        case
            when datecreated_ts is null then '-'
            when now() - datecreated_ts <= interval '1 day' then '0-1 Hari'
            when now() - datecreated_ts <= interval '3 day' then '1-3 Hari'
            when now() - datecreated_ts <= interval '7 day' then '4-7 Hari'
            else '> 7 Hari'
        end as umur_re,
        case
            when datecreated_ts is null then '-'
            when extract(hour from datecreated_ts) <= 10 then 'RE PAGI'
            when extract(hour from datecreated_ts) <= 15 then 'RE SIANG'
            when extract(hour from datecreated_ts) <= 21 then 'RE SORE'
            else 'RE PAGI'
        end as jam_re,
        case
            when substring(coalesce(scorderno, '') from '-([^_]+)_') is not null
            then substring(coalesce(scorderno, '') from '-([^_]+)_')
            else ''
        end as sc_order,
        case
            when left(coalesce(substring(coalesce(scorderno, '') from '-([^_]+)_'), ''), 2) = 'AO'
                 and upper(coalesce(product, '')) = 'INDIHOME' then 'NEW SALES'
            when left(coalesce(substring(coalesce(scorderno, '') from '-([^_]+)_'), ''), 3) = 'PDA' then 'PDA'
            when left(coalesce(substring(coalesce(scorderno, '') from '-([^_]+)_'), ''), 2) = 'MO' then 'MODIFY'
            when left(coalesce(substring(coalesce(scorderno, '') from '-([^_]+)_'), ''), 2) = 'AO'
                 and upper(coalesce(product, '')) = 'ORBIT' then 'ORBIT'
            else 'DEACTIVE'
        end as transaksi,
        case
            when coalesce(odp, '') = '' then ''
            else split_part(odp, ' ', 1)
        end as odp_clean
    from base
)
"""


KPRO_HISTORY_PROCESSED_CTE = """
with processed as (
    select
        id,
        run_id,
        row_number,
        raw_object,
        coalesce(nullif(sto2, ''), '-') as sto2,
        coalesce(nullif(service_area, ''), '-') as service_area,
        coalesce(nullif(branch, ''), '-') as branch,
        coalesce(nullif(sub_branch, ''), '-') as sub_branch,
        coalesce(nullif(area, ''), '-') as area,
        nullif(status, '') as status,
        nullif(errorcode, '') as errorcode,
        nullif(suberrorcode, '') as suberrorcode,
        nullif(raw_object->>'STATUS_TASK', '') as status_task,
        nullif(raw_object->>'STATUS_ODP', '') as status_odp,
        nullif(sc_order, '') as scorderno,
        nullif(product, '') as product,
        nullif(raw_object->>'PACKAGE_NAME', '') as package_name,
        nullif(odp, '') as odp,
        nullif(wonum, '') as wonum,
        nullif(raw_object->>'CHIEF_CODE', '') as technician_nik,
        nullif(technician_name, '') as technician_name,
        nullif(raw_object->>'CUSTOMER_NAME', '') as customer_name,
        tgl_re::timestamp as datecreated_ts,
        tgl_update::timestamp as tgl_pi_ts,
        tgl_manja::timestamp as tgl_manja_ts,
        tgl_update::timestamp as statusdate_ts,
        case
            when status = 'WORKFAIL' then coalesce(nullif(errorcode, ''), status)
            else coalesce(nullif(status, ''), '-')
        end as new_status,
        coalesce(nullif(status, ''), '-') as validation,
        coalesce(nullif(raw_object->>'STATUS PROGRES', ''), nullif(raw_object->>'STATUS PROGRESS', ''),
            case
                when status = 'COMPWORK' then 'COMPLETE'
                when status in ('CANCLWORK', 'WORKFAIL') then coalesce(nullif(errorcode, ''), 'KENDALA')
                else coalesce(nullif(status, ''), '-')
            end
        ) as status_progress,
        coalesce(nullif(raw_object->>'GROUPING', ''), nullif(group_status, ''),
            case
                when status = 'COMPWORK' then 'COMPLETED PS HI'
                when coalesce(errorcode, '') ilike '%%PELANGGAN%%' then 'KENDALA PELANGGAN'
                when coalesce(errorcode, '') ilike '%%TEKNIK%%' then 'KENDALA TEKNIK'
                when status in ('CANCLWORK', 'WORKFAIL') then 'KENDALA LAINNYA'
                when status in ('STARTWORK', 'APPOINTMENT') then 'ANTRIAN PROGRES'
                else coalesce(nullif(status, ''), '-')
            end
        ) as grouping,
        coalesce(nullif(histori_manja, ''),
            case
                when tgl_manja is null then '-'
                when tgl_manja = current_date then 'MANJA HI'
                when tgl_manja = current_date + 1 then 'MANJA +'
                when tgl_manja = current_date + 2 then 'MANJA ++'
                when tgl_manja < current_date then 'LEWAT MANJA'
                else 'MANJA +++'
            end
        ) as histori_manja,
        coalesce(nullif(raw_object->>'UMUR RE', ''),
            case
                when tgl_re is null then '-'
                when current_date - tgl_re <= 1 then '0-1 Hari'
                when current_date - tgl_re <= 3 then '1-3 Hari'
                when current_date - tgl_re <= 7 then '4-7 Hari'
                else '> 7 Hari'
            end
        ) as umur_re,
        coalesce(nullif(raw_object->>'JAM RE', ''),
            case
                when tgl_re is null then '-'
                else 'RE PAGI'
            end
        ) as jam_re,
        coalesce(nullif(sc_order, ''), nullif(raw_object->>'SC ORDER', ''), '') as sc_order,
        coalesce(nullif(transaksi, ''), '-') as transaksi,
        case
            when coalesce(odp, '') = '' then ''
            else split_part(odp, ' ', 1)
        end as odp_clean
    from {schema}.kpro_endstated_branch_rows
    where source = 'gsheet:ENDSTATED_BRANCH'
)
"""


def _first_non_empty(raw: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = str(raw.get(key) or "").strip()
        if value:
            return value
    return ""


def _normalize_kpro_header(value: Any, index: int) -> str:
    text = str(value or "").strip()
    return text or f"column_{index}"


def _build_kpro_raw_objects(values: list[list[Any]], *, max_rows: int | None = None) -> list[tuple[int, dict[str, Any]]]:
    rows = values or []
    if not rows:
        return []
    headers = [_normalize_kpro_header(cell, index) for index, cell in enumerate(rows[0], start=1)]
    data_rows = rows[1:]
    if max_rows is not None:
        data_rows = data_rows[: max(0, int(max_rows))]
    objects: list[tuple[int, dict[str, Any]]] = []
    for row_number, raw_row in enumerate(data_rows, start=2):
        row_values = [str(cell or "") for cell in raw_row]
        padded = row_values + [""] * max(0, len(headers) - len(row_values))
        raw_object = {
            headers[index]: padded[index]
            for index in range(min(len(headers), len(padded)))
        }
        if any(str(value or "").strip() for value in raw_object.values()):
            objects.append((row_number, raw_object))
    return objects


def _deduplicate_kpro_normalized_rows(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """Keep one row per snapshot key; later sheet rows override earlier duplicates."""
    rows_by_key: dict[str, tuple[Any, ...]] = {}
    for row in rows:
        rows_by_key[str(row[0])] = row
    return list(rows_by_key.values())


def upsert_kpro_endstated_branch_rows(
    values: list[list[Any]],
    *,
    run_id: int | None = None,
    source: str = "",
    max_rows: int | None = None,
    replace_source_snapshot: bool = False,
) -> int:
    if not is_write_enabled():
        return 0

    raw_rows = _build_kpro_raw_objects(values, max_rows=max_rows)
    if not raw_rows:
        return 0

    schema = _schema_name()
    sto_service_map: dict[str, str] = {}
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql.SQL("select sto2, service_area from {}.kpro_sto_mapping").format(sql.Identifier(schema)))
                sto_service_map = {
                    str(row[0] or "").strip().upper(): str(row[1] or "").strip()
                    for row in cur.fetchall()
                    if str(row[0] or "").strip() and str(row[1] or "").strip()
                }
    except Exception:
        sto_service_map = {}

    normalized: list[tuple[Any, ...]] = []
    for row_number, raw in raw_rows:
        wonum = _first_non_empty(raw, "WONUM", "WO NUM", "WO")
        sc_order = _first_non_empty(raw, "SC ORDER", "SCORDERNO", "SC_ORDER")
        row_key = wonum or sc_order
        if not row_key:
            row_key_source = json.dumps(raw, ensure_ascii=False, sort_keys=True)
            row_key = hashlib.md5(row_key_source.encode("utf-8")).hexdigest()

        branch = _first_non_empty(raw, "BRANCH", "REGIONAL BARU", "REGIONAL_TIF")
        sub_branch = _first_non_empty(raw, "SUB BRANCH", "DATEL BARU", "DATEL LAMA")
        sto2 = _first_non_empty(raw, "STO2", "STO")
        raw_service_area = _first_non_empty(raw, "SERVICE AREA", "DISTRICT_TIF")
        service_area = sto_service_map.get(sto2.upper()) or raw_service_area
        if not service_area:
            sub_upper = sub_branch.upper()
            if sub_upper == "BARITO KAPUAS":
                service_area = "SA MUARA TEWEH"
            elif sub_upper == "PALANGKARAYA":
                service_area = "SA PALANGKARAYA"
        normalized.append(
            (
                row_key,
                int(run_id) if run_id else None,
                source or None,
                int(row_number),
                branch or None,
                sub_branch or None,
                service_area or None,
                sto2 or None,
                _first_non_empty(raw, "AREA", "TERRITORY_TIF", "DISTRICT BARU", "DISTRICT LAMA") or None,
                _first_non_empty(raw, "TRANSAKSI", "CRM TYPE") or None,
                wonum or None,
                sc_order or None,
                _first_non_empty(raw, "ODP", "ODP_NAME") or None,
                _first_non_empty(raw, "STATUS") or None,
                _first_non_empty(raw, "ERRORCODE") or None,
                _first_non_empty(raw, "SUBERRORCODE") or None,
                _first_non_empty(raw, "GROUP STATUS") or None,
                _first_non_empty(raw, "HISTORI MANJA") or None,
                _first_non_empty(raw, "PRODUCT") or None,
                _first_non_empty(raw, "CHIEF_NAME", "TEKNISI", "NAMA TEKNISI", "NAMA TEAM") or None,
                _parse_kpro_date(_first_non_empty(raw, "TGL RE", "DATECREATED")),
                _parse_kpro_date(_first_non_empty(raw, "TGL UPDATE", "TGL_PI_AKHIR", "TGL_PI_AWAL", "STATUSDATE")),
                _parse_kpro_date(_first_non_empty(raw, "TGL MANJA", "TGL_MANJA")),
                _json_dump(raw),
            )
        )

    # Satu snapshot Google Sheet dapat memuat WONUM/SC Order yang sama lebih
    # dari sekali. Upsert lama secara efektif memenangkan baris terakhir, tetapi
    # COPY ke tabel temporary ber-primary-key gagal sebelum upsert dijalankan.
    # Pertahankan perilaku last-row-wins sambil memastikan row_key unik.
    normalized = _deduplicate_kpro_normalized_rows(normalized)

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select set_config('statement_timeout', %s, true)",
                (str(max(_env_int("DB_BULK_STATEMENT_TIMEOUT_SECONDS", 180000), 180000)),),
            )
            if replace_source_snapshot and source:
                cur.execute(
                    """
                    create temporary table kpro_snapshot_keys (
                        row_key text primary key
                    ) on commit drop
                    """
                )
                with cur.copy("copy kpro_snapshot_keys (row_key) from stdin") as copy:
                    for row in normalized:
                        copy.write_row((row[0],))
            cur.executemany(
                sql.SQL(
                    """
                    insert into {}.kpro_endstated_branch_rows (
                        row_key, run_id, source, row_number, branch, sub_branch, service_area, sto2,
                        area, transaksi, wonum, sc_order, odp, status, errorcode, suberrorcode,
                        group_status, histori_manja, product, technician_name,
                        tgl_re, tgl_update, tgl_manja, raw_object
                    )
                    values (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    on conflict (row_key) do update set
                        run_id = coalesce(excluded.run_id, {}.kpro_endstated_branch_rows.run_id),
                        source = coalesce(excluded.source, {}.kpro_endstated_branch_rows.source),
                        row_number = coalesce(excluded.row_number, {}.kpro_endstated_branch_rows.row_number),
                        branch = coalesce(excluded.branch, {}.kpro_endstated_branch_rows.branch),
                        sub_branch = coalesce(excluded.sub_branch, {}.kpro_endstated_branch_rows.sub_branch),
                        service_area = coalesce(excluded.service_area, {}.kpro_endstated_branch_rows.service_area),
                        sto2 = coalesce(excluded.sto2, {}.kpro_endstated_branch_rows.sto2),
                        area = coalesce(excluded.area, {}.kpro_endstated_branch_rows.area),
                        transaksi = coalesce(excluded.transaksi, {}.kpro_endstated_branch_rows.transaksi),
                        wonum = coalesce(excluded.wonum, {}.kpro_endstated_branch_rows.wonum),
                        sc_order = coalesce(excluded.sc_order, {}.kpro_endstated_branch_rows.sc_order),
                        odp = coalesce(excluded.odp, {}.kpro_endstated_branch_rows.odp),
                        status = coalesce(excluded.status, {}.kpro_endstated_branch_rows.status),
                        errorcode = coalesce(excluded.errorcode, {}.kpro_endstated_branch_rows.errorcode),
                        suberrorcode = coalesce(excluded.suberrorcode, {}.kpro_endstated_branch_rows.suberrorcode),
                        group_status = coalesce(excluded.group_status, {}.kpro_endstated_branch_rows.group_status),
                        histori_manja = coalesce(excluded.histori_manja, {}.kpro_endstated_branch_rows.histori_manja),
                        product = coalesce(excluded.product, {}.kpro_endstated_branch_rows.product),
                        technician_name = coalesce(excluded.technician_name, {}.kpro_endstated_branch_rows.technician_name),
                        tgl_re = coalesce(excluded.tgl_re, {}.kpro_endstated_branch_rows.tgl_re),
                        tgl_update = coalesce(excluded.tgl_update, {}.kpro_endstated_branch_rows.tgl_update),
                        tgl_manja = coalesce(excluded.tgl_manja, {}.kpro_endstated_branch_rows.tgl_manja),
                        raw_object = excluded.raw_object,
                        updated_at = now()
                    where excluded.raw_object is distinct from {}.kpro_endstated_branch_rows.raw_object
                    """
                ).format(*([sql.Identifier(schema)] * 26)),
                normalized,
            )
            if replace_source_snapshot and source:
                cur.execute(
                    sql.SQL(
                        """
                        delete from {}.kpro_endstated_branch_rows stored
                        where stored.source = %s
                          and not exists (
                              select 1
                              from kpro_snapshot_keys current_snapshot
                              where current_snapshot.row_key = stored.row_key
                          )
                        """
                    ).format(sql.Identifier(schema)),
                    (source,),
                )
    return len(normalized)


def fetch_kpro_endstated_order_mapping() -> list[dict[str, Any]]:
    """Return order mappings plus the lightweight PostgreSQL ODC area master."""
    if not is_read_enabled():
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select wonum, sc_order, odp, branch, sub_branch, service_area, sto2, area,
                           status, product, transaksi, updated_at
                    from {}.kpro_endstated_branch_rows
                    where source = 'gsheet:ENDSTATED_BRANCH'
                    union all
                    select '' as wonum, '' as sc_order, odc as odp,
                           'BRANCH PALANGKARAYA' as branch, '' as sub_branch,
                           case
                               when split_part(odc, '-', 1) in ('AMP','BNT','MTW','KKP','PPS','TML','PRC') then 'SA MUARA TEWEH'
                               when split_part(odc, '-', 1) in ('KKN','KRI','KSO','PLK','PYM') then 'SA PALANGKARAYA'
                               else ''
                           end as service_area,
                           split_part(odc, '-', 1) as sto2, area,
                           '' as status, '' as product, 'ODC_MASTER' as transaksi, updated_at
                    from {}.kpro_odc_area_mapping
                    """
                ).format(sql.Identifier(schema), sql.Identifier(schema))
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def get_latest_success_integration_run(integration: str) -> dict[str, Any] | None:
    rows = fetch_integration_runs(integration=integration, status="SUCCESS", limit=1)
    return rows[0] if rows else None


def _filter_values(value: str | list[str] | tuple[str, ...] | None) -> list[str]:
    raw_values = value if isinstance(value, (list, tuple)) else [value]
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_value in raw_values:
        text = str(raw_value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
    return cleaned


def _merge_totals(rows: list[dict[str, Any]], numeric_keys: list[str], label_key: str = "service_area") -> list[dict[str, Any]]:
    if not rows:
        return rows
    total_row: dict[str, Any] = {key: "" for key in rows[0].keys()}
    total_row[label_key] = "TOTAL"
    for key in numeric_keys:
        total_row[key] = sum(int(row.get(key) or 0) for row in rows)
    return [*rows, total_row]


def fetch_kpro_kendala_overview(
    *,
    branch: str | list[str] | tuple[str, ...] = "",
    service_area: str | list[str] | tuple[str, ...] = "",
    sto2: str | list[str] | tuple[str, ...] = "",
    validation: str | list[str] | tuple[str, ...] = ("WORKFAIL", "CANCLWORK"),
    crm_type: str | list[str] | tuple[str, ...] = ("NEW SALES",),
    report_date: str = "",
) -> dict[str, Any]:
    if not is_read_enabled():
        return {"summary": {}, "groups": {"kendala_by_area": []}, "filters": {}}

    schema = _schema_name()
    branch_filter = _filter_values(branch)
    service_area_filter = _filter_values(service_area)
    sto2_filter = _filter_values(sto2)
    validation_filter = _filter_values(validation) or ["WORKFAIL", "CANCLWORK"]
    crm_type_filter = _filter_values(crm_type) or ["NEW SALES"]
    selected_date = str(report_date or "").strip()

    spatial_parts: list[sql.SQL] = []
    spatial_params: list[Any] = []
    if branch_filter:
        spatial_parts.append(sql.SQL("coalesce(branch, '-') = any(%s)"))
        spatial_params.append(branch_filter)
    if service_area_filter:
        spatial_parts.append(sql.SQL("coalesce(service_area, '-') = any(%s)"))
        spatial_params.append(service_area_filter)
    if sto2_filter:
        spatial_parts.append(sql.SQL("coalesce(sto2, '-') = any(%s)"))
        spatial_params.append(sto2_filter)

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "select exists(select 1 from {}.kpro_endstated_branch_rows "
                    "where source = %s limit 1)"
                ).format(sql.Identifier(schema)),
                ("gsheet:ENDSTATED_BRANCH",),
            )
            if bool(cur.fetchone()[0]):
                spatial_parts.append(sql.SQL("source = %s"))
                spatial_params.append("gsheet:ENDSTATED_BRANCH")

            spatial_clause = sql.SQL("")
            if spatial_parts:
                spatial_clause = sql.SQL(" where ") + sql.SQL(" and ").join(spatial_parts)
            where_prefix = sql.SQL("and") if spatial_parts else sql.SQL("where")

            cur.execute(
                sql.SQL(
                    """
                    with kendala_source as (
                        select
                            coalesce(nullif(branch, ''), '-')::text as branch,
                            coalesce(nullif(service_area, ''), '-')::text as service_area,
                            coalesce(nullif(sto2, ''), '-')::text as sto2,
                            upper(coalesce(nullif(suberrorcode, ''), '-'))::text as kendala,
                            case
                                when upper(coalesce(suberrorcode, '')) in
                                    ('BATAL', 'SALAH TAGGING', 'DOUBLE INPUT', 'GANTI PAKET', 'PENDING', 'KENDALA IZIN')
                                then 'KENDALA PELANGGAN'
                                else 'KENDALA TEKNIK'
                            end as kendala_group
                        from {schema}.kpro_endstated_branch_rows
                        {spatial_clause}
                          {where_prefix} transaksi = any(%s)
                          and status = any(%s)
                          and tgl_update = coalesce(%s::date, current_date)
                          and upper(coalesce(suberrorcode, '')) in (
                              'KENDALA JALUR/RUTE TARIKAN', 'ODP JAUH', 'ODP FULL', 'CROSS JALAN',
                              'TIANG', 'TIDAK ADA ODP', 'ODP BELUM GO LIVE', 'ODP RUSAK',
                              'ODP RETI', 'KENDALA IKR/IKG', 'ODP LOSS',
                              'BATAL', 'SALAH TAGGING', 'DOUBLE INPUT', 'GANTI PAKET', 'PENDING', 'KENDALA IZIN'
                          )
                    ),
                    detail as (
                        select
                            branch,
                            service_area,
                            sto2,
                            kendala_group,
                            kendala,
                            count(*)::int as total
                        from kendala_source
                        group by 1, 2, 3, 4, 5
                        having count(*) > 0
                    ),
                    group_totals as (
                        select
                            branch,
                            service_area,
                            sto2,
                            kendala_group,
                            kendala_group as kendala,
                            sum(total)::int as total,
                            true as is_group_total,
                            1 as sort_order
                        from detail
                        group by 1, 2, 3, 4
                    ),
                    rows as (
                        select
                            branch, service_area, sto2, kendala_group, kendala,
                            total, false as is_group_total, 2 as sort_order
                        from detail
                        union all
                        select * from group_totals
                    )
                    select
                        branch, service_area, sto2, kendala_group, kendala,
                        total, is_group_total
                    from rows
                    order by
                        service_area,
                        sto2,
                        case kendala_group when 'KENDALA TEKNIK' then 1 when 'KENDALA PELANGGAN' then 2 else 3 end,
                        sort_order,
                        total desc,
                        kendala
                    """
                ).format(
                    schema=sql.Identifier(schema),
                    spatial_clause=spatial_clause,
                    where_prefix=where_prefix,
                ),
                [*spatial_params, crm_type_filter, validation_filter, selected_date or None],
            )
            columns = [desc.name for desc in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]

            teknik_total = sum(
                int(row.get("total") or 0)
                for row in rows
                if row.get("is_group_total") and row.get("kendala_group") == "KENDALA TEKNIK"
            )
            pelanggan_total = sum(
                int(row.get("total") or 0)
                for row in rows
                if row.get("is_group_total") and row.get("kendala_group") == "KENDALA PELANGGAN"
            )
            kendala_total = teknik_total + pelanggan_total

            # DASHBOARD REPORT!AT16 counts the current STARTWORK balance and
            # intentionally has no date condition.
            cur.execute(
                sql.SQL(
                    """
                    select count(*)::int
                    from {schema}.kpro_endstated_branch_rows
                    {spatial_clause}
                      {where_prefix} transaksi = any(%s)
                      and status = 'STARTWORK'
                    """
                ).format(
                    schema=sql.Identifier(schema),
                    spatial_clause=spatial_clause,
                    where_prefix=where_prefix,
                ),
                [*spatial_params, crm_type_filter],
            )
            order_base = int(cur.fetchone()[0] or 0)

    return {
        "summary": {
            "kendala_teknik_total": teknik_total,
            "kendala_pelanggan_total": pelanggan_total,
            "kendala_total": kendala_total,
            "kendala_order_base": order_base,
            "kendala_order_percent": round(kendala_total / order_base * 100, 2)
            if order_base
            else 0,
        },
        "groups": {"kendala_by_area": rows},
        "filters": {
            "branch": branch_filter,
            "service_area": service_area_filter,
            "sto2": sto2_filter,
            "validation": validation_filter,
            "crm_type": crm_type_filter,
            "report_date": [selected_date] if selected_date else [],
        },
    }


def fetch_kpro_analysis_overview(
    *,
    run_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
    search: str = "",
    branch: str | list[str] | tuple[str, ...] = "",
    service_area: str | list[str] | tuple[str, ...] = "",
    sto2: str | list[str] | tuple[str, ...] = "",
    tgl_re: str | list[str] | tuple[str, ...] = "",
    tgl_re_start: str | list[str] | tuple[str, ...] = "",
    tgl_re_end: str | list[str] | tuple[str, ...] = "",
    validation: str | list[str] | tuple[str, ...] = "",
    crm_type: str | list[str] | tuple[str, ...] = "",
) -> dict[str, Any]:
    if not is_read_enabled():
        return {"run": None, "summary": {}, "groups": {}, "rows": [], "total": 0}

    schema = _schema_name()
    run = get_integration_run(run_id) if run_id else get_latest_success_integration_run("KPRO")
    safe_limit = max(25, min(int(limit), 500))
    safe_offset = max(0, int(offset))
    search_text = str(search or "").strip()
    filter_parts: list[sql.SQL] = []
    filter_params: list[Any] = []
    non_date_filter_parts: list[sql.SQL] = []
    non_date_filter_params: list[Any] = []
    daily_history_filter_parts: list[sql.SQL] = []
    daily_history_filter_params: list[Any] = []
    kendala_history_filter_parts: list[sql.SQL] = []
    kendala_history_filter_params: list[Any] = []
    if search_text:
        search_clause = sql.SQL(
            "(raw_object::text ilike %s or coalesce(wonum, '') ilike %s or coalesce(technician_name, '') ilike %s or coalesce(technician_nik, '') ilike %s)"
        )
        history_search_clause = sql.SQL(
            "(raw_object::text ilike %s or coalesce(wonum, '') ilike %s or coalesce(technician_name, '') ilike %s or coalesce(raw_object->>'CHIEF_CODE', '') ilike %s)"
        )
        search_params = [f"%{search_text}%", f"%{search_text}%", f"%{search_text}%", f"%{search_text}%"]
        filter_parts.append(search_clause)
        non_date_filter_parts.append(search_clause)
        daily_history_filter_parts.append(history_search_clause)
        filter_params.extend(search_params)
        non_date_filter_params.extend(search_params)
        daily_history_filter_params.extend(search_params)

    branch_filter = _filter_values(branch)
    service_area_filter = _filter_values(service_area)
    sto2_filter = _filter_values(sto2)
    tgl_re_filter = _filter_values(tgl_re)
    tgl_re_start_filter = _filter_values(tgl_re_start)
    tgl_re_end_filter = _filter_values(tgl_re_end)
    validation_filter = _filter_values(validation)
    crm_type_filter = _filter_values(crm_type)
    start_date_filter = tgl_re_start_filter[0] if tgl_re_start_filter else ""
    end_date_filter = tgl_re_end_filter[0] if tgl_re_end_filter else (tgl_re_filter[0] if tgl_re_filter else "")
    if branch_filter:
        clause = sql.SQL("coalesce(branch, '-') = any(%s)")
        filter_parts.append(clause)
        non_date_filter_parts.append(clause)
        daily_history_filter_parts.append(clause)
        kendala_history_filter_parts.append(clause)
        filter_params.append(branch_filter)
        non_date_filter_params.append(branch_filter)
        daily_history_filter_params.append(branch_filter)
        kendala_history_filter_params.append(branch_filter)
    if service_area_filter:
        clause = sql.SQL("coalesce(service_area, '-') = any(%s)")
        filter_parts.append(clause)
        non_date_filter_parts.append(clause)
        daily_history_filter_parts.append(clause)
        kendala_history_filter_parts.append(clause)
        filter_params.append(service_area_filter)
        non_date_filter_params.append(service_area_filter)
        daily_history_filter_params.append(service_area_filter)
        kendala_history_filter_params.append(service_area_filter)
    if sto2_filter:
        clause = sql.SQL("coalesce(sto2, '-') = any(%s)")
        filter_parts.append(clause)
        non_date_filter_parts.append(clause)
        daily_history_filter_parts.append(clause)
        kendala_history_filter_parts.append(clause)
        filter_params.append(sto2_filter)
        non_date_filter_params.append(sto2_filter)
        daily_history_filter_params.append(sto2_filter)
        kendala_history_filter_params.append(sto2_filter)
    validation_upper = {item.upper() for item in validation_filter}
    detail_date_column = "tgl_pi_ts" if validation_upper == {"COMPWORK"} else "datecreated_ts"
    if start_date_filter:
        filter_parts.append(sql.SQL("{}::date >= %s::date").format(sql.Identifier(detail_date_column)))
        filter_params.append(start_date_filter)
    if end_date_filter:
        filter_parts.append(sql.SQL("{}::date <= %s::date").format(sql.Identifier(detail_date_column)))
        filter_params.append(end_date_filter)
    if validation_filter:
        expanded_validation_filter = list(validation_filter)
        if "STARTWORK" in {item.upper() for item in validation_filter} and "ODP VALIDASI" not in expanded_validation_filter:
            expanded_validation_filter.append("ODP VALIDASI")
        clause = sql.SQL("coalesce(validation, '-') = any(%s)")
        filter_parts.append(clause)
        non_date_filter_parts.append(clause)
        filter_params.append(expanded_validation_filter)
        non_date_filter_params.append(expanded_validation_filter)
        daily_history_filter_parts.append(sql.SQL("coalesce(status, '-') = any(%s)"))
        daily_history_filter_params.append(expanded_validation_filter)
    if crm_type_filter:
        clause = sql.SQL("coalesce(transaksi, '-') = any(%s)")
        filter_parts.append(clause)
        non_date_filter_parts.append(clause)
        daily_history_filter_parts.append(clause)
        filter_params.append(crm_type_filter)
        non_date_filter_params.append(crm_type_filter)
        daily_history_filter_params.append(crm_type_filter)

    filter_clause = sql.SQL("")
    if filter_parts:
        filter_clause = sql.SQL(" where ") + sql.SQL(" and ").join(filter_parts)
    non_date_filter_clause = sql.SQL("")
    if non_date_filter_parts:
        non_date_filter_clause = sql.SQL(" where ") + sql.SQL(" and ").join(non_date_filter_parts)
    daily_history_filter_clause = sql.SQL("")
    if daily_history_filter_parts:
        daily_history_filter_clause = sql.SQL(" where ") + sql.SQL(" and ").join(daily_history_filter_parts)
    kendala_history_filter_clause = sql.SQL("")
    if kendala_history_filter_parts:
        kendala_history_filter_clause = sql.SQL(" where ") + sql.SQL(" and ").join(kendala_history_filter_parts)

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select exists(select 1 from {}.kpro_endstated_branch_rows where source = %s limit 1)").format(
                    sql.Identifier(schema)
                ),
                ("gsheet:ENDSTATED_BRANCH",),
            )
            use_history_source = bool(cur.fetchone()[0])
            if not use_history_source and not run:
                return {"run": None, "summary": {}, "groups": {}, "rows": [], "total": 0}
            quoted_schema = '"' + schema.replace('"', '""') + '"'
            if use_history_source:
                cte = sql.SQL(KPRO_HISTORY_PROCESSED_CTE.replace("{schema}", quoted_schema))
                cte_params: list[Any] = []
                if daily_history_filter_parts:
                    daily_history_filter_clause = daily_history_filter_clause + sql.SQL(" and source = %s")
                else:
                    daily_history_filter_clause = sql.SQL(" where source = %s")
                daily_history_filter_params = [*daily_history_filter_params, "gsheet:ENDSTATED_BRANCH"]
                if kendala_history_filter_parts:
                    kendala_history_filter_clause = kendala_history_filter_clause + sql.SQL(" and source = %s")
                else:
                    kendala_history_filter_clause = sql.SQL(" where source = %s")
                kendala_history_filter_params = [*kendala_history_filter_params, "gsheet:ENDSTATED_BRANCH"]
            else:
                cte = sql.SQL(KPRO_PROCESSED_CTE.replace("{schema}", quoted_schema))
                cte_params = [int(run["id"])]
            kendala_where_prefix = sql.SQL("and") if (use_history_source or kendala_history_filter_parts) else sql.SQL("where")
            cur.execute(sql.SQL("drop table if exists kpro_processed_tmp"))
            cur.execute(sql.SQL("drop table if exists kpro_filtered_tmp"))
            cur.execute(
                sql.SQL("create temp table kpro_processed_tmp on commit drop as ")
                + cte
                + sql.SQL("select * from processed"),
                cte_params,
            )
            cur.execute(
                sql.SQL("create temp table kpro_filtered_tmp on commit drop as select * from kpro_processed_tmp")
                + filter_clause,
                filter_params,
            )
            cur.execute(
                sql.SQL("create temp table kpro_daily_filter_tmp on commit drop as select * from kpro_processed_tmp")
                + non_date_filter_clause,
                non_date_filter_params,
            )
            option_queries = {
                "branches": "select distinct coalesce(branch, '-') as value from kpro_processed_tmp order by value",
                "service_areas": "select distinct coalesce(service_area, '-') as value from kpro_processed_tmp order by value",
                "tgl_re": """
                    select distinct datecreated_ts::date::text as value
                    from kpro_processed_tmp
                    where datecreated_ts is not null
                    order by value desc
                    limit 60
                """,
                "validations": "select distinct coalesce(validation, '-') as value from kpro_processed_tmp order by value",
                "crm_types": "select distinct coalesce(transaksi, '-') as value from kpro_processed_tmp order by value",
            }
            filter_options: dict[str, list[str]] = {}
            for key, query_text in option_queries.items():
                cur.execute(sql.SQL(query_text))
                filter_options[key] = [str(row[0]) for row in cur.fetchall() if row and row[0] is not None]
            sto_option_parts: list[sql.SQL] = []
            sto_option_params: list[Any] = []
            if branch_filter:
                sto_option_parts.append(sql.SQL("coalesce(branch, '-') = any(%s)"))
                sto_option_params.append(branch_filter)
            if service_area_filter:
                sto_option_parts.append(sql.SQL("coalesce(service_area, '-') = any(%s)"))
                sto_option_params.append(service_area_filter)
            sto_option_clause = sql.SQL("")
            if sto_option_parts:
                sto_option_clause = sql.SQL(" where ") + sql.SQL(" and ").join(sto_option_parts)
            cur.execute(
                sql.SQL("select distinct coalesce(sto2, '-') as value from kpro_processed_tmp")
                + sto_option_clause
                + sql.SQL(" order by value"),
                sto_option_params,
            )
            filter_options["sto2"] = [str(row[0]) for row in cur.fetchall() if row and row[0] is not None]

            cur.execute(
                sql.SQL(
                    """
                    select
                        count(*)::int as total,
                        count(*) filter (where status = 'COMPWORK')::int as complete_total,
                        count(*) filter (where status = 'STARTWORK')::int as startwork_total,
                        count(*) filter (where histori_manja = 'LEWAT MANJA')::int as lewat_manja_total,
                        count(*) filter (where transaksi = 'NEW SALES')::int as new_sales_total,
                        count(*) filter (where status_progress ilike 'KENDALA%%')::int as kendala_total,
                        count(*) filter (where grouping = 'ANTRIAN PROGRES')::int as antrian_total
                    from kpro_filtered_tmp
                    """
                ),
            )
            summary_cols = [desc.name for desc in cur.description]
            summary = dict(zip(summary_cols, cur.fetchone() or []))

            group_queries = {
                "by_sto": """
                    select coalesce(sto2, '-') as label,
                           coalesce(service_area, '-') as sub_label,
                           count(*)::int as total,
                           count(*) filter (where status = 'COMPWORK')::int as complete_total,
                           count(*) filter (where histori_manja = 'LEWAT MANJA')::int as lewat_manja_total
                    from filtered
                    group by 1, 2
                    order by total desc, label asc
                    limit 30
                """,
                "by_histori_manja": """
                    select histori_manja as label, count(*)::int as total
                    from filtered
                    group by 1
                    order by total desc, label asc
                """,
                "by_jam_re": """
                    select jam_re as label, count(*)::int as total
                    from filtered
                    group by 1
                    order by case jam_re when 'RE PAGI' then 1 when 'RE SIANG' then 2 when 'RE SORE' then 3 else 4 end
                """,
                "by_transaksi": """
                    select transaksi as label, count(*)::int as total
                    from filtered
                    group by 1
                    order by total desc, label asc
                """,
                "by_status_progress": """
                    select status_progress as label, grouping as sub_label, count(*)::int as total
                    from filtered
                    group by 1, 2
                    order by total desc, label asc
                    limit 30
                """,
                "pivot_histori_manja": """
                    with detail as (
                        select
                            coalesce(nullif(branch, ''), '-') as branch,
                            coalesce(nullif(service_area, ''), '-') as service_area,
                            coalesce(nullif(sto2, ''), '-') as sto2,
                            coalesce(nullif(area, ''), '-') as area,
                            count(*) filter (where histori_manja = 'LEWAT MANJA')::int as lewat_manja,
                            count(*) filter (where histori_manja = 'MANJA +')::int as manja_plus,
                            count(*) filter (where histori_manja = 'MANJA ++')::int as manja_plus_plus,
                            count(*) filter (where histori_manja = 'MANJA +++')::int as manja_plus_plus_plus,
                            count(*) filter (where histori_manja = 'MANJA HI')::int as manja_hi,
                            count(*)::int as total,
                            false as is_total,
                            'detail'::text as row_type,
                            1 as sort_order
                        from filtered
                        group by 1, 2, 3, 4
                    ),
                    selection_total as (
                        select
                            branch,
                            service_area || ' Total' as service_area,
                            ''::text as sto2,
                            ''::text as area,
                            sum(lewat_manja)::int as lewat_manja,
                            sum(manja_plus)::int as manja_plus,
                            sum(manja_plus_plus)::int as manja_plus_plus,
                            sum(manja_plus_plus_plus)::int as manja_plus_plus_plus,
                            sum(manja_hi)::int as manja_hi,
                            sum(total)::int as total,
                            true as is_total,
                            'selection_total'::text as row_type,
                            2 as sort_order
                        from detail
                        group by branch, service_area
                    ),
                    branch_total as (
                        select
                            branch || ' Total' as branch,
                            ''::text as service_area,
                            ''::text as sto2,
                            ''::text as area,
                            sum(lewat_manja)::int as lewat_manja,
                            sum(manja_plus)::int as manja_plus,
                            sum(manja_plus_plus)::int as manja_plus_plus,
                            sum(manja_plus_plus_plus)::int as manja_plus_plus_plus,
                            sum(manja_hi)::int as manja_hi,
                            sum(total)::int as total,
                            true as is_total,
                            'branch_total'::text as row_type,
                            3 as sort_order
                        from detail
                        group by branch
                    ),
                    grand_total as (
                        select
                            'Grand Total'::text as branch,
                            ''::text as service_area,
                            ''::text as sto2,
                            ''::text as area,
                            sum(lewat_manja)::int as lewat_manja,
                            sum(manja_plus)::int as manja_plus,
                            sum(manja_plus_plus)::int as manja_plus_plus,
                            sum(manja_plus_plus_plus)::int as manja_plus_plus_plus,
                            sum(manja_hi)::int as manja_hi,
                            sum(total)::int as total,
                            true as is_total,
                            'grand_total'::text as row_type,
                            4 as sort_order
                        from detail
                    ),
                    rows as (
                        select * from detail
                        union all select * from selection_total
                        union all select * from branch_total
                        union all select * from grand_total
                    )
                    select
                        branch,
                        service_area,
                        sto2,
                        area,
                        lewat_manja,
                        manja_plus,
                        manja_plus_plus,
                        manja_plus_plus_plus,
                        manja_hi,
                        total,
                        is_total,
                        row_type
                    from rows
                    order by
                        case when row_type = 'grand_total' then chr(255) else coalesce(nullif(replace(branch, ' Total', ''), ''), chr(255)) end,
                        coalesce(nullif(replace(service_area, ' Total', ''), ''), chr(255)),
                        sort_order,
                        sto2,
                        area
                    limit 1000
                """,
                "pivot_jam_re": """
                    select
                        coalesce(service_area, '-') as service_area,
                        coalesce(sto2, '-') as sto2,
                        coalesce(area, '-') as area,
                        count(*) filter (where jam_re = 'RE PAGI')::int as re_pagi,
                        count(*) filter (where jam_re = 'RE SIANG')::int as re_siang,
                        count(*) filter (where jam_re = 'RE SORE')::int as re_sore,
                        count(*)::int as total
                    from filtered
                    group by 1, 2, 3
                    order by service_area asc, sto2 asc, area asc
                    limit 200
                """,
                "top_sto_startwork": """
                    select
                        coalesce(sto2, '-') as label,
                        count(*)::int as total
                    from filtered
                    where status = 'STARTWORK'
                    group by 1
                    order by total desc, label asc
                    limit 3
                """,
                "top_ps_teknisi": """
                    select
                        nullif(technician_name, '') as label,
                        count(*)::int as total
                    from filtered
                    where status = 'COMPWORK'
                      and nullif(technician_name, '') is not null
                    group by label
                    order by total desc, label asc
                    limit 3
                """,
            }
            groups: dict[str, list[dict[str, Any]]] = {}
            for key, query_text in group_queries.items():
                cur.execute(sql.SQL(query_text.replace("from filtered", "from kpro_filtered_tmp")))
                columns = [desc.name for desc in cur.description]
                groups[key] = [dict(zip(columns, row)) for row in cur.fetchall()]

            daily_start_date = start_date_filter or None
            daily_end_date = end_date_filter or None
            cur.execute(
                sql.SQL(
                    """
                    with daily_source as (
                        select
                            coalesce(nullif(branch, ''), '-')::text as branch,
                            coalesce(nullif(service_area, ''), '-')::text as service_area,
                            coalesce(nullif(sto2, ''), '-')::text as sto2,
                            coalesce(nullif(transaksi, ''), '-')::text as transaksi,
                            coalesce(nullif(status, ''), '-')::text as status,
                            tgl_re,
                            tgl_update
                        from {schema}.kpro_endstated_branch_rows
                        {daily_history_filter_clause}
                    ),
                    daily_keys as (
                        select distinct
                            coalesce(nullif(branch, ''), '-')::text as branch,
                            coalesce(nullif(service_area, ''), '-')::text as selection,
                            coalesce(nullif(sto2, ''), '-')::text as sto2
                        from daily_source
                        where (
                            transaksi = 'NEW SALES'
                            and tgl_re >= coalesce(%s::date, current_date)
                            and tgl_re <= coalesce(%s::date, current_date)
                        )
                        or (
                            transaksi = 'NEW SALES'
                            and status = 'COMPWORK'
                            and tgl_update >= coalesce(%s::date, current_date)
                            and tgl_update <= coalesce(%s::date, current_date)
                        )
                    ),
                    re_agg as (
                        select
                            coalesce(nullif(branch, ''), '-')::text as branch,
                            coalesce(nullif(service_area, ''), '-')::text as selection,
                            coalesce(nullif(sto2, ''), '-')::text as sto2,
                            count(*)::int as re_total
                        from daily_source
                        where transaksi = 'NEW SALES'
                          and tgl_re >= coalesce(%s::date, current_date)
                          and tgl_re <= coalesce(%s::date, current_date)
                        group by 1, 2, 3
                    ),
                    ps_agg as (
                        select
                            coalesce(nullif(branch, ''), '-')::text as branch,
                            coalesce(nullif(service_area, ''), '-')::text as selection,
                            coalesce(nullif(sto2, ''), '-')::text as sto2,
                            count(*)::int as ps_total
                        from daily_source
                        where transaksi = 'NEW SALES'
                          and status = 'COMPWORK'
                          and tgl_update >= coalesce(%s::date, current_date)
                          and tgl_update <= coalesce(%s::date, current_date)
                        group by 1, 2, 3
                    ),
                    detail as (
                        select
                            keys.branch,
                            keys.selection,
                            keys.sto2,
                            coalesce(re_agg.re_total, 0)::int as re_total,
                            coalesce(ps_agg.ps_total, 0)::int as ps_total
                        from daily_keys keys
                        left join re_agg
                            on re_agg.branch = keys.branch
                           and re_agg.selection = keys.selection
                           and re_agg.sto2 = keys.sto2
                        left join ps_agg
                            on ps_agg.branch = keys.branch
                           and ps_agg.selection = keys.selection
                           and ps_agg.sto2 = keys.sto2
                    ),
                    detail_visible as (
                        select *
                        from detail
                        where re_total > 0 or ps_total > 0
                    ),
                    rows as (
                        select
                            branch,
                            selection,
                            sto2,
                            re_total,
                            ps_total,
                            false as is_total,
                            'detail'::text as row_type,
                            branch as sort_branch,
                            selection as sort_selection,
                            1 as sort_order
                        from detail_visible
                        union all
                        select
                            'TOTAL ' || selection,
                            '',
                            '',
                            sum(re_total)::int,
                            sum(ps_total)::int,
                            true,
                            'selection_total',
                            branch,
                            selection,
                            2
                        from detail_visible
                        group by branch, selection
                        union all
                        select
                            'BRANCH ' || branch,
                            '',
                            '',
                            sum(re_total)::int,
                            sum(ps_total)::int,
                            true,
                            'branch_total',
                            branch,
                            chr(255),
                            3
                        from detail_visible
                        group by branch
                        union all
                        select
                            'TOTAL FILTER',
                            '',
                            '',
                            sum(re_total)::int,
                            sum(ps_total)::int,
                            true,
                            'grand_total',
                            chr(255),
                            chr(255),
                            4
                        from detail_visible
                    )
                    select
                        branch,
                        selection,
                        sto2,
                        coalesce(re_total, 0)::int as re_total,
                        coalesce(ps_total, 0)::int as ps_total,
                        case
                            when coalesce(re_total, 0) = 0 and coalesce(ps_total, 0) > 0 then 100.0
                            when coalesce(re_total, 0) = 0 then 0.0
                            else round((ps_total::numeric / nullif(re_total, 0)) * 100, 1)
                        end as ach_percent,
                        is_total,
                        row_type
                    from rows
                    order by sort_branch, sort_selection, sort_order, sto2
                    """
                ).format(
                    schema=sql.Identifier(schema),
                    daily_history_filter_clause=daily_history_filter_clause,
                ),
                [
                    *daily_history_filter_params,
                    daily_start_date,
                    daily_end_date,
                    daily_start_date,
                    daily_end_date,
                    daily_start_date,
                    daily_end_date,
                    daily_start_date,
                    daily_end_date,
                ],
            )
            columns = [desc.name for desc in cur.description]
            groups["daily_ps_re"] = [dict(zip(columns, row)) for row in cur.fetchall()]

            cur.execute(
                sql.SQL("select count(*)::int from kpro_filtered_tmp"),
            )
            total = int(cur.fetchone()[0])

            cur.execute(
                sql.SQL(
                    """
                    with kendala_source as (
                        select
                            coalesce(nullif(branch, ''), '-')::text as branch,
                            coalesce(nullif(service_area, ''), '-')::text as service_area,
                            coalesce(nullif(sto2, ''), '-')::text as sto2,
                            upper(coalesce(nullif(suberrorcode, ''), '-'))::text as kendala,
                            case
                                when upper(coalesce(suberrorcode, '')) in
                                    ('BATAL', 'SALAH TAGGING', 'DOUBLE INPUT', 'GANTI PAKET', 'PENDING', 'KENDALA IZIN')
                                then 'KENDALA PELANGGAN'
                                else 'KENDALA TEKNIK'
                            end as kendala_group
                        from {schema}.kpro_endstated_branch_rows
                        {daily_history_filter_clause}
                          {where_prefix} transaksi = 'NEW SALES'
                          and status in ('WORKFAIL', 'CANCLWORK')
                          and tgl_update = coalesce(%s::date, current_date)
                          and upper(coalesce(suberrorcode, '')) in (
                              'KENDALA JALUR/RUTE TARIKAN', 'ODP JAUH', 'ODP FULL', 'CROSS JALAN',
                              'TIANG', 'TIDAK ADA ODP', 'ODP BELUM GO LIVE', 'ODP RUSAK',
                              'ODP RETI', 'KENDALA IKR/IKG', 'ODP LOSS',
                              'BATAL', 'SALAH TAGGING', 'DOUBLE INPUT', 'GANTI PAKET', 'PENDING', 'KENDALA IZIN'
                          )
                    ),
                    detail as (
                        select
                            branch,
                            service_area,
                            sto2,
                            kendala_group,
                            kendala,
                            count(*)::int as total
                        from kendala_source
                        group by 1, 2, 3, 4, 5
                        having count(*) > 0
                    ),
                    group_totals as (
                        select
                            branch,
                            service_area,
                            sto2,
                            kendala_group,
                            kendala_group as kendala,
                            sum(total)::int as total,
                            true as is_group_total,
                            1 as sort_order
                        from detail
                        group by 1, 2, 3, 4
                    ),
                    rows as (
                        select
                            branch,
                            service_area,
                            sto2,
                            kendala_group,
                            kendala,
                            total,
                            false as is_group_total,
                            2 as sort_order
                        from detail
                        union all
                        select * from group_totals
                    )
                    select
                        branch,
                        service_area,
                        sto2,
                        kendala_group,
                        kendala,
                        total,
                        is_group_total
                    from rows
                    order by
                        service_area,
                        sto2,
                        case kendala_group when 'KENDALA TEKNIK' then 1 when 'KENDALA PELANGGAN' then 2 else 3 end,
                        sort_order,
                        total desc,
                        kendala
                    """
                ).format(
                    schema=sql.Identifier(schema),
                    daily_history_filter_clause=kendala_history_filter_clause,
                    where_prefix=kendala_where_prefix,
                ),
                [*kendala_history_filter_params, daily_end_date],
            )
            columns = [desc.name for desc in cur.description]
            groups["kendala_by_area"] = [dict(zip(columns, row)) for row in cur.fetchall()]
            summary["kendala_teknik_total"] = sum(
                int(row.get("total") or 0)
                for row in groups["kendala_by_area"]
                if row.get("is_group_total") and row.get("kendala_group") == "KENDALA TEKNIK"
            )
            summary["kendala_pelanggan_total"] = sum(
                int(row.get("total") or 0)
                for row in groups["kendala_by_area"]
                if row.get("is_group_total") and row.get("kendala_group") == "KENDALA PELANGGAN"
            )
            summary["kendala_total"] = int(summary.get("kendala_teknik_total") or 0) + int(
                summary.get("kendala_pelanggan_total") or 0
            )
            cur.execute(
                sql.SQL(
                    """
                    select count(*)::int
                    from {schema}.kpro_endstated_branch_rows
                    {daily_history_filter_clause}
                      {where_prefix} transaksi = 'NEW SALES'
                      and status = 'STARTWORK'
                    """
                ).format(
                    schema=sql.Identifier(schema),
                    daily_history_filter_clause=kendala_history_filter_clause,
                    where_prefix=kendala_where_prefix,
                ),
                kendala_history_filter_params,
            )
            kendala_order_base = int(cur.fetchone()[0] or 0)
            summary["kendala_order_base"] = kendala_order_base
            summary["kendala_order_percent"] = round(
                (int(summary["kendala_total"] or 0) / kendala_order_base * 100), 2
            ) if kendala_order_base else 0

            cur.execute(
                sql.SQL(
                    """
                    select row_number, wonum, sto2, service_area, area, sub_branch, technician_nik, technician_name,
                           product, package_name, status, errorcode, suberrorcode,
                           status_progress, grouping, validation, histori_manja, umur_re, jam_re,
                           transaksi, sc_order, odp_clean, datecreated_ts, tgl_pi_ts, tgl_manja_ts,
                           statusdate_ts
                    from kpro_filtered_tmp
                    """
                )
                + sql.SQL(" order by row_number asc limit %s offset %s"),
                [safe_limit, safe_offset],
            )
            columns = [desc.name for desc in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]
            for row in rows:
                for key in ("datecreated_ts", "tgl_pi_ts", "tgl_manja_ts", "statusdate_ts"):
                    value = row.get(key)
                    row[f"{key}_text"] = value.strftime("%d/%m/%Y %H:%M") if value else ""
            groups["pivot_jam_re"] = _merge_totals(
                groups.get("pivot_jam_re", []),
                ["re_pagi", "re_siang", "re_sore", "total"],
            )
            return {
                "run": run,
                "summary": summary,
                "groups": groups,
                "filter_options": filter_options,
                "filters": {
                    "branch": branch_filter,
                    "service_area": service_area_filter,
                    "sto2": sto2_filter,
                    "tgl_re": tgl_re_filter,
                    "tgl_re_start": [start_date_filter] if start_date_filter else [],
                    "tgl_re_end": [end_date_filter] if end_date_filter else [],
                    "validation": validation_filter,
                    "crm_type": crm_type_filter,
                },
                "rows": rows,
                "total": total,
                "limit": safe_limit,
                "offset": safe_offset,
            }


def replace_integration_data_rows(
    run_id: int,
    integration: str,
    values: list[list[Any]],
    *,
    source: str = "",
    max_rows: int | None = None,
    replace_source_snapshot: bool = False,
) -> int:
    if not is_write_enabled() or not run_id:
        return 0

    schema = _schema_name()
    normalized_rows = values or []
    headers = [str(cell or "").strip() or f"column_{index}" for index, cell in enumerate(normalized_rows[0], start=1)] if normalized_rows else []
    data_rows = normalized_rows[1:] if headers else normalized_rows
    if max_rows is not None:
        data_rows = data_rows[:max(0, int(max_rows))]

    with _connect() as conn:
        with conn.cursor() as cur:
            bulk_timeout_ms = max(
                _env_int("DB_STATEMENT_TIMEOUT_SECONDS", 15000),
                _env_int("DB_BULK_STATEMENT_TIMEOUT_SECONDS", 180000),
            )
            chunk_size = max(1, _env_int("DB_BULK_COPY_CHUNK_SIZE", 1000))
            cur.execute("select set_config('statement_timeout', %s, true)", (str(bulk_timeout_ms),))
            cur.execute(
                sql.SQL("delete from {}.integration_data_rows where run_id = %s").format(sql.Identifier(schema)),
                (run_id,),
            )
            copy_sql = sql.SQL(
                """
                copy {}.integration_data_rows (
                    run_id, integration, source, row_number,
                    raw_values, raw_object, row_hash
                )
                from stdin
                """
            ).format(sql.Identifier(schema))
            inserted = 0

            def copy_chunk(chunk: list[tuple[int, list[Any]]]) -> None:
                nonlocal inserted
                with cur.copy(copy_sql) as copy:
                    for row_number, raw_row in chunk:
                        row_values = [str(cell or "") for cell in raw_row]
                        padded = row_values + [""] * max(0, len(headers) - len(row_values))
                        raw_object = {
                            headers[index]: padded[index]
                            for index in range(min(len(headers), len(padded)))
                        } if headers else {}
                        row_hash = json.dumps(row_values, ensure_ascii=False, sort_keys=False)
                        row_hash = re.sub(r"\s+", " ", row_hash).strip()
                        copy.write_row(
                            (
                                run_id,
                                integration,
                                source or None,
                                row_number,
                                _json_dump([]),
                                _json_dump(raw_object),
                                hashlib.md5(row_hash.encode("utf-8")).hexdigest(),
                            )
                        )
                        inserted += 1

            chunk: list[tuple[int, list[Any]]] = []
            for row_number, raw_row in enumerate(data_rows, start=2 if headers else 1):
                chunk.append((row_number, raw_row))
                if len(chunk) >= chunk_size:
                    copy_chunk(chunk)
                    chunk = []
            if chunk:
                copy_chunk(chunk)
    if str(integration or "").strip().upper() == "KPRO":
        try:
            upsert_kpro_endstated_branch_rows(
                normalized_rows,
                run_id=run_id,
                source=source or "integration_data_rows",
                max_rows=max_rows,
                replace_source_snapshot=replace_source_snapshot,
            )
        except Exception:
            # Raw integration rows are still the primary audit trail; callers log
            # the integration status and should not fail only because the analytic
            # history table needs attention.
            logger.warning("Gagal upsert histori KPRO endstated branch ke PostgreSQL ArenHost", exc_info=True)
    return inserted


def clear_previous_integration_runs(
    integration: str,
    *,
    keep_run_id: int | None = None,
) -> dict[str, int]:
    if not is_write_enabled():
        return {"enabled": 0, "runs_deleted": 0}

    integration_text = str(integration or "").strip().upper()
    if not integration_text:
        return {"enabled": 1, "runs_deleted": 0}

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("set transaction read write")
            if keep_run_id:
                cur.execute(
                    sql.SQL(
                        """
                        delete from {}.integration_runs
                        where upper(coalesce(integration, '')) = %s
                          and id <> %s
                        """
                    ).format(sql.Identifier(schema)),
                    (integration_text, int(keep_run_id)),
                )
            else:
                cur.execute(
                    sql.SQL(
                        """
                        delete from {}.integration_runs
                        where upper(coalesce(integration, '')) = %s
                        """
                    ).format(sql.Identifier(schema)),
                    (integration_text,),
                )
            return {"enabled": 1, "runs_deleted": int(cur.rowcount or 0)}


def fetch_previous_integration_row_count(integration: str, *, exclude_run_id: int | None = None) -> int:
    """Return the preceding snapshot size while a replacement is being staged."""
    if not is_read_enabled():
        return 0
    schema = _schema_name()
    integration_text = str(integration or "").strip().upper()
    if not integration_text:
        return 0
    exclude_clause = sql.SQL("and run_id <> %s") if exclude_run_id else sql.SQL("")
    params: list[Any] = [integration_text]
    if exclude_run_id:
        params.append(int(exclude_run_id))
    inner_params = list(params)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select count(*)
                    from {schema}.integration_data_rows
                    where upper(integration) = %s
                      {outer_exclude}
                      and run_id = (
                          select max(run_id)
                          from {schema}.integration_data_rows
                          where upper(integration) = %s
                            {inner_exclude}
                      )
                    """
                ).format(
                    schema=sql.Identifier(schema),
                    outer_exclude=exclude_clause,
                    inner_exclude=exclude_clause,
                ),
                [*params, *inner_params],
            )
            return int(cur.fetchone()[0] or 0)


def cleanup_integration_data_rows(
    *,
    retention_days: int = 2,
    keep_latest_runs: int = 2,
    integrations: list[str] | tuple[str, ...] | None = None,
) -> dict[str, int]:
    if not is_write_enabled():
        return {"enabled": 0, "rows_deleted": 0, "runs_deleted": 0}

    schema = _schema_name()
    clean_integrations = [
        str(item or "").strip().upper()
        for item in (integrations or ("KPRO", "WFM", "BIMA"))
        if str(item or "").strip()
    ]
    if not clean_integrations:
        return {"enabled": 1, "rows_deleted": 0, "runs_deleted": 0}

    safe_retention_days = max(0, int(retention_days))
    safe_keep_latest_runs = max(0, int(keep_latest_runs))
    chunk_size = max(100, min(_env_int("INTEGRATION_DATA_CLEANUP_CHUNK_SIZE", 5000), 50000))
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("set transaction read write")
            cur.execute(
                "select set_config('statement_timeout', %s, true)",
                (str(max(_env_int("DB_BULK_STATEMENT_TIMEOUT_SECONDS", 180000), 180000)),),
            )
            rows_deleted = 0
            runs_deleted = 0
            for integration in clean_integrations:
                protected_run_ids: list[int] = []
                if safe_keep_latest_runs:
                    cur.execute(
                        sql.SQL(
                            """
                            select id
                            from {}.integration_runs
                            where upper(coalesce(integration, '')) = %s
                            order by run_time desc nulls last, id desc
                            limit %s
                            """
                        ).format(sql.Identifier(schema)),
                        (integration, safe_keep_latest_runs),
                    )
                    protected_run_ids = [int(row[0]) for row in cur.fetchall()]

                row_params: list[Any] = [integration, safe_retention_days]
                protected_sql = sql.SQL("")
                if protected_run_ids:
                    protected_sql = sql.SQL("and run_id <> all(%s)")
                    row_params.append(protected_run_ids)
                row_params.append(chunk_size)

                while True:
                    cur.execute(
                        sql.SQL(
                            """
                            delete from {}.integration_data_rows
                            where ctid in (
                                select ctid
                                from {}.integration_data_rows
                                where upper(coalesce(integration, '')) = %s
                                  and imported_at < now() - (%s::int * interval '1 day')
                                  {protected_sql}
                                limit %s
                            )
                            """
                        ).format(
                            sql.Identifier(schema),
                            sql.Identifier(schema),
                            protected_sql=protected_sql,
                        ),
                        row_params,
                    )
                    deleted_now = int(cur.rowcount or 0)
                    rows_deleted += deleted_now
                    if deleted_now < chunk_size:
                        break

                run_params: list[Any] = [integration, safe_retention_days]
                run_protected_sql = sql.SQL("")
                if protected_run_ids:
                    run_protected_sql = sql.SQL("and runs.id <> all(%s)")
                    run_params.append(protected_run_ids)
                cur.execute(
                    sql.SQL(
                        """
                        delete from {}.integration_runs runs
                        where upper(coalesce(runs.integration, '')) = %s
                          and runs.run_time < now() - (%s::int * interval '1 day')
                          {run_protected_sql}
                          and not exists (
                              select 1
                              from {}.integration_data_rows rows
                              where rows.run_id = runs.id
                          )
                        """
                    ).format(
                        sql.Identifier(schema),
                        sql.Identifier(schema),
                        run_protected_sql=run_protected_sql,
                    ),
                    run_params,
                )
                runs_deleted += int(cur.rowcount or 0)

    return {"enabled": 1, "rows_deleted": rows_deleted, "runs_deleted": runs_deleted}


def upsert_ops_request(payload: dict[str, Any]) -> bool:
    if not is_write_enabled():
        return False

    schema = _schema_name()
    request_id = str(payload.get("request_id") or payload.get("request id") or "").strip()
    request_type = str(payload.get("request_type") or payload.get("jenis") or "OPS").strip() or "OPS"
    status = str(payload.get("status") or "PENDING").strip().upper() or "PENDING"
    request_time = _payload_request_time(payload)
    request_date = _payload_request_date(payload) or request_time.date()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.ops_requests (
                        request_id, request_time, request_date, request_type, status,
                        requester_user_id, requester_username, requester_full_name,
                        technician_names, technician_count, nik, purpose, purpose_detail,
                        nominal, nominal_detail, destination, plate, plate_evidence_path,
                        plate_evidence_analysis, vehicle_type, odo_before, odo_before_evidence_path,
                        odo_before_analysis, payment_method, account_number, sto, service_area,
                        job_id_real, nominal_approved, approved_by, approved_at,
                        transfer_evidence_path, odo_after, odo_after_evidence_path,
                        odo_after_analysis, receipt_path, completed_at, owner_note,
                        payload, raw_payload
                    )
                    values (
                        nullif(%s, ''), %s, %s, %s, %s,
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), %s, nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), %s, nullif(%s, ''), %s,
                        nullif(%s, ''), %s, nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), %s, nullif(%s, ''),
                        %s::jsonb, %s::jsonb
                    )
                    on conflict (request_id) where request_id is not null and btrim(request_id) <> ''
                    do update set
                        request_time = excluded.request_time,
                        request_date = excluded.request_date,
                        request_type = excluded.request_type,
                        status = excluded.status,
                        requester_user_id = coalesce(excluded.requester_user_id, ops_requests.requester_user_id),
                        requester_username = coalesce(excluded.requester_username, ops_requests.requester_username),
                        requester_full_name = coalesce(excluded.requester_full_name, ops_requests.requester_full_name),
                        technician_names = coalesce(excluded.technician_names, ops_requests.technician_names),
                        technician_count = coalesce(excluded.technician_count, ops_requests.technician_count),
                        nik = coalesce(excluded.nik, ops_requests.nik),
                        purpose = coalesce(excluded.purpose, ops_requests.purpose),
                        purpose_detail = coalesce(excluded.purpose_detail, ops_requests.purpose_detail),
                        nominal = coalesce(excluded.nominal, ops_requests.nominal),
                        nominal_detail = coalesce(excluded.nominal_detail, ops_requests.nominal_detail),
                        destination = coalesce(excluded.destination, ops_requests.destination),
                        plate = coalesce(excluded.plate, ops_requests.plate),
                        plate_evidence_path = coalesce(excluded.plate_evidence_path, ops_requests.plate_evidence_path),
                        plate_evidence_analysis = coalesce(excluded.plate_evidence_analysis, ops_requests.plate_evidence_analysis),
                        vehicle_type = coalesce(excluded.vehicle_type, ops_requests.vehicle_type),
                        odo_before = coalesce(excluded.odo_before, ops_requests.odo_before),
                        odo_before_evidence_path = coalesce(excluded.odo_before_evidence_path, ops_requests.odo_before_evidence_path),
                        odo_before_analysis = coalesce(excluded.odo_before_analysis, ops_requests.odo_before_analysis),
                        payment_method = coalesce(excluded.payment_method, ops_requests.payment_method),
                        account_number = coalesce(excluded.account_number, ops_requests.account_number),
                        sto = coalesce(excluded.sto, ops_requests.sto),
                        service_area = coalesce(excluded.service_area, ops_requests.service_area),
                        job_id_real = coalesce(excluded.job_id_real, ops_requests.job_id_real),
                        nominal_approved = coalesce(excluded.nominal_approved, ops_requests.nominal_approved),
                        approved_by = coalesce(excluded.approved_by, ops_requests.approved_by),
                        approved_at = coalesce(excluded.approved_at, ops_requests.approved_at),
                        transfer_evidence_path = coalesce(excluded.transfer_evidence_path, ops_requests.transfer_evidence_path),
                        odo_after = coalesce(excluded.odo_after, ops_requests.odo_after),
                        odo_after_evidence_path = coalesce(excluded.odo_after_evidence_path, ops_requests.odo_after_evidence_path),
                        odo_after_analysis = coalesce(excluded.odo_after_analysis, ops_requests.odo_after_analysis),
                        receipt_path = coalesce(excluded.receipt_path, ops_requests.receipt_path),
                        completed_at = coalesce(excluded.completed_at, ops_requests.completed_at),
                        owner_note = coalesce(excluded.owner_note, ops_requests.owner_note),
                        payload = ops_requests.payload || excluded.payload,
                        raw_payload = ops_requests.raw_payload || excluded.raw_payload,
                        updated_at = now()
                    """
                ).format(sql.Identifier(schema)),
                (
                    request_id,
                    request_time,
                    request_date,
                    request_type,
                    status,
                    _first_value(payload, "requester_chat_id", "requester chat id", "requester user id", "requester_user_id", "chat id", "user_id"),
                    _first_value(payload, "requester_username", "requester username", "username"),
                    _first_value(payload, "requester_full_name", "requester full name", "full_name"),
                    _first_value(payload, "nama_teknisi", "nama teknisi"),
                    _int_or_none(_first_value(payload, "jumlah_teknisi", "jumlah teknisi")),
                    _first_value(payload, "nik"),
                    _first_value(payload, "keperluan"),
                    _first_value(payload, "detail_keperluan", "detail keperluan"),
                    _decimal_or_none(_first_value(payload, "nominal")),
                    _first_value(payload, "detail_nominal", "detail nominal"),
                    _first_value(payload, "tujuan"),
                    _first_value(payload, "plat"),
                    _first_value(payload, "plat_evident", "plat evident"),
                    _first_value(payload, "plat_evident_analysis", "plat evident analysis"),
                    _first_value(payload, "jenis"),
                    _int_or_none(_first_value(payload, "odo_sebelum", "odo sebelum")),
                    _first_value(payload, "odo_sebelum_evident", "odo sebelum evident"),
                    _first_value(payload, "odo_sebelum_analysis", "odo sebelum analysis"),
                    _first_value(payload, "metode"),
                    _first_value(payload, "no_rek", "no rek"),
                    _first_value(payload, "sto"),
                    _first_value(payload, "service_area", "service area"),
                    _first_value(payload, "job_id_real", "job id real"),
                    _decimal_or_none(_first_value(payload, "nominal_approved", "nominal approved")),
                    _first_value(payload, "approved_by", "approved by"),
                    _parse_local_datetime(_first_value(payload, "approved_at", "approved at")),
                    _first_value(payload, "bukti_tf", "bukti tf"),
                    _int_or_none(_first_value(payload, "odo_sesudah", "odo sesudah")),
                    _first_value(payload, "odo_sesudah_evident", "odo sesudah evident"),
                    _first_value(payload, "odo_sesudah_analysis", "odo sesudah analysis"),
                    _first_value(payload, "nota"),
                    _parse_local_datetime(_first_value(payload, "completed_at", "completed at")),
                    _first_value(payload, "catatan_owner", "catatan owner"),
                    _json_dump(payload),
                    _json_dump(payload),
                ),
            )
    return True


def fetch_pending_ops_requests(limit: int | None = None) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    max_rows = max(1, int(limit or 100))
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id, request_id, request_time, request_type, status,
                           requester_user_id, requester_username, requester_full_name, payload
                    from {}.ops_requests
                    where upper(coalesce(status, 'PENDING')) in ('', 'PENDING')
                    order by request_time desc, id desc
                    limit %s
                    """
                ).format(sql.Identifier(schema)),
                (max_rows,),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def fetch_ops_requests(
    *,
    target_date: Any | None = None,
    requester_chat_id: str = "",
    status: str = "",
    limit: int = 500,
) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    clauses: list[sql.SQL] = []
    params: list[Any] = []
    if target_date is not None:
        clauses.append(sql.SQL("request_date = %s"))
        params.append(_date_only(target_date))
    if requester_chat_id:
        clauses.append(sql.SQL("requester_user_id = %s"))
        params.append(str(requester_chat_id).strip())
    if status:
        clauses.append(sql.SQL("upper(coalesce(status, '')) = %s"))
        params.append(str(status).strip().upper())
    where_sql = sql.SQL(" where ") + sql.SQL(" and ").join(clauses) if clauses else sql.SQL("")
    params.append(max(1, int(limit)))

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.ops_requests
                    {where_sql}
                    order by request_time desc nulls last, id desc
                    limit %s
                    """
                ).format(sql.Identifier(schema), where_sql=where_sql),
                params,
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def get_ops_request(request_id: str) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.ops_requests
                    where upper(coalesce(request_id, '')) = %s
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (str(request_id or "").strip().upper(),),
            )
            row = cur.fetchone()
            if not row:
                return None
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, row))


def fetch_ops_request_events(request_id: str, limit: int = 100) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.ops_request_events
                    where upper(coalesce(request_id, '')) = %s
                    order by event_time desc, id desc
                    limit %s
                    """
                ).format(sql.Identifier(schema)),
                (str(request_id or "").strip().upper(), max(1, int(limit))),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def update_ops_request_fields(request_id: str, updates: dict[str, Any]) -> bool:
    if not is_write_enabled():
        return False
    existing = get_ops_request(request_id) if is_read_enabled() else None
    payload: dict[str, Any] = {}
    if existing:
        for key in ("payload", "raw_payload"):
            if isinstance(existing.get(key), dict):
                payload.update(existing[key])
    payload["request_id"] = str(request_id or "").strip().upper()
    payload.update(updates or {})
    return upsert_ops_request(payload)


def count_ops_requests_with_prefix(prefix: str) -> int:
    if not is_read_enabled():
        return 0

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select count(*)
                    from {}.ops_requests
                    where request_id like %s
                    """
                ).format(sql.Identifier(schema)),
                (f"{prefix}%",),
            )
            return int(cur.fetchone()[0])


def insert_ops_request_event(request_id: str, event_type: str, payload: dict[str, Any]) -> bool:
    if not is_write_enabled():
        return False

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.ops_request_events (
                        request_id, event_type, actor_user_id, actor_username,
                        actor_full_name, detail, payload
                    )
                    values (%s, %s, nullif(%s, ''), nullif(%s, ''),
                            nullif(%s, ''), nullif(%s, ''), %s::jsonb)
                    """
                ).format(sql.Identifier(schema)),
                (
                    str(request_id or "").strip().upper(),
                    str(event_type or "").strip(),
                    str(payload.get("actor_user_id") or payload.get("user_id") or ""),
                    str(payload.get("actor_username") or payload.get("username") or ""),
                    str(payload.get("actor_full_name") or payload.get("full_name") or ""),
                    str(payload.get("detail") or ""),
                    _json_dump(payload),
                ),
            )
    return True


def upsert_surat_tugas_request(payload: dict[str, Any]) -> bool:
    if not is_write_enabled():
        return False

    schema = _schema_name()
    request_id = _first_value(payload, "request_id", "request id")
    request_time = _payload_request_time(payload)
    request_date = _payload_request_date(payload) or request_time.date()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.surat_tugas_requests (
                        request_id, request_time, request_date, technician_names, nik,
                        technician_count, perihal_pekerjaan, lokasi, kota_asal, kota_tujuan,
                        tanggal_mulai, tanggal_selesai, rifo_ta, penginapan, transportasi,
                        cc, requester_username, requester_chat_id, requester_full_name,
                        formatted_message, status, raw_payload
                    )
                    values (
                        nullif(%s, ''), %s, %s, nullif(%s, ''), nullif(%s, ''),
                        %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), nullif(%s, ''),
                        nullif(%s, ''), %s, %s::jsonb
                    )
                    on conflict (request_id) where request_id is not null and btrim(request_id) <> ''
                    do update set
                        request_time = excluded.request_time,
                        request_date = excluded.request_date,
                        technician_names = excluded.technician_names,
                        nik = excluded.nik,
                        technician_count = excluded.technician_count,
                        perihal_pekerjaan = excluded.perihal_pekerjaan,
                        lokasi = excluded.lokasi,
                        kota_asal = excluded.kota_asal,
                        kota_tujuan = excluded.kota_tujuan,
                        tanggal_mulai = excluded.tanggal_mulai,
                        tanggal_selesai = excluded.tanggal_selesai,
                        rifo_ta = excluded.rifo_ta,
                        penginapan = excluded.penginapan,
                        transportasi = excluded.transportasi,
                        cc = excluded.cc,
                        requester_username = excluded.requester_username,
                        requester_chat_id = excluded.requester_chat_id,
                        requester_full_name = excluded.requester_full_name,
                        formatted_message = excluded.formatted_message,
                        status = excluded.status,
                        raw_payload = surat_tugas_requests.raw_payload || excluded.raw_payload,
                        updated_at = now()
                    """
                ).format(sql.Identifier(schema)),
                (
                    request_id,
                    request_time,
                    request_date,
                    _first_value(payload, "nama_teknisi", "nama teknisi"),
                    _first_value(payload, "nik"),
                    _int_or_none(_first_value(payload, "jumlah_teknisi", "jumlah teknisi")),
                    _first_value(payload, "perihal_pekerjaan", "perihal pekerjaan"),
                    _first_value(payload, "di_lokasi", "di lokasi", "lokasi"),
                    _first_value(payload, "kota_asal", "kota asal"),
                    _first_value(payload, "kota_tujuan", "kota tujuan"),
                    _first_value(payload, "tanggal_mulai", "tanggal mulai"),
                    _first_value(payload, "tanggal_selesai", "tanggal selesai"),
                    _first_value(payload, "rifo_ta", "rifo /ta", "rifo ta"),
                    _first_value(payload, "penginapan"),
                    _first_value(payload, "transportasi"),
                    _first_value(payload, "cc"),
                    _first_value(payload, "requester_username", "requester username"),
                    _first_value(payload, "requester_chat_id", "requester chat id"),
                    _first_value(payload, "requester_full_name", "requester full name"),
                    _first_value(payload, "format_hasil", "format hasil", "formatted_message"),
                    str(payload.get("status") or "CREATED").strip().upper(),
                    _json_dump(payload),
                ),
            )
    return True


def fetch_surat_tugas_requests(
    *,
    target_date: Any | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    schema = _schema_name()
    params: list[Any] = []
    where_sql = sql.SQL("")
    if target_date is not None:
        where_sql = sql.SQL(" where request_date = %s")
        params.append(_date_only(target_date))
    params.append(max(1, int(limit)))

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.surat_tugas_requests
                    {where_sql}
                    order by request_time desc nulls last, id desc
                    limit %s
                    """
                ).format(sql.Identifier(schema), where_sql=where_sql),
                params,
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def get_surat_tugas_request(request_id: str) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.surat_tugas_requests
                    where upper(coalesce(request_id, '')) = %s
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (str(request_id or "").strip().upper(),),
            )
            row = cur.fetchone()
            if not row:
                return None
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, row))


def count_surat_tugas_requests_with_prefix(prefix: str) -> int:
    if not is_read_enabled():
        return 0

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select count(*)
                    from {}.surat_tugas_requests
                    where request_id like %s
                    """
                ).format(sql.Identifier(schema)),
                (f"{prefix}%",),
            )
            return int(cur.fetchone()[0])


def upsert_jadwal_kehadiran_entry(payload: dict[str, Any]) -> bool:
    if not is_write_enabled():
        return False

    schedule_date = _parse_local_date(_first_value(payload, "tanggal", "schedule_date", "schedule date", "date"))
    if schedule_date is None:
        raise ValueError("Tanggal jadwal kehadiran tidak valid")

    full_name = _first_value(payload, "nama_teknisi", "nama teknisi", "full_name", "nama")
    normalized_name = normalize_name(full_name)
    nik = _first_value(payload, "nik")
    group_name = _first_value(payload, "group", "grup", "group_name").upper()
    status = _first_value(payload, "status").upper()
    if not group_name or not status:
        raise ValueError("Group/status jadwal kehadiran tidak lengkap")

    person_key = normalize_nik(nik) or normalized_name
    if not person_key:
        raise ValueError("NIK/nama jadwal kehadiran tidak lengkap")
    entry_key = str(payload.get("entry_key") or f"{schedule_date.isoformat()}|{group_name}|{person_key}").strip()
    input_timestamp = _parse_local_datetime(_first_value(payload, "timestamp input", "timestamp", "input_timestamp", "waktu"))
    schema = _schema_name()

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.jadwal_kehadiran_entries (
                        entry_key, input_timestamp, month_label, schedule_date,
                        group_name, full_name, normalized_name, nik, status, note,
                        input_by, input_chat_id, raw_payload
                    )
                    values (
                        nullif(%s, ''), %s, nullif(%s, ''), %s,
                        %s, nullif(%s, ''), nullif(%s, ''), nullif(%s, ''), %s, nullif(%s, ''),
                        nullif(%s, ''), nullif(%s, ''), %s::jsonb
                    )
                    on conflict (entry_key) where entry_key is not null and btrim(entry_key) <> ''
                    do update set
                        input_timestamp = coalesce(excluded.input_timestamp, jadwal_kehadiran_entries.input_timestamp),
                        month_label = coalesce(excluded.month_label, jadwal_kehadiran_entries.month_label),
                        schedule_date = excluded.schedule_date,
                        group_name = excluded.group_name,
                        full_name = coalesce(excluded.full_name, jadwal_kehadiran_entries.full_name),
                        normalized_name = coalesce(excluded.normalized_name, jadwal_kehadiran_entries.normalized_name),
                        nik = coalesce(excluded.nik, jadwal_kehadiran_entries.nik),
                        status = excluded.status,
                        note = coalesce(excluded.note, jadwal_kehadiran_entries.note),
                        input_by = coalesce(excluded.input_by, jadwal_kehadiran_entries.input_by),
                        input_chat_id = coalesce(excluded.input_chat_id, jadwal_kehadiran_entries.input_chat_id),
                        raw_payload = jadwal_kehadiran_entries.raw_payload || excluded.raw_payload,
                        updated_at = now()
                    """
                ).format(sql.Identifier(schema)),
                (
                    entry_key,
                    input_timestamp,
                    _first_value(payload, "bulan", "month_label", "month"),
                    schedule_date,
                    group_name,
                    full_name,
                    normalized_name,
                    nik,
                    status,
                    _first_value(payload, "catatan", "note"),
                    _first_value(payload, "input by", "input_by"),
                    _first_value(payload, "input chat id", "input_chat_id"),
                    _json_dump(payload),
                ),
            )
    return True


def fetch_jadwal_kehadiran_for_month(year: int, month: int) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []

    start, end = _month_range(year, month)
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.jadwal_kehadiran_entries
                    where schedule_date >= %s and schedule_date < %s
                    order by schedule_date desc, group_name, full_name nulls last, id desc
                    """
                ).format(sql.Identifier(schema)),
                (start, end),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def upsert_rekap_daily_snapshot(payload: dict[str, Any]) -> bool:
    if not is_write_enabled():
        return False

    rekap_date = _parse_local_date(payload.get("rekap_date") or payload.get("date") or payload.get("tanggal_absen"))
    if rekap_date is None:
        raise ValueError("Tanggal rekap tidak valid")

    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("set transaction read write")
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.rekap_daily_snapshots (
                        rekap_date, total_technicians, present_count, absent_count,
                        on_time_count, late_count, present_percent, absent_percent,
                        job_real_stats, group_status_report, raw_payload, source
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, nullif(%s, ''), %s::jsonb, nullif(%s, ''))
                    on conflict (rekap_date)
                    do update set
                        total_technicians = excluded.total_technicians,
                        present_count = excluded.present_count,
                        absent_count = excluded.absent_count,
                        on_time_count = excluded.on_time_count,
                        late_count = excluded.late_count,
                        present_percent = excluded.present_percent,
                        absent_percent = excluded.absent_percent,
                        job_real_stats = excluded.job_real_stats,
                        group_status_report = excluded.group_status_report,
                        raw_payload = excluded.raw_payload,
                        source = excluded.source,
                        updated_at = now()
                    """
                ).format(sql.Identifier(schema)),
                (
                    rekap_date,
                    int(payload.get("total_technicians") or payload.get("total_count") or 0),
                    int(payload.get("present_count") or payload.get("hadir_count") or 0),
                    int(payload.get("absent_count") or payload.get("belum_count") or 0),
                    int(payload.get("on_time_count") or payload.get("tepat_waktu_count") or 0),
                    int(payload.get("late_count") or payload.get("telat_count") or 0),
                    payload.get("present_percent") or payload.get("persen_hadir") or 0,
                    payload.get("absent_percent") or payload.get("persen_belum") or 0,
                    _json_dump(payload.get("job_real_stats") if isinstance(payload.get("job_real_stats"), list) else []),
                    str(payload.get("group_status_report") or ""),
                    _json_dump(payload),
                    str(payload.get("source") or ""),
                ),
            )
    return True


def fetch_rekap_daily_snapshot(target_date: Any) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None

    rekap_date = _date_only(target_date)
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select *
                    from {}.rekap_daily_snapshots
                    where rekap_date = %s
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (rekap_date,),
            )
            row = cur.fetchone()
            if not row:
                return None
            columns = [desc.name for desc in cur.description]
            return dict(zip(columns, row))


def _parse_optional_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return _date_only(text)
    except Exception:
        return None


def _work_order_status_label(status: str) -> str:
    mapping = {
        "ASSIGNED": "Assigned",
        "ACCEPTED": "Diterima",
        "REJECTED": "Ditolak",
        "OTW": "OTW",
        "ON_SITE": "Tiba di Lokasi",
        "PROGRESS": "In Progress",
        "AHR_DONE": "Done AHR",
        "QUEUE": "Antrian",
        "BLOCKED": "Kendala",
        "CONFIG": "Konfig",
        "PS": "PS",
        "CANCELLED": "Cancelled",
        "REASSIGNED": "Reassigned",
    }
    return mapping.get(str(status or "").upper(), str(status or "").strip() or "-")


def _work_order_raw_value(raw: Any, *keys: str) -> Any:
    if not isinstance(raw, dict):
        return None
    normalized = {str(key).strip().casefold(): value for key, value in raw.items()}
    for key in keys:
        value = normalized.get(str(key).strip().casefold())
        if value is not None and str(value).strip():
            return value
    return None


def _is_masked_work_order_value(value: Any) -> bool:
    text = str(value or "").strip()
    return not text or "*" in text


def _prefer_bima_identity(current: Any, bima_raw: Any, *keys: str) -> Any:
    bima_value = _work_order_raw_value(bima_raw, *keys)
    if bima_value is not None and not _is_masked_work_order_value(bima_value):
        return bima_value
    return current or bima_value


def _format_work_order_number(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return "-"
    compact = text.replace(" ", "")
    if "e" not in compact.casefold():
        return compact
    try:
        from decimal import Decimal, InvalidOperation

        number = Decimal(compact.replace(",", "."))
        return format(number.quantize(Decimal("1")), "f")
    except (InvalidOperation, ValueError):
        return text


def _normalize_canonical_service_number(value: Any) -> str:
    """Keep No. Internet complete without imposing a prefix."""
    text = str(value or "").strip().lstrip("'")
    if not text or text.casefold() in {"-", "nan", "none", "null"}:
        return ""
    compact = text.replace(" ", "")
    if "e" in compact.casefold():
        try:
            from decimal import Decimal, InvalidOperation
            number = Decimal(compact.replace(",", "."))
            return format(number.quantize(Decimal("1")), "f")
        except (InvalidOperation, ValueError):
            pass
    if compact.endswith(".0") and compact[:-2].isdigit():
        return compact[:-2]
    return compact


def _canonical_service_number(record: dict[str, Any], raw_payload: dict[str, Any]) -> str:
    keys = (
        "service_number", "service_no", "service_no_display", "servicenum",
        "service no.", "service no", "no internet", "internet number",
    )
    normalized_record = {str(key).strip().casefold(): value for key, value in record.items()}
    candidates: list[Any] = [normalized_record.get(key) for key in keys]

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            normalized = {str(key).strip().casefold(): item for key, item in value.items()}
            candidates.extend(normalized.get(key) for key in keys)
            for item in value.values():
                if isinstance(item, (dict, list, tuple)):
                    collect(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                collect(item)

    collect(raw_payload)
    for candidate in candidates:
        normalized = _normalize_canonical_service_number(candidate)
        if normalized:
            return normalized
    return ""


def _format_work_order_datetime(value: Any) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, datetime):
        # Timestamp sumber adalah waktu operasional lokal. Jangan menggeser jam
        # hanya karena timezone koneksi PostgreSQL berbeda.
        return value.strftime("%d/%m/%Y %H:%M WIB")
    text = str(value).strip()
    if not text:
        return "-"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.strftime("%d/%m/%Y %H:%M WIB")
    except ValueError:
        return text


def _valid_work_order_text(value: Any, *invalid_values: str) -> str:
    text = str(value or "").strip()
    invalid = {"", "-", "NONE", "NULL", "NAN", *(str(item).strip().upper() for item in invalid_values)}
    return "" if text.upper() in invalid else text


def _work_order_coordinates(kpro_raw: Any) -> tuple[str, str]:
    latitude = _valid_work_order_text(
        _work_order_raw_value(kpro_raw, "LATITUDE_INS", "LAT_INST_UT", "LAT_RETAG_UT")
    )
    longitude = _valid_work_order_text(
        _work_order_raw_value(kpro_raw, "LONGITUDE_INS", "LONG_INST_UT", "LONG_RETAG_UT")
    )
    try:
        latitude_value = float(latitude)
        longitude_value = float(longitude)
    except (TypeError, ValueError):
        return "", ""
    if not (-90 <= latitude_value <= 90 and -180 <= longitude_value <= 180):
        return "", ""
    return f"{latitude_value:.9f}", f"{longitude_value:.9f}"


def _enrich_work_order_presentation(order: dict[str, Any]) -> dict[str, Any]:
    bima_raw = order.get("bima_raw") or {}
    kpro_raw = order.get("kpro_raw") or {}
    order["customer_name"] = _prefer_bima_identity(
        order.get("customer_name"), bima_raw, "Customer Name", "CUSTOMER_NAME"
    )
    order["contact_phone"] = _prefer_bima_identity(
        order.get("contact_phone"), bima_raw, "Contact Number", "NO_HP", "Contact"
    )
    order["customer_address"] = _prefer_bima_identity(
        order.get("customer_address"), bima_raw, "Address", "CUSTOMER_ADDRESS"
    )
    raw_service_no = (
        _work_order_raw_value(bima_raw, "Service No.", "Service No", "SERVICENUM")
        or _work_order_raw_value(kpro_raw, "SERVICENUM", "SERVICE_NO", "Service No")
        or order.get("service_no")
    )
    order["service_no_display"] = _format_work_order_number(raw_service_no)
    order["order_date_display"] = _format_work_order_datetime(order.get("order_date"))
    order["booking_date_display"] = _format_work_order_datetime(order.get("booking_date"))
    order["package_name"] = (
        _work_order_raw_value(kpro_raw, "PACKAGE_NAME", "PACKAGE NAME", "PAKET", "NAMA PAKET")
        or order.get("package_name")
        or "-"
    )
    order["oss_order_id"] = _valid_work_order_text(
        _work_order_raw_value(bima_raw, "OSS Order ID", "OSS_ORDER_ID", "OSSORDERID")
    ) or "-"
    order["homepass_id"] = _valid_work_order_text(
        _work_order_raw_value(kpro_raw, "HOMEPASSID", "HOMEPASS ID", "HOME PASS ID"),
        "HOMEPASSID",
    ) or "-"
    order["description"] = (
        _valid_work_order_text(
            _work_order_raw_value(bima_raw, "Description", "DESCRIPTION")
        )
        or _valid_work_order_text(
            _work_order_raw_value(kpro_raw, "DESC_TASK", "DESCRIPTION", "ACTIVITY")
        )
        or "-"
    )
    order["activity"] = _valid_work_order_text(
        _work_order_raw_value(kpro_raw, "DESC_TASK", "DESCRIPTION", "ACTIVITY")
    ) or "-"
    latitude, longitude = _work_order_coordinates(kpro_raw)
    order["latitude"] = latitude
    order["longitude"] = longitude
    order["coordinates"] = f"{latitude}, {longitude}" if latitude and longitude else "-"
    order["maps_url"] = f"https://maps.google.com/?q={latitude},{longitude}" if latitude and longitude else ""
    order["identity_source"] = (
        "BIMA"
        if any(
            not _is_masked_work_order_value(_work_order_raw_value(bima_raw, key))
            for key in ("Customer Name", "Contact Number", "Address")
        )
        else "KPRO"
    )
    return order


def sync_work_orders_from_sources(limit: int | None = None) -> dict[str, int]:
    if not is_write_enabled():
        return {"kpro_upserted": 0, "wfm_upserted": 0, "wfm_enriched": 0}

    schema = _schema_name()
    safe_limit = max(1, int(limit)) if limit else None
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select set_config('statement_timeout', %s, true)",
                (str(max(_env_int("DB_BULK_STATEMENT_TIMEOUT_SECONDS", 180000), 180000)),),
            )
            cur.execute(
                sql.SQL(
                    """
                    with source_rows as (
                        select *
                        from {schema}.kpro_endstated_branch_rows
                        where coalesce(nullif(wonum, ''), nullif(sc_order, '')) is not null
                        order by updated_at desc, id desc
                        {limit_clause}
                    ),
                    prepared as (
                        select
                            coalesce(nullif(wonum, ''), nullif(sc_order, '')) as order_key,
                            nullif(wonum, '') as wonum,
                            nullif(sc_order, '') as sc_order,
                            nullif(substring(coalesce(sc_order, '') from '-([^_]+)_'), '') as order_code,
                            nullif(raw_object->>'SERVICENUM', '') as service_no,
                            nullif(branch, '') as branch,
                            nullif(case
                                when upper(replace(coalesce(service_area, ''), ' ', '')) in ('SAMUARATEWEH', 'SAMUARATAWEH') then 'SA MUARA TEWEH'
                                else service_area
                            end, '') as service_area,
                            nullif(sto2, '') as sto2,
                            coalesce(
                                nullif(odc_map.area, ''),
                                nullif(case
                                    when upper(trim(coalesce(source_rows.area, ''))) = 'PAMASUKA'
                                      or upper(trim(coalesce(source_rows.area, ''))) ~ '^AREA[[:space:]]*[0-9]+$' then ''
                                    else source_rows.area
                                end, ''),
                                nullif(sto2, '')
                            ) as area,
                            nullif(sto2, '') as workzone,
                            nullif(raw_object->>'OWNERGROUP', '') as sector,
                            nullif(product, '') as product,
                            nullif(transaksi, '') as crm_type,
                            nullif(raw_object->>'CRMORDERTYPE', '') as segment,
                            nullif(status, '') as kpro_status,
                            coalesce(nullif(raw_object->>'STATUS PROGRES', ''), nullif(raw_object->>'STATUS PROGRESS', ''),
                                     case when status = 'COMPWORK' then 'COMPLETE' else nullif(status, '') end) as status_progress,
                            nullif(group_status, '') as grouping,
                            nullif(errorcode, '') as errorcode,
                            nullif(suberrorcode, '') as suberrorcode,
                            nullif(odp, '') as odp,
                            nullif(raw_object->>'DATECREATED', '')::timestamp as order_date,
                            nullif(raw_object->>'BOOKING DATE', '')::timestamp as booking_date,
                            tgl_re,
                            tgl_update,
                            tgl_manja,
                            nullif(raw_object->>'CUSTOMER_NAME', '') as customer_name,
                            nullif(raw_object->>'NO_HP', '') as contact_phone,
                            nullif(raw_object->>'CUSTOMER_ADDRESS', '') as customer_address,
                            raw_object as kpro_raw,
                            coalesce(source, 'kpro') as source
                        from source_rows
                        left join {schema}.kpro_odc_area_mapping odc_map
                          on upper(
                              case
                                  when coalesce(source_rows.odp, '') = '' then ''
                                  else replace(
                                      split_part(split_part(source_rows.odp, ' ', 1), '/', 1),
                                      'ODP-',
                                      ''
                                  )
                              end
                          ) = odc_map.odc
                    ),
                    upserted as (
                        insert into {schema}.work_orders (
                            order_key, wonum, sc_order, order_code, service_no, branch, service_area,
                            sto2, area, workzone, sector, product, crm_type, segment, kpro_status,
                            status_progress, grouping, errorcode, suberrorcode, odp, order_date,
                            booking_date, tgl_re, tgl_update, tgl_manja, customer_name, contact_phone,
                            customer_address, kpro_raw, source, last_seen_at, updated_at
                        )
                        select
                            order_key, wonum, sc_order, order_code, service_no, branch, service_area,
                            sto2, area, workzone, sector, product, crm_type, segment, kpro_status,
                            status_progress, grouping, errorcode, suberrorcode, odp, order_date,
                            booking_date, tgl_re, tgl_update, tgl_manja, customer_name, contact_phone,
                            customer_address, kpro_raw, source, now(), now()
                        from prepared
                        on conflict (order_key) do update set
                            wonum = coalesce(excluded.wonum, {schema}.work_orders.wonum),
                            sc_order = case
                                when length(coalesce({schema}.work_orders.sc_order, ''))
                                   > length(coalesce(excluded.sc_order, ''))
                                then {schema}.work_orders.sc_order
                                else coalesce(excluded.sc_order, {schema}.work_orders.sc_order)
                            end,
                            order_code = coalesce(excluded.order_code, {schema}.work_orders.order_code),
                            service_no = coalesce(excluded.service_no, {schema}.work_orders.service_no),
                            branch = coalesce(excluded.branch, {schema}.work_orders.branch),
                            service_area = coalesce(excluded.service_area, {schema}.work_orders.service_area),
                            sto2 = coalesce(excluded.sto2, {schema}.work_orders.sto2),
                            area = coalesce(excluded.area, {schema}.work_orders.area),
                            workzone = coalesce(excluded.workzone, {schema}.work_orders.workzone),
                            sector = coalesce(excluded.sector, {schema}.work_orders.sector),
                            product = coalesce(excluded.product, {schema}.work_orders.product),
                            crm_type = coalesce(excluded.crm_type, {schema}.work_orders.crm_type),
                            segment = coalesce(excluded.segment, {schema}.work_orders.segment),
                            kpro_status = coalesce(excluded.kpro_status, {schema}.work_orders.kpro_status),
                            status_progress = coalesce(excluded.status_progress, {schema}.work_orders.status_progress),
                            grouping = coalesce(excluded.grouping, {schema}.work_orders.grouping),
                            errorcode = coalesce(excluded.errorcode, {schema}.work_orders.errorcode),
                            suberrorcode = coalesce(excluded.suberrorcode, {schema}.work_orders.suberrorcode),
                            odp = coalesce(excluded.odp, {schema}.work_orders.odp),
                            order_date = coalesce(excluded.order_date, {schema}.work_orders.order_date),
                            booking_date = coalesce(excluded.booking_date, {schema}.work_orders.booking_date),
                            tgl_re = coalesce(excluded.tgl_re, {schema}.work_orders.tgl_re),
                            tgl_update = coalesce(excluded.tgl_update, {schema}.work_orders.tgl_update),
                            tgl_manja = coalesce(excluded.tgl_manja, {schema}.work_orders.tgl_manja),
                            customer_name = case
                                when coalesce({schema}.work_orders.bima_raw->>'Customer Name', '') <> ''
                                  and position('*' in {schema}.work_orders.bima_raw->>'Customer Name') = 0
                                then {schema}.work_orders.bima_raw->>'Customer Name'
                                when coalesce({schema}.work_orders.customer_name, '') <> ''
                                      and position('*' in {schema}.work_orders.customer_name) = 0
                                then {schema}.work_orders.customer_name
                                else coalesce(nullif(excluded.customer_name, ''), {schema}.work_orders.customer_name)
                            end,
                            contact_phone = case
                                when coalesce({schema}.work_orders.bima_raw->>'Contact Number', '') <> ''
                                  and position('*' in {schema}.work_orders.bima_raw->>'Contact Number') = 0
                                then {schema}.work_orders.bima_raw->>'Contact Number'
                                when coalesce({schema}.work_orders.contact_phone, '') <> ''
                                      and position('*' in {schema}.work_orders.contact_phone) = 0
                                then {schema}.work_orders.contact_phone
                                else coalesce(nullif(excluded.contact_phone, ''), {schema}.work_orders.contact_phone)
                            end,
                            customer_address = case
                                when coalesce({schema}.work_orders.bima_raw->>'Address', '') <> ''
                                  and position('*' in {schema}.work_orders.bima_raw->>'Address') = 0
                                then {schema}.work_orders.bima_raw->>'Address'
                                when coalesce({schema}.work_orders.customer_address, '') <> ''
                                      and position('*' in {schema}.work_orders.customer_address) = 0
                                then {schema}.work_orders.customer_address
                                else coalesce(nullif(excluded.customer_address, ''), {schema}.work_orders.customer_address)
                            end,
                            kpro_raw = coalesce({schema}.work_orders.kpro_raw, '{{}}'::jsonb) || excluded.kpro_raw,
                            source = coalesce(excluded.source, {schema}.work_orders.source),
                            last_seen_at = now(),
                            updated_at = now()
                        where excluded.kpro_raw is distinct from {schema}.work_orders.kpro_raw
                           or excluded.area is distinct from {schema}.work_orders.area
                        returning id
                    )
                    select count(*)::int from upserted
                    """
                ).format(
                    schema=sql.Identifier(schema),
                    limit_clause=sql.SQL("limit %s") if safe_limit else sql.SQL(""),
                ),
                ([safe_limit] if safe_limit else []),
            )
            kpro_upserted = int(cur.fetchone()[0] or 0)

            cur.execute(
                sql.SQL(
                    """
                    with latest_wfm as (
                        select raw_object
                        from {wfm_source}
                        where integration in ('WFM', 'BIMA')
                          and raw_object ? 'Workorder'
                        order by imported_at desc, row_number desc
                        {limit_clause}
                    ),
                    prepared as (
                        select
                            nullif(raw_object->>'Workorder', '') as order_key,
                            nullif(raw_object->>'Workorder', '') as wonum,
                            nullif(raw_object->>'SC Order No/Track ID/CSRM No', '') as sc_order,
                            nullif(substring(coalesce(raw_object->>'SC Order No/Track ID/CSRM No', '') from '-([^_]+)_'), '') as order_code,
                            nullif(raw_object->>'Service No.', '') as service_no,
                            nullif(raw_object->>'Workzone', '') as sto2,
                            nullif(raw_object->>'Workzone', '') as workzone,
                            nullif(raw_object->>'Owner Group', '') as sector,
                            nullif(raw_object->>'Product Name', '') as product,
                            nullif(raw_object->>'CRM Order Type', '') as crm_type,
                            nullif(raw_object->>'CRM Order Type', '') as segment,
                            nullif(raw_object->>'Status', '') as kpro_status,
                            nullif(raw_object->>'Date Created', '')::timestamp as order_date,
                            nullif(raw_object->>'Booking Date', '')::timestamp as booking_date,
                            nullif(raw_object->>'Customer Name', '') as customer_name,
                            nullif(raw_object->>'Contact Number', '') as contact_phone,
                            nullif(raw_object->>'Address', '') as customer_address,
                            raw_object as bima_raw
                        from latest_wfm
                        where nullif(raw_object->>'Workorder', '') is not null
                    ),
                    upserted as (
                        insert into {schema}.work_orders (
                            order_key, wonum, sc_order, order_code, service_no, sto2, workzone,
                            sector, product, crm_type, segment, kpro_status, order_date, booking_date,
                            customer_name, contact_phone, customer_address, bima_raw, source,
                            last_seen_at, updated_at
                        )
                        select
                            order_key, wonum, sc_order, order_code, service_no, sto2, workzone,
                            sector, product, crm_type, segment, kpro_status, order_date, booking_date,
                            customer_name, contact_phone, customer_address, bima_raw, 'wfm', now(), now()
                        from prepared
                        on conflict (order_key) do update set
                            sc_order = coalesce(excluded.sc_order, {schema}.work_orders.sc_order),
                            order_code = coalesce(excluded.order_code, {schema}.work_orders.order_code),
                            service_no = coalesce(excluded.service_no, {schema}.work_orders.service_no),
                            sto2 = coalesce(excluded.sto2, {schema}.work_orders.sto2),
                            workzone = coalesce(excluded.workzone, {schema}.work_orders.workzone),
                            sector = coalesce(excluded.sector, {schema}.work_orders.sector),
                            product = coalesce(excluded.product, {schema}.work_orders.product),
                            crm_type = coalesce(excluded.crm_type, {schema}.work_orders.crm_type),
                            segment = coalesce(excluded.segment, {schema}.work_orders.segment),
                            order_date = coalesce(excluded.order_date, {schema}.work_orders.order_date),
                            booking_date = coalesce(excluded.booking_date, {schema}.work_orders.booking_date),
                            customer_name = coalesce(nullif(excluded.customer_name, ''), {schema}.work_orders.customer_name),
                            contact_phone = coalesce(nullif(excluded.contact_phone, ''), {schema}.work_orders.contact_phone),
                            customer_address = coalesce(nullif(excluded.customer_address, ''), {schema}.work_orders.customer_address),
                            bima_raw = excluded.bima_raw,
                            last_seen_at = now(),
                            updated_at = now()
                        where excluded.bima_raw is distinct from {schema}.work_orders.bima_raw
                        returning id
                    )
                    select count(*)::int from upserted
                    """
                ).format(
                    schema=sql.Identifier(schema),
                    wfm_source=__import__('bima_hybrid_store').effective_relation(__import__(__name__), cur),
                    limit_clause=sql.SQL("limit %s") if safe_limit else sql.SQL(""),
                ),
                ([safe_limit] if safe_limit else []),
            )
            wfm_upserted = int(cur.fetchone()[0] or 0)

            # Rekonsiliasi ulang seluruh pasangan yang pernah memiliki BIMA.
            # Ini penting ketika KPRO sempat sinkron lebih dahulu (nilai identitas
            # masih dimasking), lalu BIMA pulih tanpa perubahan lain pada KPRO.
            cur.execute(
                sql.SQL(
                    """
                    update {schema}.work_orders
                    set
                        customer_name = case
                            when coalesce(bima_raw->>'Customer Name', '') <> ''
                              and position('*' in bima_raw->>'Customer Name') = 0
                            then bima_raw->>'Customer Name'
                            else customer_name
                        end,
                        contact_phone = case
                            when coalesce(bima_raw->>'Contact Number', '') <> ''
                              and position('*' in bima_raw->>'Contact Number') = 0
                            then bima_raw->>'Contact Number'
                            else contact_phone
                        end,
                        customer_address = case
                            when coalesce(bima_raw->>'Address', '') <> ''
                              and position('*' in bima_raw->>'Address') = 0
                            then bima_raw->>'Address'
                            else customer_address
                        end,
                        updated_at = now()
                    where coalesce(bima_raw, '{{}}'::jsonb) <> '{{}}'::jsonb
                      and (
                           (coalesce(bima_raw->>'Customer Name', '') <> ''
                            and position('*' in bima_raw->>'Customer Name') = 0
                            and customer_name is distinct from bima_raw->>'Customer Name')
                        or (coalesce(bima_raw->>'Contact Number', '') <> ''
                            and position('*' in bima_raw->>'Contact Number') = 0
                            and contact_phone is distinct from bima_raw->>'Contact Number')
                        or (coalesce(bima_raw->>'Address', '') <> ''
                            and position('*' in bima_raw->>'Address') = 0
                            and customer_address is distinct from bima_raw->>'Address')
                      )
                    """
                ).format(schema=sql.Identifier(schema))
            )
            wfm_enriched = int(cur.rowcount or 0)

            cur.execute(
                sql.SQL(
                    """
                    update {schema}.work_orders
                    set service_area = 'SA MUARA TEWEH', updated_at = now()
                    where upper(replace(coalesce(service_area, ''), ' ', ''))
                          in ('SAMUARATEWEH', 'SAMUARATAWEH')
                      and service_area is distinct from 'SA MUARA TEWEH'
                    """
                ).format(schema=sql.Identifier(schema))
            )

            # PACKAGE_NAME hanya tersedia pada feed KPRO worker/API tertentu.
            # Pertahankan nilai tersebut walau snapshot GSheet yang lebih baru
            # tidak membawa kolom paket.
            cur.execute(
                sql.SQL(
                    """
                    with latest_package as (
                        select distinct on (raw_object->>'WONUM')
                            raw_object->>'WONUM' as wonum,
                            raw_object->>'PACKAGE_NAME' as package_name,
                            coalesce(raw_object->>'SCORDERNO', raw_object->>'SC ORDER') as sc_order
                        from {schema}.integration_data_rows
                        where integration = 'KPRO'
                          and coalesce(raw_object->>'WONUM', '') <> ''
                          and coalesce(raw_object->>'PACKAGE_NAME', '') <> ''
                        order by raw_object->>'WONUM', imported_at desc, id desc
                    )
                    update {schema}.work_orders wo
                    set
                        kpro_raw = coalesce(wo.kpro_raw, '{{}}'::jsonb)
                                   || jsonb_build_object('PACKAGE_NAME', src.package_name),
                        sc_order = case
                            when length(coalesce(src.sc_order, '')) > length(coalesce(wo.sc_order, ''))
                            then src.sc_order
                            else wo.sc_order
                        end,
                        updated_at = now()
                    from latest_package src
                    where wo.wonum = src.wonum
                      and (
                           coalesce(wo.kpro_raw->>'PACKAGE_NAME', '') is distinct from src.package_name
                        or length(coalesce(src.sc_order, '')) > length(coalesce(wo.sc_order, ''))
                      )
                    """
                ).format(schema=sql.Identifier(schema))
            )

    return {"kpro_upserted": kpro_upserted, "wfm_upserted": wfm_upserted, "wfm_enriched": wfm_enriched}


def get_work_order_notification_settings() -> dict[str, Any]:
    if not is_read_enabled():
        return {"personal_enabled": False, "group_enabled": False, "activated_at": None}
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "select personal_enabled, group_enabled, activated_at, updated_by, updated_at "
                    "from {}.work_order_notification_settings where id = 1"
                ).format(sql.Identifier(schema))
            )
            row = cur.fetchone()
            if not row:
                return {"personal_enabled": False, "group_enabled": False, "activated_at": None}
            return dict(zip([desc.name for desc in cur.description], row))


def update_work_order_notification_settings(
    *, personal_enabled: bool | None = None, group_enabled: bool | None = None,
    updated_by: str = "",
) -> dict[str, Any]:
    if not is_write_enabled():
        raise RuntimeError("DB_WRITE_ENABLED belum aktif")
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.work_order_notification_settings
                    set personal_enabled = coalesce(%s, personal_enabled),
                        group_enabled = coalesce(%s, group_enabled),
                        updated_by = nullif(%s, ''), updated_at = now()
                    where id = 1
                    returning personal_enabled, group_enabled, activated_at, updated_by, updated_at
                    """
                ).format(sql.Identifier(schema)),
                (personal_enabled, group_enabled, str(updated_by or "").strip()),
            )
            row = cur.fetchone()
            return dict(zip([desc.name for desc in cur.description], row))


def discover_new_startwork_notifications() -> int:
    """Register post-activation AOs once, using their latest STARTWORK WONUM."""
    if not is_write_enabled():
        return 0
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    with settings as (
                        select activated_at from {schema}.work_order_notification_settings where id = 1
                    ), new_aos as (
                        select upper(trim(w.order_code)) as canonical_order_id
                        from {schema}.work_orders w
                        cross join settings
                        where w.first_seen_at >= settings.activated_at
                          and nullif(trim(coalesce(w.order_code, '')), '') is not null
                          and not exists (
                              select 1
                              from {schema}.work_orders older
                              where upper(trim(coalesce(older.order_code, ''))) = upper(trim(w.order_code))
                                and older.first_seen_at < settings.activated_at
                          )
                        group by upper(trim(w.order_code))
                    ), eligible as (
                        select upper(trim(co.canonical_order_id)) as canonical_order_id,
                               candidate.id as work_order_id, candidate.wonum,
                               coalesce(candidate.status_at, candidate.last_seen_at, now()) as first_eligible_at,
                               jsonb_build_object(
                                   'canonical_order_id', upper(trim(co.canonical_order_id)),
                                   'wonum', candidate.wonum, 'status', 'STARTWORK',
                                   'status_at', candidate.status_at,
                                   'service_area', co.service_area, 'sto', co.sto,
                                   'area', co.area, 'canonical_refreshed_at', co.refreshed_at
                               ) as payload_snapshot
                        from new_aos fresh
                        join {schema}.reporting_canonical_orders co
                          on upper(trim(co.canonical_order_id)) = fresh.canonical_order_id
                        join lateral (
                            select w.id, w.wonum, w.last_seen_at,
                                   coalesce(
                                       case when coalesce(w.bima_raw->>'Status Date', '') ~ '^20[0-9]{{2}}-[0-9]{{2}}-[0-9]{{2}}'
                                            then (w.bima_raw->>'Status Date')::timestamp end,
                                       case when coalesce(w.bima_raw->>'Date Modified', '') ~ '^20[0-9]{{2}}-[0-9]{{2}}-[0-9]{{2}}'
                                            then (w.bima_raw->>'Date Modified')::timestamp end,
                                       case when coalesce(w.kpro_raw->>'STATUSDATE', '') ~ '^20[0-9]{{2}}-[0-9]{{2}}-[0-9]{{2}}'
                                            then (w.kpro_raw->>'STATUSDATE')::timestamp end,
                                       w.last_seen_at
                                   ) as status_at
                            from {schema}.work_orders w
                            where upper(trim(coalesce(w.order_code, ''))) = upper(trim(co.canonical_order_id))
                              and upper(trim(coalesce(w.kpro_status, ''))) = 'STARTWORK'
                              and nullif(trim(coalesce(w.wonum, '')), '') is not null
                            order by status_at desc nulls last, w.last_seen_at desc, w.id desc
                            limit 1
                        ) candidate on true
                        where upper(trim(co.final_status)) = 'STARTWORK'
                    )
                    insert into {schema}.work_order_new_notifications (
                        canonical_order_id, work_order_id, wonum, eligibility_status,
                        notification_state, first_eligible_at, payload_snapshot
                    )
                    select canonical_order_id, work_order_id, wonum, 'STARTWORK',
                           'PENDING', first_eligible_at, payload_snapshot
                    from eligible
                    on conflict (canonical_order_id) do nothing
                    returning id
                    """
                ).format(schema=sql.Identifier(schema))
            )
            return len(cur.fetchall())


def claim_pending_new_order_notifications(limit: int = 10) -> list[dict[str, Any]]:
    if not is_write_enabled():
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    with claimed as (
                        select n.id from {schema}.work_order_new_notifications n
                        cross join {schema}.work_order_notification_settings settings
                        where settings.id=1 and n.created_at >= settings.activated_at
                          and (notification_state = 'PENDING'
                           or (notification_state = 'WAITING_DATA'
                               and claimed_at < now() - interval '5 minutes')
                           or (notification_state = 'PROCESSING' and claimed_at < now() - interval '5 minutes'))
                        order by case when notification_state='PENDING' and claimed_at is null then 0
                                      when notification_state='PENDING' then 1 else 2 end,
                                 coalesce(claimed_at,n.created_at),n.id
                        for update of n skip locked limit %s
                    )
                    update {schema}.work_order_new_notifications n
                    set notification_state = 'PROCESSING', claimed_at = now(),
                        attempt_count = n.attempt_count + case when n.notification_state='WAITING_DATA' then 0 else 1 end,
                        updated_at = now()
                    from claimed where n.id = claimed.id returning n.*
                    """
                ).format(schema=sql.Identifier(schema)),
                (max(1, min(int(limit), 50)),),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def wait_for_work_order_notification_data(
    notification_id: int,
    *,
    missing_fields: list[str] | tuple[str, ...],
    completeness_snapshot: dict[str, Any] | None = None,
) -> None:
    """Keep an eligible AO pending until its required KPRO/BIMA data is complete."""
    if not is_write_enabled():
        return
    schema = _schema_name()
    snapshot = dict(completeness_snapshot or {})
    snapshot["missing_fields"] = [str(item) for item in missing_fields]
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.work_order_new_notifications
                    set notification_state = 'WAITING_DATA',
                        payload_snapshot = coalesce(payload_snapshot, '{{}}'::jsonb)
                                           || jsonb_build_object('completeness', %s::jsonb),
                        last_error = nullif(%s, ''), updated_at = now()
                    where id = %s
                    """
                ).format(sql.Identifier(schema)),
                (
                    json.dumps(snapshot, ensure_ascii=False),
                    "Data belum lengkap: " + ", ".join(str(item) for item in missing_fields),
                    int(notification_id),
                ),
            )


def reset_new_order_notification_queue(*, reset_id: str, actor: str) -> dict[str, Any]:
    """Soft-cancel old unsent notifications and move discovery's activation watermark."""
    if not is_write_enabled():
        raise RuntimeError("Database write belum aktif")
    if not reset_id.strip() or not actor.strip():
        raise ValueError("Reset ID dan actor wajib diisi")
    marker = f"RESET:{reset_id}"
    schema = sql.Identifier(_schema_name())
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("select activated_at,updated_by from {}.work_order_notification_settings where id=1 for update").format(schema))
            settings = cur.fetchone()
            if not settings:
                raise ValueError("Pengaturan notifikasi tidak ditemukan")
            if settings[1] == marker:
                return {"existing": True, "reset_at": settings[0], "cancelled": 0}
            cur.execute(sql.SQL("""
                update {}.work_order_new_notifications
                set payload_snapshot=coalesce(payload_snapshot,'{{}}'::jsonb) || jsonb_build_object(
                        'queue_reset',jsonb_build_object('id',%s::text,'actor',%s::text,'at',now(),
                            'previous_state',notification_state,'previous_activated_at',%s::timestamptz,
                            'previous_last_error',last_error,'previous_claimed_at',claimed_at)),
                    notification_state='SUPPRESSED',claimed_at=null,updated_at=now(),
                    last_error='Antrean lama dibatalkan atas permintaan pengguna: ' || %s
                where notification_state not in ('SENT','ASSIGNED','SUPPRESSED')
                  and assignment_id is null
            """).format(schema), (reset_id,actor,settings[0],reset_id))
            cancelled = cur.rowcount
            cur.execute(sql.SQL("""
                update {}.work_order_notification_settings
                set activated_at=now(),updated_at=now(),updated_by=%s where id=1 returning activated_at
            """).format(schema), (marker,))
            return {"existing": False,"cancelled": cancelled,"reset_at": cur.fetchone()[0],
                    "previous_activated_at": settings[0]}


def new_order_notification_delivery_eligible(notification_id: int) -> bool:
    """Recheck current business status and reset boundary before sending stale work."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("""
                select exists (
                    select 1 from {s}.work_order_new_notifications n
                    join {s}.reporting_canonical_orders co on co.canonical_order_id=n.canonical_order_id
                    cross join {s}.work_order_notification_settings settings
                    where n.id=%s and n.notification_state='PROCESSING'
                      and settings.id=1 and n.created_at>=settings.activated_at
                      and upper(trim(co.final_status))='STARTWORK'
                )
            """).format(s=sql.Identifier(_schema_name())), (int(notification_id),))
            return bool(cur.fetchone()[0])


def requeue_work_order_notification(notification_id: int) -> bool:
    """Request an immediate completeness recheck without creating a new notification."""
    if not is_write_enabled():
        return False
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.work_order_new_notifications
                    set notification_state = 'PENDING', claimed_at = null, updated_at = now()
                    where id = %s and notification_state = 'WAITING_DATA'
                    returning id
                    """
                ).format(sql.Identifier(schema)),
                (int(notification_id),),
            )
            return cur.fetchone() is not None


def get_work_order_new_notification(notification_id: int) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select n.*, a.main_technician_name, a.main_technician_nik,
                           a.partner_technician_name, a.partner_technician_nik,
                           tech.telegram_username as main_technician_username,
                           partner_tech.telegram_username as partner_technician_username,
                           a.status as assignment_status, a.assigned_by, a.priority, a.note
                    from {schema}.work_order_new_notifications n
                    left join {schema}.work_order_assignments a on a.id = n.assignment_id
                    left join {schema}.technicians tech on tech.id = a.main_technician_id
                    left join {schema}.technicians partner_tech on partner_tech.id = a.partner_technician_id
                    where n.id = %s limit 1
                    """
                ).format(schema=sql.Identifier(schema)),
                (int(notification_id),),
            )
            row = cur.fetchone()
            return dict(zip([desc.name for desc in cur.description], row)) if row else None


def fetch_work_order_notification_deliveries(notification_id: int) -> list[dict[str, Any]]:
    if not is_read_enabled():
        return []
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select * from {}.work_order_notification_deliveries where notification_id = %s order by id").format(
                    sql.Identifier(schema)
                ),
                (int(notification_id),),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def record_work_order_notification_delivery(
    notification_id: int, *, destination_type: str, destination_label: str,
    chat_id: str, message_thread_id: int | None = None,
    telegram_message_id: int | None = None, delivery_status: str = "SENT",
    error_detail: str = "",
) -> None:
    if not is_write_enabled():
        return
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select id from {}.work_order_notification_deliveries
                    where notification_id = %s and destination_type = %s and chat_id = %s
                      and coalesce(message_thread_id, 0) = coalesce(%s, 0)
                    for update
                    """
                ).format(sql.Identifier(schema)),
                (int(notification_id), destination_type, str(chat_id), message_thread_id),
            )
            existing = cur.fetchone()
            if existing:
                cur.execute(
                    sql.SQL(
                        """
                        update {}.work_order_notification_deliveries
                        set destination_label = nullif(%s, ''),
                            telegram_message_id = coalesce(%s, telegram_message_id),
                            delivery_status = %s, error_detail = nullif(%s, ''),
                            sent_at = case when %s = 'SENT' then now() else sent_at end,
                            updated_at = now() where id = %s
                        """
                    ).format(sql.Identifier(schema)),
                    (destination_label, telegram_message_id, delivery_status, error_detail, delivery_status, existing[0]),
                )
            else:
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.work_order_notification_deliveries (
                            notification_id, destination_type, destination_label, chat_id,
                            message_thread_id, telegram_message_id, delivery_status, error_detail, sent_at
                        ) values (%s,%s,nullif(%s,''),%s,%s,%s,%s,nullif(%s,''),
                                  case when %s = 'SENT' then now() else null end)
                        """
                    ).format(sql.Identifier(schema)),
                    (int(notification_id), destination_type, destination_label, str(chat_id),
                     message_thread_id, telegram_message_id, delivery_status, error_detail, delivery_status),
                )


def finish_work_order_new_notification(
    notification_id: int, *, sent_count: int = 0, error_detail: str = "",
    suppressed: bool = False,
) -> str:
    if not is_write_enabled():
        return "DISABLED"
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select attempt_count from {}.work_order_new_notifications where id = %s for update").format(
                    sql.Identifier(schema)
                ),
                (int(notification_id),),
            )
            row = cur.fetchone()
            if not row:
                return "NOT_FOUND"
            attempts = int(row[0] or 0)
            if suppressed:
                state = "SUPPRESSED"
            elif error_detail and attempts < 3:
                state = "PENDING"
            elif error_detail and sent_count:
                state = "PARTIAL"
            elif error_detail:
                state = "FAILED"
            else:
                state = "SENT"
            cur.execute(
                sql.SQL(
                    """
                    update {}.work_order_new_notifications
                    set notification_state = %s,
                        notified_at = case when %s > 0 then coalesce(notified_at, now()) else notified_at end,
                        last_error = nullif(%s, ''), updated_at = now()
                    where id = %s
                    """
                ).format(sql.Identifier(schema)),
                (state, int(sent_count), str(error_detail or "")[:1000], int(notification_id)),
            )
            return state


def fetch_work_order_filter_options() -> dict[str, list[str]]:
    if not is_read_enabled():
        return {}
    schema = _schema_name()
    queries = {
        "branches": "select distinct 'BRANCH PALANGKARAYA' order by 1",
        "service_areas": "select distinct case when upper(replace(service_area, ' ', '')) in ('SAMUARATEWEH','SAMUARATAWEH') then 'SA MUARA TEWEH' else service_area end from {schema}.reporting_canonical_orders where service_area is not null order by 1",
        "sto2": "select distinct sto from {schema}.reporting_canonical_orders where sto is not null order by 1",
        "statuses": "select distinct coalesce(status, 'UNASSIGNED') from {schema}.work_order_assignments union select 'UNASSIGNED' order by 1",
        "final_statuses": "select distinct final_status from {schema}.reporting_canonical_orders where final_status is not null order by 1",
        "transactions": "select distinct transaction_type from {schema}.reporting_canonical_orders where transaction_type is not null order by 1",
        "order_prefixes": "select distinct order_prefix from {schema}.reporting_canonical_orders where order_prefix is not null order by 1",
        "products": "select distinct product from {schema}.reporting_canonical_orders where product is not null order by 1",
        "order_categories": "select distinct order_category from {schema}.reporting_canonical_orders where order_category is not null order by 1",
        "crm_order_types": "select distinct crm_order_type from {schema}.reporting_canonical_orders where crm_order_type is not null order by 1",
    }
    quoted = '"' + schema.replace('"', '""') + '"'
    with _connect() as conn:
        with conn.cursor() as cur:
            result: dict[str, list[str]] = {}
            for key, query_text in queries.items():
                cur.execute(sql.SQL(query_text.replace("{schema}", quoted)))
                result[key] = [str(row[0]) for row in cur.fetchall() if row and row[0]]
            return result


def fetch_work_orders(
    *,
    search: str = "",
    start_date: Any = None,
    end_date: Any = None,
    branch: str | list[str] | tuple[str, ...] = "",
    service_area: str | list[str] | tuple[str, ...] = "",
    sto2: str | list[str] | tuple[str, ...] = "",
    assignment_status: str | list[str] | tuple[str, ...] = "",
    final_status: str | list[str] | tuple[str, ...] = "",
    order_prefix: str | list[str] | tuple[str, ...] = "",
    product: str | list[str] | tuple[str, ...] = "",
    order_category: str | list[str] | tuple[str, ...] = "",
    crm_order_type: str | list[str] | tuple[str, ...] = "",
    active_queue_only: bool = True,
    ps_date: Any = None,
    date_basis: str = "RE",
    technician_id: int | None = None,
    limit: int | None = 100,
    offset: int = 0,
) -> dict[str, Any]:
    if not is_read_enabled():
        return {"rows": [], "total": 0, "summary": {}}
    schema = _schema_name()
    # None is reserved for internal complete-snapshot reporting, not URL input.
    safe_limit = max(10, min(int(limit), 500)) if limit is not None else None
    safe_offset = max(0, int(offset))
    where_parts: list[sql.SQL] = []
    params: list[Any] = []
    search_text = str(search or "").strip()
    if search_text:
        where_parts.append(
            sql.SQL(
                "(wo.wonum ilike %s or wo.sc_order ilike %s or wo.order_code ilike %s or co.canonical_order_id ilike %s or wo.service_no ilike %s "
                "or co.raw_payload::text ilike %s "
                "or wo.customer_name ilike %s or wo.customer_address ilike %s or a.main_technician_name ilike %s or a.partner_technician_name ilike %s)"
            )
        )
        params.extend([f"%{search_text}%"] * 10)
    start = _parse_optional_date(start_date)
    end = _parse_optional_date(end_date)
    date_expression = (
        "co.ps_at::date" if date_basis == "PS"
        else "coalesce(co.re_at::date, wo.tgl_re, wo.order_date::date, wo.tgl_update)"
    )
    if start:
        where_parts.append(sql.SQL(date_expression + " >= %s"))
        params.append(start)
    if end:
        where_parts.append(sql.SQL(date_expression + " <= %s"))
        params.append(end)
    for column, values in (
        ("case when upper(replace(co.service_area, ' ', '')) in ('SAMUARATEWEH','SAMUARATAWEH') then 'SA MUARA TEWEH' else co.service_area end", _filter_values(service_area)),
        ("co.sto", _filter_values(sto2)),
    ):
        if values:
            where_parts.append(sql.SQL("{} = any(%s)").format(sql.SQL(column)))
            params.append(values)
    status_filter = _filter_values(assignment_status)
    if status_filter:
        if "UNASSIGNED" in {item.upper() for item in status_filter}:
            concrete = [item for item in status_filter if item.upper() != "UNASSIGNED"]
            if concrete:
                where_parts.append(sql.SQL("(a.id is null or a.status = any(%s))"))
                params.append(concrete)
            else:
                where_parts.append(sql.SQL("a.id is null"))
        else:
            where_parts.append(sql.SQL("a.status = any(%s)"))
            params.append(status_filter)
    final_status_filter = _filter_values(final_status)
    if final_status_filter:
        where_parts.append(sql.SQL("co.final_status = any(%s)"))
        params.append(final_status_filter)
    ps_target = _parse_optional_date(ps_date)
    if ps_target:
        where_parts.append(sql.SQL("co.ps_at::date = %s"))
        params.append(ps_target)
    for column, values in (
        ("co.order_prefix", _filter_values(order_prefix)),
        ("co.product", _filter_values(product)),
        ("co.order_category", _filter_values(order_category)),
        ("co.crm_order_type", _filter_values(crm_order_type)),
    ):
        if values:
            where_parts.append(sql.SQL("{} = any(%s)").format(sql.SQL(column)))
            params.append(values)
    if active_queue_only:
        where_parts.extend(
            [
                sql.SQL("co.final_status = 'STARTWORK'"),
                sql.SQL("co.order_prefix in ('AO','MO','PDA','SC')"),
                sql.SQL("(co.service_area = 'SA PALANGKARAYA' or upper(replace(co.service_area, ' ', '')) in ('SAMUARATEWEH','SAMUARATAWEH'))"),
            ]
        )
    if technician_id:
        where_parts.append(sql.SQL("(a.main_technician_id = %s or a.partner_technician_id = %s)"))
        params.extend([int(technician_id), int(technician_id)])

    where_clause = sql.SQL("")
    if where_parts:
        where_clause = sql.SQL(" where ") + sql.SQL(" and ").join(where_parts)

    with _connect() as conn:
        with conn.cursor() as cur:
            base_query = sql.SQL(
                """
                from {schema}.reporting_canonical_orders co
                join {schema}.work_orders wo
                  on wo.order_key = co.work_order_no
                left join {schema}.work_order_assignments a
                  on a.id = wo.latest_assignment_id and a.active is true
                """
            ).format(schema=sql.Identifier(schema))
            cur.execute(sql.SQL("select count(*)::int ") + base_query + where_clause, params)
            total = int(cur.fetchone()[0] or 0)
            cur.execute(
                sql.SQL(
                    """
                    select
                        wo.id, wo.order_key, wo.wonum, wo.sc_order, wo.order_code, wo.service_no,
                        'BRANCH PALANGKARAYA' as branch, co.service_area, co.sto as sto2,
                        coalesce(
                            nullif(case
                                when upper(trim(coalesce(co.area, ''))) in ('', '-', 'UNKNOWN', 'BELUM TERMAPPING', 'PAMASUKA')
                                  or upper(trim(coalesce(co.area, ''))) ~ '^AREA[[:space:]]*[0-9]+$' then null
                                else upper(trim(co.area))
                            end, ''),
                            nullif(case
                                when upper(trim(coalesce(wo.area, ''))) in ('', '-', 'UNKNOWN', 'BELUM TERMAPPING', 'PAMASUKA')
                                  or upper(trim(coalesce(wo.area, ''))) ~ '^AREA[[:space:]]*[0-9]+$' then null
                                else upper(trim(wo.area))
                            end, ''),
                            nullif(upper(trim(co.sto)), ''),
                            'BELUM TERMAPPING'
                        ) as area,
                        wo.workzone, wo.sector,
                        co.product, co.crm_order_type as crm_type, wo.segment,
                        co.final_status as kpro_status, wo.status_progress,
                        co.technician_nik as canonical_technician_nik,
                        co.technician_name as canonical_technician_name,
                        co.canonical_order_id, co.order_prefix, co.order_category,
                        wo.grouping, wo.errorcode, wo.suberrorcode, wo.odp, wo.order_date,
                        wo.booking_date, wo.tgl_re, wo.tgl_update, wo.tgl_manja,
                        wo.customer_name, wo.contact_phone, wo.customer_address, wo.kpro_raw, wo.bima_raw,
                        a.id as assignment_id, coalesce(a.status, 'UNASSIGNED') as assignment_status,
                        a.main_technician_id, a.main_technician_name, a.main_technician_nik,
                        a.partner_technician_id, a.partner_technician_name, a.partner_technician_nik,
                        a.priority, a.target_date, a.note as assignment_note, a.created_at as assigned_at,
                        a.updated_at as status_updated_at,
                        (
                            select u.status_code
                            from {schema}.work_order_updates u
                            where u.work_order_id = wo.id
                            order by u.created_at desc
                            limit 1
                        ) as latest_status_code,
                        (
                            select u.status_label || coalesce(': ' || nullif(u.note, ''), '')
                            from {schema}.work_order_updates u
                            where u.work_order_id = wo.id
                            order by u.created_at desc
                            limit 1
                        ) as latest_update
                    """
                ).format(schema=sql.Identifier(schema))
                + base_query
                + where_clause
                + sql.SQL(" order by coalesce(wo.booking_date, wo.order_date, wo.updated_at) desc nulls last, wo.id desc limit %s offset %s"),
                [*params, safe_limit, safe_offset],
            )
            columns = [desc.name for desc in cur.description]
            rows = [_enrich_work_order_presentation(dict(zip(columns, row))) for row in cur.fetchall()]
            cur.execute(
                sql.SQL(
                    """
                    select
                        count(*)::int as total_orders,
                        count(*) filter (where a.id is null)::int as unassigned,
                        count(*) filter (where a.status = 'ASSIGNED')::int as assigned,
                        count(*) filter (where a.status = 'ACCEPTED')::int as accepted,
                        count(*) filter (where a.status = 'OTW')::int as otw,
                        count(*) filter (where a.status = 'ON_SITE')::int as on_site,
                        count(*) filter (where a.status = 'PROGRESS')::int as progress,
                        count(*) filter (where a.status in ('BLOCKED', 'QUEUE'))::int as needs_followup,
                        count(*) filter (where a.status = 'AHR_DONE')::int as ahr_done,
                        count(*) filter (where co.final_status = 'COMPWORK')::int as compwork,
                        count(*) filter (where a.status = 'PS')::int as ps
                    """
                )
                + base_query
                + where_clause,
                params,
            )
            summary_cols = [desc.name for desc in cur.description]
            summary = dict(zip(summary_cols, cur.fetchone() or []))
    return {"rows": rows, "total": total, "summary": summary, "limit": safe_limit, "offset": safe_offset}


def fetch_work_order_progress_by_flag(report_date: Any = None) -> list[dict[str, Any]]:
    """Return one reconciled funnel per canonical order flag.

    Active backlog is lintas tanggal (the same population as SALDO WO), while
    COMPWORK/PS is limited to the selected report date.
    """
    if not is_read_enabled():
        return []
    schema = _schema_name()
    target = _parse_optional_date(report_date) or date.today()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select
                        co.order_prefix,
                        co.product,
                        co.crm_order_type,
                        co.order_category,
                        count(*) filter (where co.final_status = 'STARTWORK')::int as saldo_active,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.id is null)::int as unassigned,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'ASSIGNED')::int as assigned,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status in ('ACCEPTED','OTW'))::int as accepted_otw,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status in ('ON_SITE','PROGRESS'))::int as in_progress,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status in ('BLOCKED','QUEUE','REJECTED'))::int as kendala,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'AHR_DONE')::int as ahr_done,
                        count(*) filter (where co.final_status = 'COMPWORK' and co.ps_at::date = %s)::int as ps_today
                    from {}.reporting_canonical_orders co
                    left join {}.work_orders wo on wo.order_key = co.work_order_no
                    left join {}.work_order_assignments a
                      on a.id = wo.latest_assignment_id and a.active is true
                    where co.order_prefix in ('AO','MO','PDA','SC')
                      and (
                        co.service_area in ('SA PALANGKARAYA','SA MUARA TEWEH')
                        or upper(replace(co.service_area, ' ', '')) = 'SAMUARATAWEH'
                      )
                      and (co.final_status = 'STARTWORK' or (co.final_status = 'COMPWORK' and co.ps_at::date = %s))
                    group by 1,2,3,4
                    having count(*) filter (where co.final_status = 'STARTWORK') > 0
                        or count(*) filter (where co.final_status = 'COMPWORK' and co.ps_at::date = %s) > 0
                    order by 1,2,3,4
                    """
                ).format(sql.Identifier(schema), sql.Identifier(schema), sql.Identifier(schema)),
                (target, target, target),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def fetch_work_order_progress_by_sa_sto(report_date: Any = None) -> list[dict[str, Any]]:
    """Aggregate canonical active backlog and daily PS by Service Area and STO."""
    if not is_read_enabled():
        return []
    schema = _schema_name()
    target = _parse_optional_date(report_date) or date.today()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select
                        case
                            when upper(replace(co.service_area, ' ', '')) = 'SAMUARATAWEH' then 'SA MUARA TEWEH'
                            else co.service_area
                        end as service_area,
                        co.sto,
                        count(*) filter (where co.final_status = 'STARTWORK')::int as saldo,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.id is null)::int as unassigned,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'ASSIGNED')::int as assigned,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'ACCEPTED')::int as accepted,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'OTW')::int as otw,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'ON_SITE')::int as on_site,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'PROGRESS')::int as in_progress,
                        count(*) filter (
                            where co.final_status = 'STARTWORK'
                              and a.status in ('BLOCKED','QUEUE','REJECTED')
                        )::int as kendala,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'AHR_DONE')::int as done_ahr,
                        count(*) filter (
                            where co.final_status = 'COMPWORK' and co.ps_at::date = %s
                        )::int as ps
                    from {}.reporting_canonical_orders co
                    left join {}.work_orders wo on wo.order_key = co.work_order_no
                    left join {}.work_order_assignments a
                      on a.id = wo.latest_assignment_id and a.active is true
                    where co.order_prefix in ('AO','MO','PDA','SC')
                      and (
                        co.service_area in ('SA PALANGKARAYA','SA MUARA TEWEH')
                        or upper(replace(co.service_area, ' ', '')) = 'SAMUARATAWEH'
                      )
                      and (
                        co.final_status = 'STARTWORK'
                        or (co.final_status = 'COMPWORK' and co.ps_at::date = %s)
                      )
                    group by 1,2
                    order by 1, 2
                    """
                ).format(sql.Identifier(schema), sql.Identifier(schema), sql.Identifier(schema)),
                (target, target),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def fetch_work_order_progress_by_sa_sto_category(report_date: Any = None) -> list[dict[str, Any]]:
    """Aggregate the dispatch funnel by Service Area, STO, and order category."""
    if not is_read_enabled():
        return []
    schema = _schema_name()
    target = _parse_optional_date(report_date) or date.today()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select
                        case
                            when upper(replace(co.service_area, ' ', '')) = 'SAMUARATAWEH' then 'SA MUARA TEWEH'
                            else co.service_area
                        end as service_area,
                        co.sto,
                        co.order_prefix,
                        co.order_category,
                        count(*) filter (where co.final_status = 'STARTWORK')::int as saldo,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.id is null)::int as unassigned,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'ASSIGNED')::int as assigned,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'ACCEPTED')::int as accepted,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'OTW')::int as otw,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'ON_SITE')::int as on_site,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'PROGRESS')::int as in_progress,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status in ('BLOCKED','QUEUE','REJECTED'))::int as kendala,
                        count(*) filter (where co.final_status = 'STARTWORK' and a.status = 'AHR_DONE')::int as done_ahr,
                        count(*) filter (where co.final_status = 'COMPWORK' and co.ps_at::date = %s)::int as ps
                    from {}.reporting_canonical_orders co
                    left join {}.work_orders wo on wo.order_key = co.work_order_no
                    left join {}.work_order_assignments a
                      on a.id = wo.latest_assignment_id and a.active is true
                    where co.order_prefix in ('AO','MO','PDA','SC')
                      and (
                        co.service_area in ('SA PALANGKARAYA','SA MUARA TEWEH')
                        or upper(replace(co.service_area, ' ', '')) = 'SAMUARATAWEH'
                      )
                      and (co.final_status = 'STARTWORK' or (co.final_status = 'COMPWORK' and co.ps_at::date = %s))
                    group by 1,2,3,4
                    having count(*) filter (where co.final_status = 'STARTWORK') > 0
                        or count(*) filter (where co.final_status = 'COMPWORK' and co.ps_at::date = %s) > 0
                    order by 1, 2,
                      case co.order_prefix when 'AO' then 1 when 'MO' then 2 when 'PDA' then 3 else 4 end,
                      co.order_category
                    """
                ).format(sql.Identifier(schema), sql.Identifier(schema), sql.Identifier(schema)),
                (target, target, target),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def fetch_work_order_ps_by_technician(report_date: Any = None) -> list[dict[str, Any]]:
    """Daily COMPWORK counts used in individual technician hierarchy."""
    if not is_read_enabled():
        return []
    schema = _schema_name()
    target = _parse_optional_date(report_date) or date.today()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select
                        case
                            when upper(replace(service_area, ' ', '')) = 'SAMUARATAWEH' then 'SA MUARA TEWEH'
                            else service_area
                        end as service_area,
                        coalesce(technician_nik, '') as technician_nik,
                        coalesce(max(nullif(technician_name, '')), 'TEKNISI BELUM TERIDENTIFIKASI') as technician_name,
                        count(*)::int as ps
                    from {}.reporting_canonical_orders
                    where final_status = 'COMPWORK'
                      and ps_at::date = %s
                      and order_prefix in ('AO','MO','PDA','SC')
                      and (
                        service_area in ('SA PALANGKARAYA','SA MUARA TEWEH')
                        or upper(replace(service_area, ' ', '')) = 'SAMUARATAWEH'
                      )
                    group by 1,2
                    order by 1,3
                    """
                ).format(sql.Identifier(schema)),
                (target,),
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def get_work_order_detail(work_order_id: int) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("select * from {}.work_orders where id = %s").format(sql.Identifier(schema)), (int(work_order_id),))
            row = cur.fetchone()
            if not row:
                return None
            order = dict(zip([desc.name for desc in cur.description], row))
            canonical_order_id = str(order.get("order_code") or order.get("sc_order") or "").strip()
            if canonical_order_id:
                cur.execute(
                    sql.SQL(
                        """
                        select service_area, sto
                        from {}.reporting_canonical_orders
                        where canonical_order_id = %s
                        order by refreshed_at desc nulls last
                        limit 1
                        """
                    ).format(sql.Identifier(schema)),
                    (canonical_order_id,),
                )
                canonical_location = cur.fetchone()
                if canonical_location:
                    canonical_service_area, canonical_sto = canonical_location
                    if not _valid_work_order_text(order.get("service_area")):
                        normalized_service_area = str(canonical_service_area or "").strip().upper()
                        if normalized_service_area.replace(" ", "") == "SAMUARATAWEH":
                            normalized_service_area = "SA MUARA TEWEH"
                        if _valid_work_order_text(normalized_service_area):
                            order["service_area"] = normalized_service_area
                    if not _valid_work_order_text(order.get("sto2")) and _valid_work_order_text(canonical_sto):
                        order["sto2"] = str(canonical_sto).strip().upper()
                    if not _valid_work_order_text(order.get("workzone")) and _valid_work_order_text(canonical_sto):
                        order["workzone"] = str(canonical_sto).strip().upper()
            cur.execute(
                sql.SQL(
                    """
                    select area
                    from {schema}.kpro_odc_area_mapping
                    where odc = upper(
                        replace(
                            split_part(split_part(%s, ' ', 1), '/', 1),
                            'ODP-',
                            ''
                        )
                    )
                    limit 1
                    """
                ).format(schema=sql.Identifier(schema)),
                (str(order.get("odp") or ""),),
            )
            mapped_area = cur.fetchone()
            if mapped_area and mapped_area[0]:
                order["area"] = mapped_area[0]
            elif not _valid_work_order_text(order.get("area"), "PAMASUKA") or re.fullmatch(r"AREA\s*[0-9]+", str(order.get("area") or "").strip(), re.I):
                order["area"] = _valid_work_order_text(order.get("sto2")) or "-"
            cur.execute(
                sql.SQL("select * from {}.work_order_assignments where work_order_id = %s order by created_at desc, id desc").format(
                    sql.Identifier(schema)
                ),
                (int(work_order_id),),
            )
            assignments = [dict(zip([desc.name for desc in cur.description], item)) for item in cur.fetchall()]
            cur.execute(
                sql.SQL("select * from {}.work_order_updates where work_order_id = %s order by created_at desc, id desc limit 100").format(
                    sql.Identifier(schema)
                ),
                (int(work_order_id),),
            )
            updates = [dict(zip([desc.name for desc in cur.description], item)) for item in cur.fetchall()]
            cur.execute(
                sql.SQL("select * from {}.work_order_events where work_order_id = %s order by created_at desc, id desc limit 100").format(
                    sql.Identifier(schema)
                ),
                (int(work_order_id),),
            )
            events = [dict(zip([desc.name for desc in cur.description], item)) for item in cur.fetchall()]
            order["assignments"] = assignments
            order["updates"] = updates
            order["events"] = events
            order["active_assignment"] = next((item for item in assignments if item.get("active")), None)
            return _enrich_work_order_presentation(order)


def get_work_order_assignment(assignment_id: int) -> dict[str, Any] | None:
    if not is_read_enabled():
        return None
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select a.*, wo.wonum, wo.order_code, wo.sc_order, wo.service_no, wo.branch,
                           wo.service_area, wo.sto2,
                           coalesce(
                               nullif(upper(trim(odc_map.area)), ''),
                               nullif(case
                                   when upper(trim(coalesce(wo.area, ''))) = 'PAMASUKA'
                                     or upper(trim(coalesce(wo.area, ''))) ~ '^AREA[[:space:]]*[0-9]+$' then ''
                                   else upper(trim(wo.area))
                               end, ''),
                               nullif(upper(trim(wo.sto2)), ''),
                               '-'
                           ) as area,
                           wo.sector, wo.product, wo.crm_type, wo.order_date,
                           wo.booking_date, wo.customer_name, wo.contact_phone, wo.customer_address, wo.odp,
                           wo.kpro_status, wo.kpro_raw, wo.bima_raw,
                           main_tech.telegram_username as main_technician_username,
                           partner_tech.telegram_username as partner_technician_username
                     from {schema}.work_order_assignments a
                     join {schema}.work_orders wo on wo.id = a.work_order_id
                     left join {schema}.technicians main_tech on main_tech.id = a.main_technician_id
                     left join {schema}.technicians partner_tech on partner_tech.id = a.partner_technician_id
                     left join {schema}.kpro_odc_area_mapping odc_map
                       on odc_map.odc = upper(
                           replace(
                               split_part(split_part(coalesce(wo.odp, ''), ' ', 1), '/', 1),
                               'ODP-',
                               ''
                           )
                       )
                     where a.id = %s
                    limit 1
                    """
                ).format(schema=sql.Identifier(schema)),
                (int(assignment_id),),
            )
            row = cur.fetchone()
            if not row:
                return None
            return _enrich_work_order_presentation(dict(zip([desc.name for desc in cur.description], row)))


def assign_work_order_notification(
    notification_id: int,
    *,
    technician_id: int,
    partner_technician_id: int | None = None,
    assigned_by_chat_id: str,
    assigned_by_name: str,
) -> dict[str, Any]:
    """Assign once under a row lock so concurrent admin callbacks cannot overwrite."""
    if not is_write_enabled():
        raise RuntimeError("DB_WRITE_ENABLED belum aktif")
    schema = _schema_name()
    assignment_id = 0
    already_assigned = False
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select * from {}.work_order_new_notifications where id = %s for update").format(
                    sql.Identifier(schema)
                ),
                (int(notification_id),),
            )
            notification_row = cur.fetchone()
            if not notification_row:
                raise ValueError("Notifikasi order tidak ditemukan")
            notification = dict(zip([desc.name for desc in cur.description], notification_row))

            cur.execute(
                sql.SQL("select id from {}.work_orders where id = %s for update").format(sql.Identifier(schema)),
                (int(notification["work_order_id"]),),
            )

            if notification.get("assignment_id"):
                assignment_id = int(notification["assignment_id"])
                already_assigned = True
            else:
                cur.execute(
                    sql.SQL(
                        """
                        select id from {}.work_order_assignments
                        where work_order_id = %s and active is true
                        order by created_at desc, id desc limit 1 for update
                        """
                    ).format(sql.Identifier(schema)),
                    (int(notification["work_order_id"]),),
                )
                existing = cur.fetchone()
                if existing:
                    assignment_id = int(existing[0])
                    already_assigned = True
                else:
                    cur.execute(
                        sql.SQL(
                            """
                            select id, nik, full_name, telegram_chat_id, chat_id, telegram_user_id
                            from {}.technicians
                            where id = %s and active is true and archived_at is null limit 1
                            """
                        ).format(sql.Identifier(schema)),
                        (int(technician_id),),
                    )
                    tech_row = cur.fetchone()
                    if not tech_row:
                        raise ValueError("Teknisi tidak ditemukan atau tidak aktif")
                    technician = dict(zip([desc.name for desc in cur.description], tech_row))
                    partner: dict[str, Any] | None = None
                    if partner_technician_id:
                        if int(partner_technician_id) == int(technician_id):
                            raise ValueError("Partner tidak boleh sama dengan teknisi utama")
                        cur.execute(
                            sql.SQL(
                                """
                                select id, nik, full_name, telegram_chat_id, chat_id, telegram_user_id
                                from {}.technicians
                                where id = %s and active is true and archived_at is null limit 1
                                """
                            ).format(sql.Identifier(schema)),
                            (int(partner_technician_id),),
                        )
                        partner_row = cur.fetchone()
                        if not partner_row:
                            raise ValueError("Partner tidak ditemukan atau tidak aktif")
                        partner = dict(zip([desc.name for desc in cur.description], partner_row))
                    actor = str(assigned_by_name or assigned_by_chat_id or "BOT ADMIN").strip()
                    cur.execute(
                        sql.SQL(
                            """
                            insert into {}.work_order_assignments (
                                work_order_id, main_technician_id, partner_technician_id,
                                main_technician_name,
                                main_technician_nik, main_technician_chat_id, assigned_by,
                                partner_technician_name, partner_technician_nik, partner_technician_chat_id,
                                priority, status, active
                            ) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'NORMAL','ASSIGNED',true)
                            returning id
                            """
                        ).format(sql.Identifier(schema)),
                        (
                            int(notification["work_order_id"]), int(technician["id"]),
                            int(partner["id"]) if partner else None,
                            technician.get("full_name"), technician.get("nik"),
                            technician.get("telegram_chat_id") or technician.get("chat_id") or technician.get("telegram_user_id"),
                            actor,
                            partner.get("full_name") if partner else None,
                            partner.get("nik") if partner else None,
                            (partner.get("telegram_chat_id") or partner.get("chat_id") or partner.get("telegram_user_id")) if partner else None,
                        ),
                    )
                    assignment_id = int(cur.fetchone()[0])
                    cur.execute(
                        sql.SQL("update {}.work_orders set latest_assignment_id = %s, updated_at = now() where id = %s").format(
                            sql.Identifier(schema)
                        ),
                        (assignment_id, int(notification["work_order_id"])),
                    )
                    cur.execute(
                        sql.SQL(
                            """
                            insert into {}.work_order_events (
                                work_order_id, assignment_id, event_type, actor, detail, raw_payload
                            ) values (%s,%s,'ASSIGNED',%s,%s,%s::jsonb)
                            """
                        ).format(sql.Identifier(schema)),
                        (
                            int(notification["work_order_id"]), assignment_id, actor,
                            f"Assigned from new-order notification to {technician.get('full_name') or '-'}",
                            _json_dump({
                                "source": "telegram_new_order",
                                "notification_id": int(notification_id),
                                "partner": partner.get("full_name") if partner else None,
                            }),
                        ),
                    )

                cur.execute(
                    sql.SQL(
                        """
                        update {}.work_order_new_notifications
                        set assignment_id = %s, notification_state = 'ASSIGNED',
                            assigned_by_chat_id = %s, assigned_by_name = %s, updated_at = now()
                        where id = %s
                        """
                    ).format(sql.Identifier(schema)),
                    (
                        assignment_id, str(assigned_by_chat_id),
                        str(assigned_by_name or assigned_by_chat_id or "BOT ADMIN").strip(),
                        int(notification_id),
                    ),
                )
    assignment = get_work_order_assignment(assignment_id)
    return {"assignment": assignment, "already_assigned": already_assigned}


def create_work_order_assignment(
    work_order_id: int,
    *,
    main_technician_id: int,
    partner_technician_id: int | None = None,
    assigned_by: str = "",
    priority: str = "NORMAL",
    target_date: Any = None,
    note: str = "",
    expected_assignment_id: int | None = None,
) -> dict[str, Any]:
    if not is_write_enabled():
        raise RuntimeError("DB_WRITE_ENABLED belum aktif")
    schema = _schema_name()
    target = _parse_optional_date(target_date)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("select id from {}.work_orders where id = %s for update").format(sql.Identifier(schema)), (int(work_order_id),))
            if cur.fetchone() is None:
                raise ValueError("Work order tidak ditemukan")
            if expected_assignment_id is not None:
                cur.execute(sql.SQL("select id from {}.work_order_assignments where work_order_id=%s and active is true order by id desc limit 1").format(sql.Identifier(schema)),(int(work_order_id),))
                current = cur.fetchone()
                if not current or int(current[0]) != int(expected_assignment_id):
                    raise ValueError("Assignment sudah berubah. Gunakan tombol pada pesan terbaru.")
                cur.execute(sql.SQL("select kpro_status from {}.work_orders where id=%s").format(sql.Identifier(schema)),(int(work_order_id),))
                state = cur.fetchone()
                if state and str(state[0] or "").upper() in {"COMPWORK","CANCLWORK","WORKFAIL"}:
                    raise ValueError("Order sudah berstatus final dan tidak dapat direassign.")
            cur.execute(
                sql.SQL(
                    """
                    select id, nik, full_name, telegram_chat_id, chat_id, telegram_user_id
                    from {}.technicians
                    where id = %s and active is true
                    limit 1
                    """
                ).format(sql.Identifier(schema)),
                (int(main_technician_id),),
            )
            main_row = cur.fetchone()
            if not main_row:
                raise ValueError("Teknisi utama tidak ditemukan atau tidak aktif")
            main = dict(zip([desc.name for desc in cur.description], main_row))
            partner: dict[str, Any] | None = None
            if partner_technician_id:
                cur.execute(
                    sql.SQL(
                        """
                        select id, nik, full_name, telegram_chat_id, chat_id, telegram_user_id
                        from {}.technicians
                        where id = %s and active is true
                        limit 1
                        """
                    ).format(sql.Identifier(schema)),
                    (int(partner_technician_id),),
                )
                partner_row = cur.fetchone()
                if not partner_row:
                    raise ValueError("Partner tidak ditemukan atau tidak aktif")
                partner = dict(zip([desc.name for desc in cur.description], partner_row))
            cur.execute(
                sql.SQL(
                    """
                    update {}.work_order_assignments
                    set active = false,
                        status = case when status = 'ASSIGNED' then 'REASSIGNED' else status end,
                        closed_at = now(),
                        updated_at = now()
                    where work_order_id = %s and active is true
                    """
                ).format(sql.Identifier(schema)),
                (int(work_order_id),),
            )
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.work_order_assignments (
                        work_order_id, main_technician_id, partner_technician_id,
                        main_technician_name, main_technician_nik, main_technician_chat_id,
                        partner_technician_name, partner_technician_nik, partner_technician_chat_id,
                        assigned_by, priority, target_date, note, status, active
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'ACCEPTED', true)
                    returning *
                    """
                ).format(sql.Identifier(schema)),
                (
                    int(work_order_id),
                    int(main["id"]),
                    int(partner["id"]) if partner else None,
                    main.get("full_name"),
                    main.get("nik"),
                    main.get("telegram_chat_id") or main.get("chat_id") or main.get("telegram_user_id"),
                    partner.get("full_name") if partner else None,
                    partner.get("nik") if partner else None,
                    (partner.get("telegram_chat_id") or partner.get("chat_id") or partner.get("telegram_user_id")) if partner else None,
                    str(assigned_by or "").strip() or "WEB",
                    str(priority or "NORMAL").strip().upper(),
                    target,
                    str(note or "").strip() or None,
                ),
            )
            assignment = dict(zip([desc.name for desc in cur.description], cur.fetchone()))
            cur.execute(
                sql.SQL("update {}.work_orders set latest_assignment_id = %s, updated_at = now() where id = %s").format(
                    sql.Identifier(schema)
                ),
                (assignment["id"], int(work_order_id)),
            )
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.work_order_events (work_order_id, assignment_id, event_type, actor, detail, raw_payload)
                    values (%s, %s, 'ACCEPTED', %s, %s, %s::jsonb)
                    """
                ).format(sql.Identifier(schema)),
                (
                    int(work_order_id),
                    assignment["id"],
                    str(assigned_by or "WEB"),
                    f"Assigned and automatically accepted by {assignment.get('main_technician_name') or '-'}",
                    _json_dump({"partner": assignment.get("partner_technician_name"), "priority": assignment.get("priority")}),
                ),
            )
            # Every assignment path, including the web panel, must keep group
            # and personal notification buttons on the same current team.
            cur.execute(sql.SQL("update {}.work_order_new_notifications set assignment_id=%s,updated_at=now() where work_order_id=%s returning id").format(sql.Identifier(schema)),(int(assignment['id']),int(work_order_id)))
            assignment['notification_ids'] = [r[0] for r in cur.fetchall()]
            return assignment


def release_work_order_assignment(
    work_order_id: int, *, assignment_id: int, reason: str, actor: str,
) -> dict[str, Any]:
    """Soft-release the expected team; retain all history and source statuses."""
    reason = str(reason or "").strip()
    if not reason or len(reason) > 1000:
        raise ValueError("Alasan pelepasan wajib diisi, maksimal 1000 karakter")
    if not is_write_enabled():
        raise RuntimeError("DB_WRITE_ENABLED belum aktif")
    schema = sql.Identifier(_schema_name())
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("select * from {}.work_orders where id = %s for update").format(schema), (int(work_order_id),))
            row = cur.fetchone()
            if not row:
                raise ValueError("Work order tidak ditemukan")
            order = dict(zip([d.name for d in cur.description], row))
            if order.get("latest_assignment_id") != int(assignment_id):
                raise ValueError("Assignment sudah berubah atau dilepas. Muat ulang halaman.")
            cur.execute(sql.SQL("select * from {}.work_order_assignments where id = %s and work_order_id = %s for update").format(schema), (int(assignment_id), int(work_order_id)))
            row = cur.fetchone()
            assignment = dict(zip([d.name for d in cur.description], row)) if row else {}
            if not assignment.get("active"):
                raise ValueError("Assignment sudah tidak aktif")
            terminal = {"PS", "COMPWORK", "COMPLETE", "COMPLETED", "DONE", "CANCELLED", "CANCLWORK"}
            cur.execute(sql.SQL("""
                select final_status, ps_at from {}.reporting_canonical_orders
                where canonical_order_id = %s or canonical_order_id = %s
                   or (work_order_no = %s and nullif(%s, '') is not null)
            """).format(schema), (order.get("order_code"), order.get("sc_order"), order.get("wonum"), order.get("wonum")))
            canonical = cur.fetchall()
            # Non-COMPWORK canonical rows can carry modified/re_at in ps_at.
            # A populated timestamp is therefore not evidence of completion.
            if (str(assignment.get("status") or "").strip().upper() in terminal
                    or str(order.get("kpro_status") or "").strip().upper() in terminal
                    or any(str(status or "").strip().upper() in terminal for status, _ps_at in canonical)):
                raise ValueError("Order selesai/PS atau dibatalkan tidak dapat dilepas")
            cur.execute(sql.SQL("""
                update {}.work_order_assignments
                set active = false, status = 'RELEASED', closed_at = now(), updated_at = now()
                where id = %s
            """).format(schema), (int(assignment_id),))
            cur.execute(sql.SQL("update {}.work_orders set latest_assignment_id = null, updated_at = now() where id = %s").format(schema), (int(work_order_id),))
            cur.execute(sql.SQL("""
                insert into {}.work_order_events
                    (work_order_id, assignment_id, event_type, actor, detail, raw_payload)
                values (%s, %s, 'RELEASED', %s, %s, %s::jsonb)
            """).format(schema), (int(work_order_id), int(assignment_id), actor, reason,
                _json_dump({"previous_status": assignment.get("status"), "main_technician_id": assignment.get("main_technician_id"), "partner_technician_id": assignment.get("partner_technician_id")})))
            return {**assignment, "active": False, "status": "RELEASED", "release_reason": reason,
                    "wonum": order.get("wonum"), "sc_order": order.get("sc_order"), "released_by": actor}


def mark_work_order_assignment_sent(assignment_id: int) -> bool:
    if not is_write_enabled():
        return False
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("update {}.work_order_assignments set sent_at = now(), updated_at = now() where id = %s").format(
                    sql.Identifier(schema)
                ),
                (int(assignment_id),),
            )
            return cur.rowcount > 0


def _work_order_update_actor(cur, schema, assignment, telegram_user_id):
    """Resolve the assigned person by numeric Telegram identity, never username."""
    user_id = str(telegram_user_id or "").strip()
    if not user_id.isdigit() or int(user_id) <= 0 or not assignment.get("active"):
        raise ValueError("Hanya teknisi utama atau partner pada assignment aktif yang dapat memperbarui WO ini.")
    owner_id = str(os.getenv("TELEGRAM_OWNER_CHAT_ID", "")).strip()
    owner_override = bool(owner_id.isdigit() and int(owner_id) > 0 and user_id == owner_id)
    cur.execute(sql.SQL("""
        select id, nik, full_name, telegram_user_id, telegram_chat_id, chat_id
        from {}.technicians where active = true and
        (id in (%s, %s) or (%s and coalesce(nullif(telegram_user_id, ''),
          nullif(telegram_chat_id, ''), chat_id) = %s))
        for share
    """).format(sql.Identifier(schema)),
        (assignment.get("main_technician_id"), assignment.get("partner_technician_id"), owner_override, user_id))
    matches = []
    for row in cur.fetchall():
        person = dict(zip([desc.name for desc in cur.description], row))
        identity = str(person.get("telegram_user_id") or person.get("telegram_chat_id") or person.get("chat_id") or "").strip()
        if identity == user_id:
            matches.append(person)
    if len(matches) != 1:
        raise ValueError("Akun Telegram tidak terdaftar sebagai teknisi utama atau partner aktif WO ini. Hubungi admin.")
    return matches[0]


def authorize_work_order_update(assignment_id, telegram_user_id):
    assignment = get_work_order_assignment(int(assignment_id))
    if not assignment:
        raise ValueError("Assignment WO tidak ditemukan.")
    with _connect() as conn:
        with conn.cursor() as cur:
            _work_order_update_actor(cur, _schema_name(), assignment, telegram_user_id)
    return assignment


def insert_work_order_update(
    assignment_id: int,
    *,
    status_code: str,
    note: str = "",
    telegram_chat_id: str = "",
    telegram_message_id: str = "",
    telegram_user_id: str | None = None,
    raw_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not is_write_enabled():
        raise RuntimeError("DB_WRITE_ENABLED belum aktif")
    schema = _schema_name()
    status = str(status_code or "").strip().upper()
    if status not in {"ACCEPTED", "REJECTED", "OTW", "ON_SITE", "PROGRESS", "AHR_DONE", "QUEUE", "BLOCKED", "CONFIG", "PS", "CANCELLED"}:
        raise ValueError("Status update tidak valid")
    label = _work_order_status_label(status)
    with _connect() as conn:
        with conn.cursor() as cur:
            # Same lock order as assignment/release: work order, then assignment.
            cur.execute(sql.SQL("""
                select wo.latest_assignment_id from {}.work_orders wo
                where wo.id = (select work_order_id from {}.work_order_assignments where id = %s)
                for update
            """).format(sql.Identifier(schema), sql.Identifier(schema)), (int(assignment_id),))
            latest = cur.fetchone()
            if not latest or latest[0] != int(assignment_id):
                raise ValueError("Assignment sudah dilepas/diganti. Gunakan pesan assignment terbaru.")
            cur.execute(sql.SQL("select * from {}.work_order_assignments where id = %s for update").format(sql.Identifier(schema)), (int(assignment_id),))
            assignment_row = cur.fetchone()
            if not assignment_row:
                raise ValueError("Assignment tidak ditemukan")
            assignment = dict(zip([desc.name for desc in cur.description], assignment_row))
            if not assignment.get("active"):
                raise ValueError("Assignment sudah tidak aktif")
            actor = None
            if telegram_user_id is not None or telegram_chat_id or (raw_payload or {}).get("telegram_user_id"):
                actor = _work_order_update_actor(cur, schema, assignment, telegram_user_id)
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.work_order_updates (
                        work_order_id, assignment_id, technician_id, technician_name, technician_nik,
                        status_code, status_label, note, telegram_chat_id, telegram_message_id, raw_payload
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                    returning *
                    """
                ).format(sql.Identifier(schema)),
                (
                    assignment["work_order_id"],
                    int(assignment_id),
                    actor.get("id") if actor else assignment.get("main_technician_id"),
                    actor.get("full_name") if actor else assignment.get("main_technician_name"),
                    actor.get("nik") if actor else assignment.get("main_technician_nik"),
                    status,
                    label,
                    str(note or "").strip() or None,
                    str(telegram_chat_id or "").strip() or None,
                    str(telegram_message_id or "").strip() or None,
                    _json_dump(raw_payload or {}),
                ),
            )
            update_row = dict(zip([desc.name for desc in cur.description], cur.fetchone()))
            cur.execute(
                sql.SQL(
                    """
                    update {}.work_order_assignments
                    set status = %s,
                        updated_at = now(),
                        closed_at = case when %s in ('PS', 'CANCELLED') then now() else closed_at end
                    where id = %s
                    """
                ).format(sql.Identifier(schema)),
                (status, status, int(assignment_id)),
            )
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.work_order_events (work_order_id, assignment_id, event_type, actor, detail, raw_payload)
                    values (%s, %s, 'TECH_UPDATE', %s, %s, %s::jsonb)
                    """
                ).format(sql.Identifier(schema)),
                (
                    assignment["work_order_id"],
                    int(assignment_id),
                    actor.get("full_name") if actor else assignment.get("main_technician_name") or str(telegram_chat_id or ""),
                    f"{label}: {str(note or '').strip()}".strip(),
                    _json_dump(raw_payload or {}),
                ),
            )
            return update_row


def health_check() -> dict[str, Any]:
    started = datetime.now()
    result: dict[str, Any] = {
        "ok": False,
        "database_configured": bool(_env_value("DATABASE_URL")),
        "read_enabled": is_read_enabled(),
        "write_enabled": is_write_enabled(),
        "schema": _schema_name(),
        "checked_at": started.isoformat(),
        "backend": database_backend_info(),
    }
    if not result["database_configured"]:
        result["error"] = "DATABASE_URL belum diisi"
        return result

    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute("select 1")
                cur.execute(
                    """
                    select count(*)
                    from information_schema.tables
                    where table_schema = %s
                    """,
                    (result["schema"],),
                )
                result["table_count"] = int(cur.fetchone()[0])
                required_technician_columns = {
                    "id", "nik", "full_name", "normalized_name", "job_id_real",
                    "job_tactical", "telegram_chat_id", "sub_area", "unit", "craft",
                    "vehicle_plate", "extra_fields",
                }
                cur.execute(
                    """
                    select column_name
                    from information_schema.columns
                    where table_schema = %s and table_name = 'technicians'
                    """,
                    (result["schema"],),
                )
                technician_columns = {str(row[0]) for row in cur.fetchall()}
                missing_columns = sorted(required_technician_columns - technician_columns)
                result["required_columns_missing"] = missing_columns
                if missing_columns:
                    raise RuntimeError(
                        "Schema database belum lengkap; jalankan migration. Kolom technicians yang belum ada: "
                        + ", ".join(missing_columns)
                    )
                cur.execute(
                    sql.SQL(
                        """
                        select count(*),
                               count(*) filter (where nullif(btrim(coalesce(nik, '')), '') is null),
                               count(*) filter (where nullif(btrim(coalesce(job_id_real, '')), '') is null),
                               count(*) filter (where nullif(btrim(coalesce(telegram_chat_id, chat_id, telegram_user_id, '')), '') is null)
                        from {}.technicians
                        """
                    ).format(sql.Identifier(result["schema"]))
                )
                totals = cur.fetchone()
                result["technicians_total"] = int(totals[0])
                result["technicians_without_nik"] = int(totals[1])
                result["technicians_without_job_id_real"] = int(totals[2])
                result["technicians_without_telegram_chat_id"] = int(totals[3])
                cur.execute(
                    sql.SQL(
                        """
                        select count(*)
                        from (
                            select normalized_name
                            from {}.technicians
                            where nullif(btrim(coalesce(normalized_name, '')), '') is not null
                            group by normalized_name
                            having count(*) > 1
                        ) duplicate_names
                        """
                    ).format(sql.Identifier(result["schema"]))
                )
                result["duplicate_normalized_name"] = int(cur.fetchone()[0])
        result["ok"] = True
        result["latency_ms"] = int((datetime.now() - started).total_seconds() * 1000)
    except Exception as exc:
        result["error"] = str(exc)
    return result


def _latest_integration_family_rows(
    rows: list[dict[str, Any]],
    integration_names: set[str],
) -> list[dict[str, Any]]:
    """Choose one newest snapshot from aliases of the same source system."""
    candidates = [
        row for row in rows
        if str(row.get("integration") or "").strip().upper() in integration_names
    ]
    if not candidates:
        return []

    def stamp(value: Any) -> float:
        if not isinstance(value, datetime):
            return float("-inf")
        try:
            return value.timestamp()
        except (OSError, OverflowError, ValueError):
            return float("-inf")

    newest_integration = max(
        integration_names,
        key=lambda name: max(
            (stamp(row.get("imported_at")) for row in candidates if str(row.get("integration") or "").strip().upper() == name),
            default=float("-inf"),
        ),
    )
    return [
        row for row in candidates
        if str(row.get("integration") or "").strip().upper() == newest_integration
    ]


def refresh_bima_kpro_reporting_canonical() -> dict[str, int]:
    """Build the read-optimized canonical report tables after source synchronization."""
    if not is_write_enabled():
        return {"canonical_orders": 0, "daily_aggregates": 0, "productivity_rows": 0}

    from bima_kpro_analysis import build_bima_kpro_report

    source_rows = fetch_latest_integration_data_rows(
        ["BIMA", "WFM", "WFM_DOWNLOAD", "KPRO", "KPRO_ENDSTATE"],
        limit=None,
    )
    bima_rows = _latest_integration_family_rows(source_rows, {"BIMA", "WFM", "WFM_DOWNLOAD"})
    # ENDSTATE is historical mapping/enrichment and must not replace the live
    # KPRO snapshot merely because it was imported later.
    kpro_rows = _latest_integration_family_rows(source_rows, {"KPRO"})
    kpro_mapping_rows = fetch_kpro_endstated_order_mapping()
    report = build_bima_kpro_report(
        bima_rows,
        kpro_rows,
        kpro_mapping_rows=kpro_mapping_rows,
        transaction="ALL",
        product="ALL",
        crm_order_type="ALL",
        order_category="ALL",
    )
    records_by_id: dict[str, dict[str, Any]] = {}
    for record in [*report.get("detail_records", []), *report.get("saldo_wo_records", [])]:
        canonical_id = str(record.get("canonical_id") or record.get("key") or "").strip()
        if canonical_id:
            records_by_id[canonical_id] = record

    schema = _schema_name()
    values = []
    for canonical_id, record in records_by_id.items():
        raw_payload = dict(record.get("raw")) if isinstance(record.get("raw"), dict) else {}
        related_work_orders = [
            str(value or "").strip()
            for value in record.get("related_work_orders", [])
            if str(value or "").strip()
        ]
        if related_work_orders:
            raw_payload["_related_work_orders"] = list(dict.fromkeys(related_work_orders))
        raw_payload["_bima_status"] = str(record.get("bima_status") or "")
        raw_payload["_kpro_status"] = str(record.get("kpro_status") or "")
        raw_payload["_bima_status_at"] = str(record.get("bima_status_at") or "")
        raw_payload["_kpro_status_at"] = str(record.get("kpro_status_at") or "")
        values.append(
            (
                canonical_id,
                str(record.get("work_order_no") or ""),
                str(record.get("sc_order") or ""),
                str(record.get("track_order") or ""),
                str(record.get("source") or ""),
                str(record.get("source_status") or ""),
                str(record.get("service_area") or ""),
                str(record.get("sto") or ""),
                str(record.get("area") or ""),
                str(record.get("status") or ""),
                str(record.get("transaction") or ""),
                str(record.get("product") or ""),
                str(record.get("crm_order_type") or ""),
                str(record.get("order_prefix") or ""),
                str(record.get("order_category") or ""),
                record.get("re_at"),
                record.get("ps_at"),
                record.get("schedule_at"),
                str(record.get("technician_nik") or ""),
                str(record.get("technician") or ""),
                str(record.get("customer") or ""),
                str(record.get("error") or ""),
                str(record.get("kpro_suberrorcode") or ""),
                str(record.get("kpro_technician_note") or ""),
                str(record.get("measurement") or ""),
                str(record.get("activity") or ""),
                str(record.get("engineer_memo") or ""),
                str(record.get("evidence") or ""),
                list(record.get("data_conflicts") or []),
                record.get("status_at"),
                str(record.get("operational_source") or record.get("source") or ""),
                "STATUS_CONFLICT" if "status" in list(record.get("data_conflicts") or []) else "VALID",
                json.dumps(raw_payload, default=str),
                _canonical_service_number(record, raw_payload),
            )
        )

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select set_config('statement_timeout', %s, true)",
                (str(max(_env_int("DB_BULK_STATEMENT_TIMEOUT_SECONDS", 180000), 180000)),),
            )
            dedupe_audit = report.get("dedupe_audit", {})
            for source_name, source_values, removed_key in (
                ("BIMA", bima_rows, "bima_duplicates_removed"),
                ("KPRO", kpro_rows, "kpro_duplicates_removed"),
            ):
                unique_count = max(
                    len(source_values) - int(dedupe_audit.get(removed_key, 0) or 0),
                    0,
                )
                cur.execute(
                    sql.SQL(
                        """
                        select unique_order_count
                        from {}.reporting_snapshot_audits
                        where source = %s
                        order by created_at desc limit 1
                        """
                    ).format(sql.Identifier(schema)),
                    (source_name,),
                )
                previous_audit = cur.fetchone()
                previous_unique = int(previous_audit[0] or 0) if previous_audit else 0
                ratio = (unique_count / previous_unique) if previous_unique else None
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.reporting_snapshot_audits (
                            source, imported_at, row_count, unique_order_count,
                            previous_unique_order_count, completeness_ratio,
                            validation_status, validation_detail
                        ) values (%s,%s,%s,%s,%s,%s,'VALID',%s)
                        """
                    ).format(sql.Identifier(schema)),
                    (
                        source_name,
                        max(
                            (row.get("imported_at") for row in source_values if row.get("imported_at")),
                            default=None,
                        ),
                        len(source_values), unique_count, previous_unique, ratio,
                        "Snapshot diterima dan dipakai untuk rekonsiliasi canonical",
                    ),
                )
            cur.execute(
                sql.SQL(
                    """
                    select canonical_order_id, work_order_no, final_status,
                           source, status_at, raw_payload
                    from {}.reporting_canonical_orders
                    """
                ).format(sql.Identifier(schema))
            )
            previous_rows = {
                str(row[0] or "").strip().upper(): {
                    "work_order_no": str(row[1] or ""),
                    "status": str(row[2] or ""),
                    "source": str(row[3] or ""),
                    "status_at": row[4],
                    "payload": row[5] if isinstance(row[5], dict) else {},
                }
                for row in cur.fetchall()
                if str(row[0] or "").strip()
            }
            for quarantined in report.get("quarantine_records", []):
                quarantine_id = str(quarantined.get("canonical_id") or "").strip().upper()
                if not quarantine_id:
                    continue
                quarantine_payload = (
                    dict(quarantined.get("raw"))
                    if isinstance(quarantined.get("raw"), dict)
                    else {}
                )
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.reporting_canonical_quarantine (
                            canonical_order_id, work_order_no, previous_status,
                            previous_source, reason, previous_payload
                        ) values (%s,%s,%s,%s,%s,%s::jsonb)
                        on conflict (canonical_order_id) do update set
                            work_order_no = excluded.work_order_no,
                            previous_status = excluded.previous_status,
                            previous_source = excluded.previous_source,
                            reason = excluded.reason,
                            missing_cycles = {}.reporting_canonical_quarantine.missing_cycles + 1,
                            last_missing_at = now(), resolved_at = null,
                            previous_payload = excluded.previous_payload
                        """
                    ).format(sql.Identifier(schema), sql.Identifier(schema)),
                    (
                        quarantine_id,
                        str(quarantined.get("work_order_no") or ""),
                        str(quarantined.get("status") or ""),
                        "KPRO",
                        "KPRO-only dari snapshot stale saat BIMA aktif",
                        json.dumps(quarantine_payload, default=str),
                    ),
                )
            incoming_rows = {
                str(value[0] or "").strip().upper(): value
                for value in values
                if str(value[0] or "").strip()
            }
            missing_ids = sorted(set(previous_rows) - set(incoming_rows))
            reappeared_ids = sorted(set(incoming_rows) & set(previous_rows))

            for canonical_id in missing_ids:
                previous = previous_rows[canonical_id]
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.reporting_canonical_quarantine (
                            canonical_order_id, work_order_no, previous_status,
                            previous_source, reason, previous_payload
                        ) values (%s,%s,%s,%s,%s,%s::jsonb)
                        on conflict (canonical_order_id) do update set
                            work_order_no = excluded.work_order_no,
                            previous_status = excluded.previous_status,
                            previous_source = excluded.previous_source,
                            reason = excluded.reason,
                            missing_cycles = {}.reporting_canonical_quarantine.missing_cycles + 1,
                            last_missing_at = now(), resolved_at = null,
                            previous_payload = excluded.previous_payload
                        """
                    ).format(sql.Identifier(schema), sql.Identifier(schema)),
                    (
                        canonical_id,
                        previous["work_order_no"],
                        previous["status"],
                        previous["source"],
                        "Tidak ditemukan pada snapshot canonical terbaru",
                        json.dumps(previous["payload"], default=str),
                    ),
                )
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.reporting_reconciliation_audits (
                            canonical_order_id, work_order_no, event_type,
                            previous_status, status_source, status_at, detail
                        ) values (%s,%s,'MISSING',%s,%s,%s,%s::jsonb)
                        """
                    ).format(sql.Identifier(schema)),
                    (
                        canonical_id, previous["work_order_no"], previous["status"],
                        previous["source"], previous["status_at"],
                        json.dumps({"reason": "absent_from_latest_snapshot"}),
                    ),
                )

            if reappeared_ids:
                cur.execute(
                    sql.SQL(
                        """
                        update {}.reporting_canonical_quarantine
                        set resolved_at = now()
                        where canonical_order_id = any(%s) and resolved_at is null
                        """
                    ).format(sql.Identifier(schema)),
                    (reappeared_ids,),
                )

            for canonical_id, current in incoming_rows.items():
                previous = previous_rows.get(canonical_id)
                current_status = str(current[9] or "")
                if previous and previous["status"] != current_status:
                    event_type = "STATUS_CHANGED"
                elif "status" in list(current[28] or []):
                    event_type = "STATUS_CONFLICT"
                else:
                    continue
                raw_payload = json.loads(current[32]) if current[32] else {}
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.reporting_reconciliation_audits (
                            canonical_order_id, work_order_no, event_type,
                            previous_status, current_status, bima_status,
                            kpro_status, status_source, status_at, detail
                        ) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                        """
                    ).format(sql.Identifier(schema)),
                    (
                        canonical_id, str(current[1] or ""), event_type,
                        previous["status"] if previous else "", current_status,
                        str(raw_payload.get("_bima_status") or ""),
                        str(raw_payload.get("_kpro_status") or ""),
                        str(current[30] or ""), current[29],
                        json.dumps({"data_conflicts": list(current[28] or [])}),
                    ),
                )
            cur.execute(sql.SQL("delete from {}.reporting_canonical_orders").format(sql.Identifier(schema)))
            if values:
                cur.executemany(
                    sql.SQL(
                        """
                        insert into {}.reporting_canonical_orders (
                            canonical_order_id, work_order_no, sc_order, track_order,
                            source, source_status, service_area, sto, area, final_status,
                            transaction_type, product, crm_order_type, order_prefix,
                            order_category, re_at, ps_at, schedule_at, technician_nik,
                            technician_name, customer, kendala, suberrorcode,
                            technician_note, measurement, activity, engineer_memo,
                            evidence, data_conflicts, status_at, operational_source,
                            reconciliation_state, raw_payload, service_number
                        ) values (
                            %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                            %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                            %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                            %s,%s,%s::jsonb,%s
                        )
                        """
                    ).format(sql.Identifier(schema)),
                    values,
                )
            cur.execute(
                sql.SQL(
                    """
                    with resolved_area as (
                        select distinct on (co.canonical_order_id)
                            co.canonical_order_id,
                            coalesce(
                                nullif(upper(trim(odc_map.area)), ''),
                                nullif(upper(trim(wo.area)), '')
                            ) as area
                        from {schema}.reporting_canonical_orders co
                        join {schema}.work_orders wo
                          on wo.order_key in (co.work_order_no, co.sc_order, co.canonical_order_id)
                          or wo.wonum = co.work_order_no
                          or wo.sc_order = co.sc_order
                        left join {schema}.kpro_odc_area_mapping odc_map
                          on odc_map.odc = upper(
                              replace(
                                  split_part(split_part(coalesce(wo.odp, ''), ' ', 1), '/', 1),
                                  'ODP-',
                                  'ODC-'
                              )
                          )
                        where (
                            coalesce(nullif(upper(trim(co.area)), ''), 'BELUM TERMAPPING')
                                in ('BELUM TERMAPPING', '-', 'UNKNOWN', 'PAMASUKA')
                            or upper(trim(co.area)) ~ '^AREA[[:space:]]*[0-9]+$'
                            or upper(trim(co.area)) = upper(trim(co.sto))
                        )
                          and coalesce(
                              nullif(upper(trim(odc_map.area)), ''),
                              nullif(upper(trim(wo.area)), '')
                          ) not in ('BELUM TERMAPPING', '-', 'UNKNOWN', 'PAMASUKA')
                          and coalesce(
                              nullif(upper(trim(odc_map.area)), ''),
                              nullif(upper(trim(wo.area)), '')
                          ) !~ '^AREA[[:space:]]*[0-9]+$'
                          and coalesce(
                              nullif(upper(trim(odc_map.area)), ''),
                              nullif(upper(trim(wo.area)), '')
                          ) <> upper(trim(co.sto))
                        order by co.canonical_order_id,
                                 (nullif(upper(trim(odc_map.area)), '') is not null) desc,
                                 wo.updated_at desc
                    )
                    update {schema}.reporting_canonical_orders co
                    set area = resolved.area, refreshed_at = now()
                    from resolved_area resolved
                    where resolved.canonical_order_id = co.canonical_order_id
                    """
                ).format(schema=sql.Identifier(schema))
            )
            cur.execute(
                sql.SQL(
                    """
                    update {schema}.reporting_canonical_orders
                    set area = upper(trim(sto)), refreshed_at = now()
                    where (
                        upper(trim(coalesce(area, ''))) in ('', '-', 'UNKNOWN', 'BELUM TERMAPPING', 'PAMASUKA')
                        or upper(trim(coalesce(area, ''))) ~ '^AREA[[:space:]]*[0-9]+$'
                    )
                      and upper(trim(coalesce(sto, ''))) not in ('', '-', 'UNKNOWN', 'BELUM TERMAPPING')
                    """
                ).format(schema=sql.Identifier(schema))
            )
            cur.execute(
                sql.SQL(
                    """
                    update {schema}.reporting_canonical_orders
                    set service_area = 'SA MUARA TEWEH', refreshed_at = now()
                    where upper(replace(coalesce(service_area, ''), ' ', ''))
                          in ('SAMUARATEWEH', 'SAMUARATAWEH')
                    """
                ).format(schema=sql.Identifier(schema))
            )
            # Enrich once per canonical refresh; readers no longer scan raw JSON.
            cur.execute(
                sql.SQL(
                    """
                    select co.canonical_order_id,
                           wo.bima_raw->>'Service No.', wo.bima_raw->>'Service No',
                           wo.bima_raw->>'SERVICENUM', wo.kpro_raw->>'SERVICENUM',
                           wo.kpro_raw->>'SERVICE_NO', wo.kpro_raw->>'Service No',
                           wo.service_no
                    from {schema}.reporting_canonical_orders co
                    join lateral (
                        select w.* from {schema}.work_orders w
                        where w.order_key in (co.work_order_no, co.sc_order, co.canonical_order_id)
                           or w.wonum = co.work_order_no or w.sc_order = co.sc_order
                        order by w.updated_at desc limit 1
                    ) wo on true
                    where coalesce(co.service_number, '') = ''
                    """
                ).format(schema=sql.Identifier(schema))
            )
            service_number_updates = []
            for fallback_row in cur.fetchall():
                normalized = next(
                    (value for value in
                     (_normalize_canonical_service_number(item) for item in fallback_row[1:])
                     if value),
                    "",
                )
                if normalized:
                    service_number_updates.append((normalized, fallback_row[0]))
            if service_number_updates:
                cur.executemany(
                    sql.SQL(
                        "update {}.reporting_canonical_orders set service_number=%s where canonical_order_id=%s"
                    ).format(sql.Identifier(schema)),
                    service_number_updates,
                )
            cur.execute(sql.SQL("delete from {}.reporting_daily_aggregates").format(sql.Identifier(schema)))
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.reporting_daily_aggregates (
                        report_date, service_area, sto, transaction_type, product,
                        crm_order_type, order_category, re_count, ps_count,
                        wfm_count, potential_count
                    )
                    with metric_events as (
                        select re_at::date as report_date, service_area, sto,
                               transaction_type, product, crm_order_type, order_category,
                               1 as re_count, 0 as ps_count, 0 as wfm_count,
                               0 as potential_count
                        from {}.reporting_canonical_orders
                        where re_at is not null
                        union all
                        select ps_at::date, service_area, sto,
                               transaction_type, product, crm_order_type, order_category,
                               0, 1, 0, 0
                        from {}.reporting_canonical_orders
                        where final_status = 'COMPWORK' and ps_at is not null
                        union all
                        select status_at::date, service_area, sto,
                               transaction_type, product, crm_order_type, order_category,
                               0, 0, 1, 0
                        from {}.reporting_canonical_orders
                        where final_status in ('WORKFAIL','CANCLWORK') and status_at is not null
                        union all
                        select current_date, service_area, sto,
                               transaction_type, product, crm_order_type, order_category,
                               0, 0, 0, 1
                        from {}.reporting_canonical_orders
                        where final_status in ('INSTCOMP','ACTCOMP','VALSTART','VALCOMP')
                    )
                    select report_date, service_area, sto,
                           transaction_type, product, crm_order_type, order_category,
                           sum(re_count)::int, sum(ps_count)::int,
                           sum(wfm_count)::int, sum(potential_count)::int
                    from metric_events
                    group by 1,2,3,4,5,6,7
                    """
                ).format(
                    sql.Identifier(schema), sql.Identifier(schema),
                    sql.Identifier(schema), sql.Identifier(schema),
                    sql.Identifier(schema),
                )
            )
            cur.execute(sql.SQL("delete from {}.reporting_technician_productivity_daily").format(sql.Identifier(schema)))
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.reporting_technician_productivity_daily (
                        report_date, technician_nik, technician_name, order_category,
                        transaction_type, product, crm_order_type, service_area, sto,
                        compwork_count
                    )
                    select ps_at::date, technician_nik, max(technician_name),
                           order_category, transaction_type, product, crm_order_type,
                           service_area, sto, count(*)::int
                    from {}.reporting_canonical_orders
                    where final_status = 'COMPWORK'
                      and ps_at is not null
                      and technician_nik <> ''
                    group by 1,2,4,5,6,7,8,9
                    """
                ).format(sql.Identifier(schema), sql.Identifier(schema))
            )
            cur.execute(sql.SQL("select count(*) from {}.reporting_daily_aggregates").format(sql.Identifier(schema)))
            daily_count = int(cur.fetchone()[0])
            cur.execute(sql.SQL("select count(*) from {}.reporting_technician_productivity_daily").format(sql.Identifier(schema)))
            productivity_count = int(cur.fetchone()[0])
    return {
        "canonical_orders": len(values),
        "daily_aggregates": daily_count,
        "productivity_rows": productivity_count,
    }


def fetch_bima_kpro_reporting_details(
    *,
    report_date: date,
    metric: str,
    transactions: list[str],
    products: list[str],
    crm_order_types: list[str],
    order_categories: list[str],
    service_area: str = "",
    sto: str = "",
    area: str = "",
    manja: str = "",
    re_period: str = "",
    technician_nik: str = "",
    search: str = "",
    column_filters: dict[str, str] | None = None,
    page: int = 1,
    per_page: int | None = 10,
    sort_key: str = "date_created",
    sort_order: str = "desc",
) -> dict[str, Any] | None:
    """Query a detail page without rebuilding the complete report in Python."""
    if not is_read_enabled():
        return None
    report_date = _parse_optional_date(report_date) or date.today()
    schema = _schema_name()
    metric_key = str(metric or "RE_HI").strip().upper().replace(" ", "_")
    conditions: list[sql.Composable] = []
    params: list[Any] = []

    if metric_key.startswith("SALDO_WO"):
        conditions.append(sql.SQL("final_status = 'STARTWORK'"))
        if metric_key == "SALDO_WO_AGE_1_3":
            conditions.append(sql.SQL("(%s - schedule_at::date) between 1 and 3"))
            params.append(report_date)
        elif metric_key == "SALDO_WO_AGE_4_7":
            conditions.append(sql.SQL("(%s - schedule_at::date) between 4 and 7"))
            params.append(report_date)
        elif metric_key == "SALDO_WO_AGE_GT_7":
            conditions.append(sql.SQL("(%s - schedule_at::date) > 7"))
            params.append(report_date)
    elif metric_key == "TECHNICIAN_PRODUCTIVITY":
        conditions.append(sql.SQL("final_status = 'COMPWORK' and ps_at::date = %s"))
        params.append(report_date)
    elif metric_key in {"PS", "PS_HI", "PS_RE"}:
        conditions.append(sql.SQL("final_status = 'COMPWORK' and ps_at::date = %s"))
        params.append(report_date)
    elif metric_key == "WFM":
        conditions.append(sql.SQL("status_at::date = %s and final_status in ('WORKFAIL','CANCLWORK')"))
        params.append(report_date)
    elif metric_key == "POTENSI":
        conditions.append(sql.SQL("final_status in ('INSTCOMP','ACTCOMP','VALSTART','VALCOMP')"))
    elif metric_key == "ESTIMASI":
        conditions.append(
            sql.SQL(
                "((final_status = 'COMPWORK' and ps_at::date = %s) or "
                "final_status in ('INSTCOMP','ACTCOMP','VALSTART','VALCOMP'))"
            )
        )
        params.append(report_date)
    elif metric_key.startswith("FINAL_STATUS_"):
        conditions.append(sql.SQL("re_at::date = %s and final_status = %s"))
        params.extend([report_date, metric_key.removeprefix("FINAL_STATUS_")])
    elif metric_key.startswith("ACTIVITY_"):
        conditions.append(
            sql.SQL(
                "re_at::date = %s and trim(both '_' from upper(regexp_replace(coalesce(activity,''), '[^A-Za-z0-9]+', '_', 'g'))) = %s"
            )
        )
        params.extend([report_date, metric_key.removeprefix("ACTIVITY_")])
    else:
        conditions.append(sql.SQL("re_at::date = %s"))
        params.append(report_date)
        re_period_condition = {
            "RE_DINI_HARI": "extract(hour from re_at) >= 0 and extract(hour from re_at) < 7",
            "RE_PAGI": "extract(hour from re_at) >= 7 and extract(hour from re_at) < 10",
            "RE_SIANG": "extract(hour from re_at) >= 10 and extract(hour from re_at) < 15",
            "RE_SORE": "extract(hour from re_at) >= 15 and extract(hour from re_at) < 17",
            "RE_MALAM": "extract(hour from re_at) >= 17",
        }.get(metric_key)
        if re_period_condition:
            conditions.append(sql.SQL(re_period_condition))

    def add_multi(column: str, values: list[str], *, allow_blank: bool = False) -> None:
        clean = [str(value).strip().upper() for value in values if str(value).strip() and str(value).strip().upper() != "ALL"]
        if clean:
            condition = (
                sql.SQL("(coalesce({}, '') = '' or upper({}) = any(%s))").format(
                    sql.Identifier(column), sql.Identifier(column)
                )
                if allow_blank
                else sql.SQL("upper({}) = any(%s)").format(sql.Identifier(column))
            )
            conditions.append(condition)
            params.append(clean)

    add_multi("transaction_type", transactions, allow_blank=True)
    add_multi("product", products)
    add_multi("crm_order_type", crm_order_types)
    add_multi("order_category", order_categories)
    for column, value in (("service_area", service_area), ("sto", sto), ("area", area)):
        if str(value or "").strip():
            conditions.append(sql.SQL("upper({}) = %s").format(sql.Identifier(column)))
            params.append(str(value).strip().upper())
    if str(technician_nik or "").strip():
        conditions.append(sql.SQL("%s = any(assigned_technician_niks)"))
        params.append(str(technician_nik).strip())
    period_condition = {
        "RE_DINI_HARI": "extract(hour from re_at) >= 0 and extract(hour from re_at) < 7",
        "RE_PAGI": "extract(hour from re_at) >= 7 and extract(hour from re_at) < 10",
        "RE_SIANG": "extract(hour from re_at) >= 10 and extract(hour from re_at) < 15",
        "RE_SORE": "extract(hour from re_at) >= 15 and extract(hour from re_at) < 17",
        "RE_MALAM": "extract(hour from re_at) >= 17",
    }.get(str(re_period or "").strip().upper().replace(" ", "_"))
    if period_condition:
        conditions.append(sql.SQL(period_condition))
    saldo_re = str(re_period or "").strip().upper()
    if saldo_re in {"SALDO_RE_OLD", "SALDO_RE_TODAY", "SALDO_RE_UNKNOWN"}:
        clause = {"SALDO_RE_OLD": "re_at::date < %s", "SALDO_RE_TODAY": "re_at::date = %s", "SALDO_RE_UNKNOWN": "(re_at is null or re_at::date > %s)"}[saldo_re]
        conditions.append(sql.SQL(clause)); params.append(report_date)
    if str(manja or "").strip():
        manja_key = str(manja).strip().upper()
        manja_condition = {
            "FUTURE": "schedule_at::date > %s",
            "EMPTY": "schedule_at is null and %s::date is not null",
            "H-": "schedule_at::date < %s",
            "HI": "schedule_at::date = %s",
            "H+": "schedule_at::date = %s + 1",
            "H++": "schedule_at::date = %s + 2",
            "H+++ DAN SETERUSNYA": "schedule_at::date > %s + 2",
        }.get(manja_key)
        if manja_condition:
            conditions.append(sql.SQL(manja_condition))
            params.append(report_date)
    if search.strip():
        conditions.append(
            sql.SQL(
                """
                concat_ws(' ', canonical_order_id, work_order_no, sc_order, track_order,
                          service_area, sto, area, final_status, assigned_technician_nik,
                          assigned_technician, assigned_field_status, customer, kendala, suberrorcode, activity)
                ilike %s
                """
            )
        )
        params.append(f"%{search.strip()}%")

    filter_columns = {
        "order_no": "canonical_order_id",
        "work_order_no": "work_order_no",
        "source": "source_status",
        "service_area": "service_area",
        "sto": "sto",
        "area": "area",
        "final_status": "final_status",
        "crm_order_type": "crm_order_type",
        "technician": "assigned_technician",
        "field_status": "assigned_field_status",
        "customer": "customer",
        "kendala": "kendala",
        "suberrorcode": "suberrorcode",
        "catatan_teknisi": "technician_note",
        "measurement": "measurement",
        "activity": "activity",
        "engineer_memo": "engineer_memo",
        "evidence": "evidence",
        "order_category": "order_category",
        "data_conflicts": "data_conflicts",
    }
    exact_filter_fields = {"source", "service_area", "sto", "final_status", "crm_order_type", "order_category"}
    for field, expected in (column_filters or {}).items():
        text = str(expected or "").strip()
        column = filter_columns.get(field)
        if not text:
            continue
        if field in {"date_created", "date_modified", "schedule_date"}:
            date_column = {"date_created": "re_at", "date_modified": "ps_at", "schedule_date": "schedule_at"}[field]
            conditions.append(sql.SQL("to_char({}, 'DD/MM/YYYY HH24:MI:SS') ilike %s").format(sql.Identifier(date_column)))
            params.append(f"%{text}%")
            continue
        if field == "overdue_days":
            conditions.append(sql.SQL("greatest(0, %s - schedule_at::date)::text ilike %s"))
            params.extend([report_date, f"%{text}%"])
            continue
        if field == "manja":
            manja_filter_condition = {
                "FUTURE": "schedule_at::date > %s",
            "EMPTY": "schedule_at is null and %s::date is not null",
            "H-": "schedule_at::date < %s",
                "HI": "schedule_at::date = %s",
                "H+": "schedule_at::date = %s + 1",
                "H++": "schedule_at::date = %s + 2",
                "H+++ DAN SETERUSNYA": "schedule_at::date > %s + 2",
            }.get(text.upper())
            if manja_filter_condition:
                conditions.append(sql.SQL(manja_filter_condition))
                params.append(report_date)
            continue
        if not column:
            continue
        if field in exact_filter_fields:
            conditions.append(sql.SQL("upper({}) = %s").format(sql.Identifier(column)))
            params.append(text.upper())
        else:
            conditions.append(sql.SQL("coalesce({}::text, '') ilike %s").format(sql.Identifier(column)))
            params.append(f"%{text}%")

    sort_map = {
        "order_no": "canonical_order_id",
        "source": "source_status",
        "service_area": "service_area",
        "sto": "sto",
        "area": "area",
        "final_status": "final_status",
        "date_created": "re_at",
        "date_modified": "ps_at",
        "schedule_date": "schedule_at",
        "technician": "assigned_technician",
        "field_status": "assigned_field_status",
        "customer": "customer",
    }
    sort_column = sort_map.get(sort_key, "re_at")
    direction = sql.SQL("ASC") if str(sort_order).lower() == "asc" else sql.SQL("DESC")
    safe_page = max(1, int(page))
    safe_per_page = None if per_page is None else max(10, min(50000, int(per_page)))
    offset = (safe_page - 1) * safe_per_page if safe_per_page is not None else 0
    where_sql = sql.SQL(" and ").join(conditions) if conditions else sql.SQL("true")

    from popup_assignment import reporting_source
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select canonical_order_id as order_no, work_order_no, sc_order, track_order,
                           coalesce(nullif(source_status,''), source) as source,
                           service_area, sto, area, final_status, transaction_type as transaction,
                           product, crm_order_type, order_prefix, order_category,
                           to_char(re_at, 'DD/MM/YYYY HH24:MI:SS') as date_created,
                           to_char(ps_at, 'DD/MM/YYYY HH24:MI:SS') as date_modified,
                           to_char(schedule_at, 'DD/MM/YYYY HH24:MI:SS') as schedule_date,
                           case when schedule_at is null then ''
                                when schedule_at::date < %s then 'H-'
                                when schedule_at::date = %s then 'HI'
                                when schedule_at::date = %s + 1 then 'H+'
                                when schedule_at::date = %s + 2 then 'H++'
                                else 'H+++ DAN SETERUSNYA' end as manja,
                           greatest(0, %s - schedule_at::date) as overdue_days,
                           assigned_technician as technician, assigned_technician_nik as technician_nik, customer,
                           web_work_order_id as work_order_id, web_assignment_id as assignment_id, assigned_technician_niks,
                           assigned_field_status as field_status, to_char(assigned_field_status_at, 'DD/MM/YYYY HH24:MI:SS') as field_status_at,
                           kendala, suberrorcode, technician_note as catatan_teknisi,
                           measurement, activity, engineer_memo, evidence,
                           array_to_string(data_conflicts, ', ') as data_conflicts,
                           count(*) over()::int as _total
                    from {}
                    where {}
                    order by {} {} nulls last
                    limit %s offset %s
                    """
                ).format(
                    reporting_source(schema),
                    where_sql,
                    sql.Identifier(sort_column),
                    direction,
                ),
                [report_date, report_date, report_date, report_date, report_date, *params, safe_per_page, offset],
            )
            columns = [desc.name for desc in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]
            total = int(rows[0].pop("_total", 0)) if rows else 0
    page_count = max(1, (total + safe_per_page - 1) // safe_per_page) if safe_per_page is not None else 1
    facet_fields = ("source", "service_area", "sto", "final_status", "crm_order_type", "order_category")
    facets = {
        field: sorted({str(row.get(field) or "") for row in rows if row.get(field)})
        for field in facet_fields
    }
    return {
        "rows": rows,
        "total": total,
        "page": min(safe_page, page_count),
        "page_count": page_count,
        "per_page": safe_per_page,
        "facets": facets,
    }


FFG_MEASUREMENT_STATUSES = {
    "BELUM_DIUKUR", "ONLINE_SPEC", "ONLINE_UNDERSPEC", "LOS", "OFFLINE",
    "DYING_GASP", "INVALID_NULL", "NOT_FOUND", "NO_USAGE", "BUKAN_TREG6", "ERROR",
}
FFG_CONTINUOUS_RISK_STATUSES = {
    "ONLINE_UNDERSPEC", "LOS", "OFFLINE", "DYING_GASP", "INVALID_NULL",
    "NOT_FOUND", "NO_USAGE", "BUKAN_TREG6", "ERROR",
}


def get_ffg_monitoring_settings() -> dict[str, Any]:
    if not is_read_enabled():
        return {}
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("select * from {}.ffg_monitoring_settings where id=1").format(sql.Identifier(schema)))
            row = cur.fetchone()
            if not row:
                return {}
            return dict(zip([item.name for item in cur.description], row))


def update_ffg_monitoring_settings(
    *, enabled: bool, interval_minutes: int, categories: list[str] | None = None,
    service_area: str = "", sto: str = "", updated_by: str = "WEB FFG",
) -> dict[str, Any]:
    if not is_write_enabled():
        raise RuntimeError("Database write belum aktif")
    interval = int(interval_minutes or 30)
    if interval not in {15, 30, 60}:
        raise ValueError("Interval monitoring harus 15, 30, atau 60 menit")
    clean_categories = [
        str(value).strip().upper() for value in (categories or [])
        if str(value).strip().upper() in {"AO", "MO", "PDA", "INDIBIZ"}
    ] or ["AO", "MO", "PDA", "INDIBIZ"]
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """update {}.ffg_monitoring_settings
                       set enabled=%s, interval_minutes=%s, categories=%s::jsonb,
                           service_area=%s, sto=%s,
                           next_run_at=case when %s then now() else null end,
                           updated_by=%s, updated_at=now()
                       where id=1 returning *"""
                ).format(sql.Identifier(schema)),
                (bool(enabled), interval, _json_dump(clean_categories), service_area.strip().upper(),
                 sto.strip().upper(), bool(enabled), str(updated_by or "WEB FFG")[:200]),
            )
            row = cur.fetchone()
            return dict(zip([item.name for item in cur.description], row)) if row else {}


def _ffg_candidate_scope(
    *,
    as_of: date,
    categories: list[str] | None = None,
    service_area: str = "",
    sto: str = "",
) -> tuple[list[str], list[Any], list[str]]:
    clean_categories = [
        str(value).strip().upper() for value in (categories or [])
        if str(value).strip().upper() not in {"", "ALL", "SEMUA"}
    ]
    conditions = [
        "upper(co.final_status) = 'COMPWORK'",
        "co.ps_at is not null",
        "co.ps_at::date <= %s",
        "(co.ps_at::date + interval '60 days')::date >= %s",
    ]
    params: list[Any] = [as_of, as_of]
    if clean_categories:
        conditions.append(
            "(case when upper(co.order_prefix)='SC' or upper(co.product)='INDIBIZ' "
            "then 'INDIBIZ' else upper(co.order_prefix) end) = any(%s)"
        )
        params.append(clean_categories)
    if service_area:
        conditions.append("upper(co.service_area) = %s")
        params.append(service_area.strip().upper())
    if sto:
        conditions.append("upper(co.sto) = %s")
        params.append(sto.strip().upper())
    return conditions, params, clean_categories


def fetch_ffg_measurement_control(
    *,
    as_of: date,
    categories: list[str] | None = None,
    service_area: str = "",
    sto: str = "",
) -> dict[str, Any]:
    """Return one date/scope cycle separately from the latest stored results."""
    if not is_read_enabled():
        return {}
    schema = _schema_name()
    conditions, scope_params, clean_categories = _ffg_candidate_scope(
        as_of=as_of, categories=categories, service_area=service_area, sto=sto,
    )
    where_sql = " and ".join(conditions)
    scope = {
        "categories": clean_categories,
        "service_area": service_area.strip().upper(),
        "sto": sto.strip().upper(),
    }
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                with candidates as (
                    select distinct btrim(coalesce(co.service_number,'')) service_number
                    from {schema}.reporting_canonical_orders co where {where_sql}
                )
                select
                    count(*) filter(where service_number ~ '^[0-9]{{6,}}$'),
                    count(*) filter(where service_number !~ '^[0-9]{{6,}}$' or service_number=''),
                    count(*) filter(where service_number ~ '^[0-9]{{6,}}$' and exists(
                        select 1 from {schema}.ffg_measurement_history fh
                        where fh.service_number=candidates.service_number and fh.measured_at::date=%s))
                from candidates
                """,
                [*scope_params, as_of],
            )
            valid, invalid, measured_today = cur.fetchone()

            common_cycle_sql = (
                "job_type='FFG_MEASURE' and payload->>'as_of'=%s "
                "and ((payload ? 'scope' and payload->'scope'=%s::jsonb) or not(payload ? 'scope'))"
            )
            cur.execute(
                f"""select coalesce(payload->>'cycle_id','')
                    from {schema}.integration_job_queue
                    where {common_cycle_sql} and status in ('PENDING','RUNNING','PAUSED_AUTH')
                    order by created_at desc,id desc limit 1""",
                (as_of.isoformat(), _json_dump(scope)),
            )
            cycle_row = cur.fetchone()
            if cycle_row is None:
                cur.execute(
                    f"""select coalesce(payload->>'cycle_id','')
                        from {schema}.integration_job_queue
                        where {common_cycle_sql}
                        order by created_at desc,id desc limit 1""",
                    (as_of.isoformat(), _json_dump(scope)),
                )
                cycle_row = cur.fetchone()
            cycle_id = str(cycle_row[0] or "") if cycle_row else ""

            cur.execute(
                f"""
                with candidates as (
                    select distinct btrim(coalesce(co.service_number,'')) service_number
                    from {schema}.reporting_canonical_orders co
                    where {where_sql}
                      and btrim(coalesce(co.service_number,'')) ~ '^[0-9]{{6,}}$'
                )
                select jobs.id,jobs.status,jobs.worker_id,jobs.attempts,jobs.created_at,
                       jobs.claimed_at,jobs.heartbeat_at,jobs.completed_at,jobs.last_error,jobs.result,
                       coalesce(progress.item_count,0) item_count,
                       coalesce(progress.completed_items,0) completed_items
                from {schema}.integration_job_queue jobs
                left join lateral (
                    select count(*) item_count,
                           count(*) filter(where exists(
                               select 1 from {schema}.ffg_measurement_history history
                               where history.integration_job_id=jobs.id
                                 and history.service_number=item->>'service_number'
                           )) completed_items
                    from jsonb_array_elements(coalesce(jobs.payload->'items','[]'::jsonb)) item
                    where exists(
                        select 1 from candidates
                        where candidates.service_number=item->>'service_number'
                    )
                ) progress on true
                where jobs.job_type='FFG_MEASURE' and jobs.payload->>'as_of'=%s
                  and coalesce(jobs.payload->>'cycle_id','')=%s
                order by jobs.id asc limit 100
                """,
                [*scope_params, as_of.isoformat(), cycle_id],
            )
            columns = [desc.name for desc in cur.description]
            jobs = [
                dict(zip(columns, row)) for row in cur.fetchall()
                if int(row[columns.index("item_count")] or 0) > 0
            ]
            job_ids = [int(job["id"]) for job in jobs]
            result_counts = {status: 0 for status in FFG_MEASUREMENT_STATUSES}
            if job_ids:
                cur.execute(
                    f"""with candidates as (
                            select distinct btrim(coalesce(co.service_number,'')) service_number
                            from {schema}.reporting_canonical_orders co
                            where {where_sql}
                              and btrim(coalesce(co.service_number,'')) ~ '^[0-9]{{6,}}$'
                        )
                        select history.measurement_status,count(distinct history.service_number)
                        from {schema}.ffg_measurement_history history
                        where history.integration_job_id=any(%s)
                          and exists(select 1 from candidates where candidates.service_number=history.service_number)
                        group by history.measurement_status""",
                    [*scope_params, job_ids],
                )
                for status, count in cur.fetchall():
                    result_counts[str(status)] = int(count or 0)
            result_counts["MEASURE_ERROR"] = sum(
                result_counts.get(status, 0)
                for status in ("NOT_FOUND", "NO_USAGE", "BUKAN_TREG6", "ERROR")
            )
            cur.execute(
                f"""
                with candidates as (
                    select distinct btrim(coalesce(co.service_number,'')) service_number
                    from {schema}.reporting_canonical_orders co where {where_sql}
                )
                select max(history.measured_at) from {schema}.ffg_measurement_history history
                where exists(select 1 from candidates where candidates.service_number=history.service_number)
                """,
                scope_params,
            )
            last_result_at = cur.fetchone()[0]
            cur.execute(
                f"""select max(heartbeat_at)
                    from {schema}.integration_job_queue
                    where job_type='FFG_MEASURE' and status='RUNNING'
                      and heartbeat_at >= now() - interval '90 seconds'"""
            )
            active_worker_heartbeat = cur.fetchone()[0]

    valid_count = int(valid or 0)
    measured_count = int(measured_today or 0)
    queued_count = sum(int(job.get("item_count") or 0) for job in jobs)
    completed_count = sum(int(job.get("completed_items") or 0) for job in jobs)
    for job in jobs:
        item_count = int(job.get("item_count") or 0)
        completed_items = int(job.get("completed_items") or 0)
        job["progress_percent"] = round(completed_items / item_count * 100, 1) if item_count else 0.0
    statuses = {str(job.get("status") or "") for job in jobs}
    if "PAUSED_AUTH" in statuses:
        worker_status = "AUTH_REQUIRED"
    elif "RUNNING" in statuses:
        worker_status = "RUNNING"
    elif "PENDING" in statuses and active_worker_heartbeat is not None:
        worker_status = "RUNNING"
    elif "PENDING" in statuses:
        worker_status = "WAITING_WORKER"
    elif "ERROR" in statuses:
        worker_status = "ERROR"
    elif jobs and statuses == {"SUCCESS"}:
        worker_status = "COMPLETE"
    else:
        worker_status = "IDLE"
    return {
        "valid": valid_count,
        "invalid": int(invalid or 0),
        "measured_today": measured_count,
        "pending_today": max(0, valid_count - measured_count),
        "cycle_id": cycle_id,
        "cycle_queued": queued_count,
        "cycle_completed": completed_count,
        "cycle_remaining": max(0, queued_count - completed_count),
        "cycle_progress": round(completed_count / queued_count * 100, 1) if queued_count else 0.0,
        "cycle_results": result_counts,
        "worker_status": worker_status,
        "last_heartbeat_at": max(
            [job.get("heartbeat_at") for job in jobs if job.get("heartbeat_at")]
            + ([active_worker_heartbeat] if active_worker_heartbeat else []),
            default=None,
        ),
        "worker_busy_other_cycle": bool(
            active_worker_heartbeat is not None and "RUNNING" not in statuses
        ),
        "last_result_at": last_result_at,
        "cycle_active": bool(statuses & {"PENDING", "RUNNING", "PAUSED_AUTH"}),
        "filter_scope": scope,
        "legacy_cycle": bool(jobs and not cycle_id),
        "jobs": jobs,
    }


def enqueue_ffg_measurement_jobs(
    *,
    as_of: date,
    requested_by: str,
    only_unmeasured: bool = True,
    batch_size: int = 1000,
    categories: list[str] | None = None,
    service_area: str = "",
    sto: str = "",
    measurement_statuses: list[str] | None = None,
    report_on_complete: bool = True,
) -> dict[str, Any]:
    """Queue one scoped cycle in deterministic batches of at most 1000."""
    if not is_write_enabled():
        raise RuntimeError("Database write belum aktif")
    safe_batch_size = max(1, min(int(batch_size or 1000), 1000))
    schema = _schema_name()
    conditions, params, clean_categories = _ffg_candidate_scope(
        as_of=as_of, categories=categories, service_area=service_area, sto=sto,
    )
    where_sql = " and ".join(conditions)
    clean_measurement_statuses = [
        str(value).strip().upper() for value in (measurement_statuses or [])
        if str(value).strip().upper() in FFG_MEASUREMENT_STATUSES
    ]
    if clean_measurement_statuses:
        where_sql += (
            f" and exists (select 1 from {schema}.ffg_service_measurements fm "
            "where fm.canonical_order_id=co.canonical_order_id and fm.measurement_status=any(%s))"
        )
        params.append(clean_measurement_statuses)
    scope = {
        "categories": clean_categories,
        "service_area": service_area.strip().upper(),
        "sto": sto.strip().upper(),
    }
    history_filter = sql.SQL("")
    if only_unmeasured:
        history_filter = sql.SQL(
            """and not exists (
                select 1 from {}.ffg_measurement_history fh
                where fh.service_number=btrim(co.service_number) and fh.measured_at::date=%s
            )"""
        ).format(sql.Identifier(schema))
        params.append(as_of)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""select id,status,jsonb_array_length(coalesce(payload->'items','[]'::jsonb)) item_count
                    from {schema}.integration_job_queue
                    where job_type='FFG_MEASURE' and payload->>'as_of'=%s
                      and status in ('PENDING','RUNNING','PAUSED_AUTH')
                      and ((payload ? 'scope' and payload->'scope'=%s::jsonb) or not(payload ? 'scope'))
                    order by id""",
                (as_of.isoformat(), _json_dump(scope)),
            )
            active_columns = [item.name for item in cur.description]
            active_jobs = [dict(zip(active_columns, row)) for row in cur.fetchall()]
            if active_jobs:
                return {
                    "candidate_count": sum(int(job.get("item_count") or 0) for job in active_jobs),
                    "batch_count": len(active_jobs), "batch_size": safe_batch_size,
                    "jobs": active_jobs, "reused_cycle": True,
                }
            cur.execute(
                sql.SQL(
                    """select btrim(co.service_number) service_number,
                              array_agg(distinct co.canonical_order_id order by co.canonical_order_id) canonical_order_ids
                       from {}.reporting_canonical_orders co
                       where {} and btrim(coalesce(co.service_number,'')) ~ '^[0-9]{{6,}}$' {}
                       group by btrim(co.service_number) order by btrim(co.service_number)"""
                ).format(sql.Identifier(schema), sql.SQL(where_sql), history_filter),
                params,
            )
            items = [
                {"service_number": str(row[0]), "canonical_order_ids": list(row[1] or [])}
                for row in cur.fetchall()
            ]
    jobs: list[dict[str, Any]] = []
    cycle_id = f"{as_of.isoformat()}-{datetime.now().strftime('%H%M%S')}-{uuid.uuid4().hex[:8]}"
    for offset in range(0, len(items), safe_batch_size):
        batch = items[offset:offset + safe_batch_size]
        digest = hashlib.sha256("|".join(item["service_number"] for item in batch).encode("utf-8")).hexdigest()[:16]
        job = enqueue_integration_job({
            "job_type": "FFG_MEASURE", "priority": 80,
            "dedupe_key": f"FFG_MEASURE:{cycle_id}:{digest}",
            "requested_by": requested_by, "max_attempts": 3,
            "payload": {
                "as_of": as_of.isoformat(), "cycle_id": cycle_id, "scope": scope,
                "batch_number": len(jobs) + 1, "batch_size": len(batch), "items": batch,
                "report_on_complete": bool(report_on_complete),
                "full_measurement": not only_unmeasured and not clean_measurement_statuses,
            },
        })
        if job:
            jobs.append(job)
    return {
        "candidate_count": len(items), "batch_count": len(jobs), "batch_size": safe_batch_size,
        "cycle_id": cycle_id, "reused_cycle": False, "jobs": jobs,
    }


def schedule_ffg_continuous_cycle(*, now: datetime | None = None) -> dict[str, Any] | None:
    """Queue full cycles back-to-back, serialized across bot and worker requests."""
    if not is_write_enabled():
        return None
    current = (now or datetime.now(timezone.utc)).astimezone(timezone(timedelta(hours=7)))
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("select pg_try_advisory_xact_lock(73402193)")
            if not cur.fetchone()[0]:
                return None
            settings = get_ffg_monitoring_settings()
            if not settings or not bool(settings.get("enabled")):
                return None
            # Include yesterday's unfinished batches and paused login jobs.
            cur.execute(sql.SQL("""select 1 from {}.integration_job_queue
                where job_type='FFG_MEASURE'
                and status in ('PENDING','RUNNING','PAUSED_AUTH') limit 1""").format(sql.Identifier(schema)))
            if cur.fetchone():
                return None
            categories = settings.get("categories") if isinstance(settings.get("categories"), list) else []
            result = enqueue_ffg_measurement_jobs(
                as_of=current.date(), requested_by="FFG CONTINUOUS", only_unmeasured=False,
                batch_size=1000, categories=categories,
                service_area=str(settings.get("service_area") or ""), sto=str(settings.get("sto") or ""),
                measurement_statuses=None, report_on_complete=True,
            )
            reused_cycle = bool(result.get("reused_cycle"))
            cur.execute(
                sql.SQL(
                    """update {}.ffg_monitoring_settings
                       set next_run_at=%s, last_enqueued_at=%s,
                            last_full_at=case when %s and not %s then %s else last_full_at end,
                            last_cycle_id=case when %s then last_cycle_id else %s end,
                            updated_at=now()
                       where id=1"""
                ).format(sql.Identifier(schema)),
                (
                    current, current,
                    True, reused_cycle, current,
                    reused_cycle, str(result.get("cycle_id") or ""),
                ),
            )
    return {
        **result, "full_refresh": not reused_cycle,
        "full_refresh_deferred": reused_cycle,
        "interval_minutes": 0,
    }


def ffg_auth_recovery_status() -> dict[str, Any]:
    """Expose server-side PAUSED_AUTH state to the local VPN worker."""
    if not is_read_enabled():
        return {"required": False, "paused_jobs": 0}
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """select count(*),max(updated_at),max(last_error)
                       from {}.integration_job_queue
                       where job_type='FFG_MEASURE' and status='PAUSED_AUTH'"""
                ).format(sql.Identifier(schema))
            )
            count, updated_at, last_error = cur.fetchone()
    return {
        "required": int(count or 0) > 0,
        "paused_jobs": int(count or 0),
        "updated_at": updated_at,
        "last_error": str(last_error or ""),
    }


def enqueue_ffg_cycle_report_if_complete(job_id: int) -> dict[str, Any] | None:
    """Reserve one routine report per WIB completion day, only for a full cycle."""
    if not is_write_enabled():
        return None
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """select payload from {}.integration_job_queue
                       where id=%s and job_type='FFG_MEASURE' and status='SUCCESS'"""
                ).format(sql.Identifier(schema)),
                (int(job_id),),
            )
            row = cur.fetchone()
            payload = row[0] if row and isinstance(row[0], dict) else {}
            if payload.get("report_on_complete") is False:
                return None
            if payload.get("full_measurement") is False:
                return None
            cycle_id = str(payload.get("cycle_id") or "").strip()
            if not cycle_id:
                return None
            cur.execute(
                sql.SQL(
                    """select count(*), count(*) filter(where status='SUCCESS'),
                              (max(completed_at) at time zone 'Asia/Jakarta')::date,
                              (now() at time zone 'Asia/Jakarta')::date
                       from {}.integration_job_queue
                       where job_type='FFG_MEASURE' and payload->>'cycle_id'=%s"""
                ).format(sql.Identifier(schema)),
                (cycle_id,),
            )
            total_jobs, successful_jobs, report_date, today = cur.fetchone()
            if int(total_jobs or 0) == 0 or int(successful_jobs or 0) != int(total_jobs or 0):
                return None
            if report_date != today:
                return None
            cur.execute(
                sql.SQL(
                    """with cycle_jobs as (
                           select id,payload from {}.integration_job_queue
                           where job_type='FFG_MEASURE' and payload->>'cycle_id'=%s
                       ), cycle_items as (
                           select distinct item->>'service_number' service_number
                           from cycle_jobs cross join lateral
                                jsonb_array_elements(coalesce(payload->'items','[]'::jsonb)) item
                           where btrim(coalesce(item->>'service_number',''))<>''
                       )
                       select count(*), count(*) filter(where exists(
                           select 1 from {}.ffg_measurement_history history
                           where history.integration_job_id in (select id from cycle_jobs)
                             and history.service_number=cycle_items.service_number
                       )) from cycle_items"""
                ).format(sql.Identifier(schema), sql.Identifier(schema)),
                (cycle_id,),
            )
            item_count, measured_count = cur.fetchone()
            if int(item_count or 0) == 0 or int(measured_count or 0) != int(item_count or 0):
                return None
            scope = payload.get("scope") if isinstance(payload.get("scope"), dict) else {}
            report_payload = {
                "cycle_id": cycle_id,
                "as_of": str(payload.get("as_of") or ""),
                "scope": scope,
                "report_date": report_date.isoformat(),
            }
            # Serialize the short reservation transaction, including after restarts.
            cur.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"{schema}:FFG_DAILY_REPORT",))
            cur.execute(sql.SQL("""
                select id from {}.integration_job_queue
                where job_type='FFG_CYCLE_REPORT' and (
                    payload->>'report_date'=%s
                    or (status='SUCCESS' and result->>'status'='SENT'
                        and (completed_at at time zone 'Asia/Jakarta')::date=%s))
                limit 1
            """).format(sql.Identifier(schema)), (report_date.isoformat(), report_date))
            if cur.fetchone():
                return None
            cur.execute(sql.SQL("""
                insert into {}.integration_job_queue
                    (job_type,status,priority,dedupe_key,requested_by,max_attempts,payload)
                values ('FFG_CYCLE_REPORT','PENDING',70,%s,'FFG_WORKER',3,%s::jsonb)
                returning id,status,created_at
            """).format(sql.Identifier(schema)),
                (f"FFG_DAILY_REPORT:{report_date.isoformat()}", _json_dump(report_payload)))
            row = cur.fetchone()
            return {"id": int(row[0]), "status": row[1], "created_at": row[2], "existing": False}


def ffg_daily_report_delivery_allowed(job_id: int) -> bool:
    """Suppress legacy backlog, stale reports, and duplicate daily jobs at send time."""
    schema = sql.Identifier(_schema_name())
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("""
                select exists (
                    select 1 from {s}.integration_job_queue job
                    where job.id=%s and job.job_type='FFG_CYCLE_REPORT'
                      and job.payload->>'report_date'=to_char(now() at time zone 'Asia/Jakarta','YYYY-MM-DD')
                      and not exists (
                        select 1 from {s}.integration_job_queue previous
                        where previous.job_type='FFG_CYCLE_REPORT' and previous.id<>job.id
                          and ((previous.payload->>'report_date'=job.payload->>'report_date' and previous.id<job.id)
                            or (previous.status='SUCCESS' and previous.result->>'status'='SENT'
                                and (previous.completed_at at time zone 'Asia/Jakarta')::date=(now() at time zone 'Asia/Jakarta')::date))
                      )
                )
            """).format(s=schema), (int(job_id),))
            return bool(cur.fetchone()[0])


def checkpoint_ffg_report_delivery(job_id: int, worker_id: str, delivery: dict[str, Any]) -> None:
    """Persist sent attachments so a document retry does not repeat the capture."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("""
                update {}.integration_job_queue set result=%s::jsonb, heartbeat_at=now(),updated_at=now()
                where id=%s and job_type='FFG_CYCLE_REPORT' and status='RUNNING' and worker_id=%s
            """).format(sql.Identifier(_schema_name())),
                (_json_dump({"delivery": delivery}), int(job_id), worker_id))
            if not cur.rowcount:
                raise RuntimeError("Kepemilikan job laporan FFG berubah")


def fetch_ffg_cycle_report(cycle_id: str) -> dict[str, Any]:
    """Build an exact unique-service summary for one completed FFG cycle."""
    if not is_read_enabled():
        return {}
    clean_cycle_id = str(cycle_id or "").strip()
    if not clean_cycle_id:
        raise ValueError("cycle_id wajib diisi")
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """select id,status,payload,created_at,completed_at
                       from {}.integration_job_queue
                       where job_type='FFG_MEASURE' and payload->>'cycle_id'=%s
                       order by id"""
                ).format(sql.Identifier(schema)),
                (clean_cycle_id,),
            )
            job_rows = cur.fetchall()
            if not job_rows:
                raise ValueError("Siklus FFG tidak ditemukan")
            if any(str(row[1] or "") != "SUCCESS" for row in job_rows):
                raise ValueError("Siklus FFG belum selesai seluruhnya")

            first_payload = job_rows[0][2] if isinstance(job_rows[0][2], dict) else {}
            item_map: dict[str, list[str]] = {}
            for _job_id, _status, payload, _created_at, _completed_at in job_rows:
                job_payload = payload if isinstance(payload, dict) else {}
                for item in job_payload.get("items") or []:
                    if not isinstance(item, dict):
                        continue
                    service_number = str(item.get("service_number") or "").strip()
                    if service_number:
                        item_map.setdefault(service_number, [str(value) for value in item.get("canonical_order_ids") or []])
            service_numbers = sorted(item_map)
            job_ids = [int(row[0]) for row in job_rows]

            measurements: dict[str, dict[str, Any]] = {}
            if job_ids:
                cur.execute(
                    sql.SQL(
                        """select distinct on (service_number)
                                  service_number,measurement_status,measured_at,onu_link_status,
                                  onu_rx_power,olt_rx_power,onu_tx_power,olt_tx_power,
                                  odp_name,serial_number,fiber_length,error_code,integration_job_id
                           from {}.ffg_measurement_history
                           where integration_job_id=any(%s)
                           order by service_number,measured_at desc,id desc"""
                    ).format(sql.Identifier(schema)),
                    (job_ids,),
                )
                measurements = {
                    str(row[0]): {
                        "measurement_status": str(row[1] or "BELUM_DIUKUR").upper(),
                        "measured_at": row[2],
                        "onu_link_status": str(row[3] or ""),
                        "onu_rx_power": row[4],
                        "olt_rx_power": row[5],
                        "onu_tx_power": row[6],
                        "olt_tx_power": row[7],
                        "measurement_odp": str(row[8] or ""),
                        "ont_serial_number": str(row[9] or ""),
                        "fiber_length": str(row[10] or ""),
                        "measurement_error": str(row[11] or ""),
                        "integration_job_id": row[12],
                    }
                    for row in cur.fetchall()
                }

            order_details: dict[str, dict[str, Any]] = {}
            if service_numbers:
                cur.execute(
                    sql.SQL(
                        """select distinct on (btrim(service_number))
                                  btrim(service_number),canonical_order_id,work_order_no,source,
                                  coalesce(nullif(btrim(service_area),''),'BELUM MAPPING'),
                                  sto,area,order_prefix,product,crm_order_type,ps_at,
                                  technician_nik,technician_name,customer
                           from {}.reporting_canonical_orders
                           where btrim(service_number)=any(%s)
                           order by btrim(service_number),refreshed_at desc nulls last,canonical_order_id"""
                    ).format(sql.Identifier(schema)),
                    (service_numbers,),
                )
                order_details = {
                    str(row[0]): {
                        "canonical_order_id": str(row[1] or ""),
                        "work_order_no": str(row[2] or ""),
                        "source": str(row[3] or ""),
                        "service_area": str(row[4] or "BELUM MAPPING").upper(),
                        "sto": str(row[5] or ""),
                        "area": str(row[6] or ""),
                        "order_prefix": str(row[7] or ""),
                        "product": str(row[8] or ""),
                        "crm_order_type": str(row[9] or ""),
                        "ps_at": row[10],
                        "technician_nik": str(row[11] or ""),
                        "technician_name": str(row[12] or ""),
                        "customer": str(row[13] or ""),
                    }
                    for row in cur.fetchall()
                }

    statuses = [measurements.get(number, {}).get("measurement_status", "BELUM_DIUKUR") for number in service_numbers]
    result_counts = Counter(statuses)
    error_statuses = {"NOT_FOUND", "NO_USAGE", "BUKAN_TREG6", "ERROR"}
    per_sa: dict[str, Counter[str]] = {}
    for number in service_numbers:
        service_area = order_details.get(number, {}).get("service_area", "BELUM MAPPING")
        status = measurements.get(number, {}).get("measurement_status", "BELUM_DIUKUR")
        per_sa.setdefault(service_area, Counter())[status] += 1

    detail_rows = []
    for number in service_numbers:
        measurement = measurements.get(number, {})
        detail_rows.append({
            "service_number": number,
            **order_details.get(number, {}),
            **measurement,
        })

    def summary_row(label: str, counts: Counter[str]) -> dict[str, Any]:
        return {
            "service_area": label,
            "total": sum(counts.values()),
            "online_spec": counts["ONLINE_SPEC"],
            "underspec": counts["ONLINE_UNDERSPEC"],
            "los": counts["LOS"],
            "offline": counts["OFFLINE"],
            "dying_gasp": counts["DYING_GASP"],
            "invalid": counts["INVALID_NULL"],
            "error": sum(counts[status] for status in error_statuses),
            "belum_diukur": counts["BELUM_DIUKUR"],
        }

    started_at = min((row[3] for row in job_rows if row[3]), default=None)
    completed_at = max((row[4] for row in job_rows if row[4]), default=None)
    scope = first_payload.get("scope") if isinstance(first_payload.get("scope"), dict) else {}
    return {
        "cycle_id": clean_cycle_id,
        "as_of": str(first_payload.get("as_of") or ""),
        "scope": scope,
        "batch_count": len(job_rows),
        "total": len(service_numbers),
        "completed": len(measurements),
        "remaining": max(0, len(service_numbers) - len(measurements)),
        "progress": round(len(measurements) / len(service_numbers) * 100, 1) if service_numbers else 0.0,
        "started_at": started_at,
        "completed_at": completed_at,
        "duration_seconds": max(0, int((completed_at - started_at).total_seconds())) if started_at and completed_at else None,
        "summary": summary_row("BRANCH PALANGKARAYA", result_counts),
        "per_sa": [summary_row(label, counts) for label, counts in sorted(per_sa.items())],
        "rows": detail_rows,
    }


def persist_ffg_measurement_results(
    job_id: int,
    worker_id: str,
    results: list[dict[str, Any]],
) -> dict[str, int]:
    """Persist worker results only for service numbers authorized by the claimed job."""
    if not is_write_enabled():
        raise RuntimeError("Database write belum aktif")
    schema = _schema_name()
    written = 0
    rejected = 0
    alert_events: list[dict[str, Any]] = []
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "select confirmation_count,reminder_minutes from {}.ffg_monitoring_settings where id=1"
                ).format(sql.Identifier(schema))
            )
            monitor_row = cur.fetchone() or (2, 60)
            confirmation_count = 1  # Alert on the first measured LOS, including legacy settings.
            reminder_minutes = max(15, int(monitor_row[1] or 60))
            cur.execute(
                sql.SQL(
                    """
                    select payload
                    from {}.integration_job_queue
                    where id = %s and job_type = 'FFG_MEASURE'
                      and status = 'RUNNING' and worker_id = %s
                    for update
                    """
                ).format(sql.Identifier(schema)),
                (int(job_id), str(worker_id)),
            )
            row = cur.fetchone()
            if not row:
                raise ValueError("Job FFG tidak aktif atau bukan milik worker ini")
            payload = row[0] if isinstance(row[0], dict) else {}
            allowed = {
                str(item.get("service_number") or ""): [str(value) for value in item.get("canonical_order_ids") or []]
                for item in payload.get("items") or [] if isinstance(item, dict)
            }
            for result in results:
                service_number = str(result.get("service_number") or "").strip()
                canonical_ids = allowed.get(service_number)
                status = str(result.get("measurement_status") or "ERROR").strip().upper()
                if not canonical_ids or status not in FFG_MEASUREMENT_STATUSES:
                    rejected += 1
                    continue
                measured_at = result.get("measured_at") or datetime.now().isoformat()
                raw_payload = result.get("raw_payload") if isinstance(result.get("raw_payload"), dict) else {}
                values = (
                    int(job_id), service_number, status, measured_at,
                    str(result.get("onu_link_status") or ""), result.get("onu_rx_power"),
                    result.get("olt_rx_power"), result.get("onu_tx_power"), result.get("olt_tx_power"),
                    str(result.get("odp_name") or ""), str(result.get("serial_number") or ""),
                    str(result.get("fiber_length") or ""), str(result.get("error_code") or ""),
                    _json_dump(raw_payload),
                )
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.ffg_measurement_history (
                            integration_job_id, service_number, measurement_status, measured_at,
                            onu_link_status, onu_rx_power, olt_rx_power, onu_tx_power, olt_tx_power,
                            odp_name, serial_number, fiber_length, error_code, raw_payload
                        ) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                        on conflict (integration_job_id, service_number) do update set
                            measurement_status=excluded.measurement_status, measured_at=excluded.measured_at,
                            onu_link_status=excluded.onu_link_status, onu_rx_power=excluded.onu_rx_power,
                            olt_rx_power=excluded.olt_rx_power, onu_tx_power=excluded.onu_tx_power,
                            olt_tx_power=excluded.olt_tx_power, odp_name=excluded.odp_name,
                            serial_number=excluded.serial_number, fiber_length=excluded.fiber_length,
                            error_code=excluded.error_code, raw_payload=excluded.raw_payload
                        returning id
                        """
                    ).format(sql.Identifier(schema)),
                    values,
                )
                history_id = int(cur.fetchone()[0])
                for canonical_id in canonical_ids:
                    cur.execute(
                        sql.SQL(
                            """
                            insert into {}.ffg_service_measurements (
                                canonical_order_id, service_number, measurement_status, measured_at,
                                rx_power, source, raw_payload, onu_link_status, olt_rx_power,
                                onu_tx_power, olt_tx_power, odp_name, serial_number, fiber_length,
                                error_code, integration_job_id, updated_at
                            ) values (%s,%s,%s,%s,%s,'IBOOSTER_MASSAL',%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,now())
                            on conflict (canonical_order_id) do update set
                                service_number=excluded.service_number,
                                measurement_status=excluded.measurement_status,
                                measured_at=excluded.measured_at, rx_power=excluded.rx_power,
                                source=excluded.source, raw_payload=excluded.raw_payload,
                                onu_link_status=excluded.onu_link_status,
                                olt_rx_power=excluded.olt_rx_power,
                                onu_tx_power=excluded.onu_tx_power,
                                olt_tx_power=excluded.olt_tx_power, odp_name=excluded.odp_name,
                                serial_number=excluded.serial_number, fiber_length=excluded.fiber_length,
                                error_code=excluded.error_code,
                                integration_job_id=excluded.integration_job_id, updated_at=now()
                            """
                        ).format(sql.Identifier(schema)),
                        (
                            canonical_id, service_number, status, measured_at, result.get("onu_rx_power"),
                            _json_dump(raw_payload), str(result.get("onu_link_status") or ""),
                            result.get("olt_rx_power"), result.get("onu_tx_power"), result.get("olt_tx_power"),
                            str(result.get("odp_name") or ""), str(result.get("serial_number") or ""),
                            str(result.get("fiber_length") or ""), str(result.get("error_code") or ""),
                            int(job_id),
                        ),
                    )
                cur.execute(
                    sql.SQL(
                        """select active,consecutive_los,first_detected_at,last_alert_at,latest_measurement_id
                           from {}.ffg_los_alert_state where service_number=%s for update"""
                    ).format(sql.Identifier(schema)),
                    (service_number,),
                )
                state_row = cur.fetchone()
                was_active = bool(state_row[0]) if state_row else False
                previous_count = int(state_row[1] or 0) if state_row else 0
                first_detected_at = state_row[2] if state_row else None
                last_alert_at = state_row[3] if state_row else None
                latest_measurement_id = int(state_row[4] or 0) if state_row else 0
                event_type = ""
                alert_due = not isinstance(last_alert_at, datetime) or last_alert_at <= datetime.now().astimezone() - timedelta(minutes=reminder_minutes)
                if status == "LOS":
                    consecutive = previous_count if latest_measurement_id == history_id else previous_count + 1
                    is_active = was_active or consecutive >= confirmation_count
                    if is_active and not was_active:
                        event_type = "CONFIRMED"
                    elif is_active and was_active and alert_due:
                        event_type = "REMINDER"
                    cur.execute(
                        sql.SQL(
                            """insert into {}.ffg_los_alert_state (
                                   service_number,active,consecutive_los,first_detected_at,last_detected_at,
                                   last_alert_at,resolved_at,latest_measurement_id,updated_at
                               ) values (%s,%s,%s,coalesce(%s,now()),now(),case when %s then now() else %s end,
                                         null,%s,now())
                               on conflict (service_number) do update set
                                   active=excluded.active,consecutive_los=excluded.consecutive_los,
                                   first_detected_at=coalesce({}.ffg_los_alert_state.first_detected_at,excluded.first_detected_at),
                                   last_detected_at=excluded.last_detected_at,last_alert_at=excluded.last_alert_at,
                                   resolved_at=null,latest_measurement_id=excluded.latest_measurement_id,updated_at=now()"""
                        ).format(sql.Identifier(schema), sql.Identifier(schema)),
                        (service_number, is_active, consecutive, first_detected_at, bool(event_type), last_alert_at, history_id),
                    )
                elif status in {"ONLINE_SPEC", "ONLINE_UNDERSPEC"}:
                    if was_active:
                        event_type = "RECOVERED"
                    cur.execute(
                        sql.SQL(
                            """insert into {}.ffg_los_alert_state (
                                   service_number,active,consecutive_los,last_alert_at,resolved_at,latest_measurement_id,updated_at
                               ) values (%s,false,0,case when %s then now() else null end,
                                         case when %s then now() else null end,%s,now())
                               on conflict (service_number) do update set
                                   active=false,consecutive_los=0,
                                   last_alert_at=case when %s then now() else {}.ffg_los_alert_state.last_alert_at end,
                                   resolved_at=case when %s then now() else {}.ffg_los_alert_state.resolved_at end,
                                   latest_measurement_id=excluded.latest_measurement_id,updated_at=now()"""
                        ).format(sql.Identifier(schema), sql.Identifier(schema), sql.Identifier(schema)),
                        (service_number, bool(event_type), bool(event_type), history_id, bool(event_type), bool(event_type)),
                    )
                if event_type:
                    alert_events.append({
                        "event_type": event_type,
                        "service_number": service_number,
                        "measurement_id": history_id,
                        "measurement_status": status,
                    })
                written += 1
    alerts_queued = 0
    for event in alert_events:
        queued = enqueue_integration_job({
            "job_type": "FFG_LOS_ALERT",
            "priority": 95,
            "dedupe_key": (
                f"FFG_LOS_ALERT:{event['service_number']}:{event['event_type']}:{event['measurement_id']}"
            ),
            "requested_by": "FFG MONITOR",
            "max_attempts": 5,
            "payload": event,
        })
        alerts_queued += int(bool(queued))
    return {"written": written, "rejected": rejected, "alerts_queued": alerts_queued}


def fetch_ffg_los_alert_detail(service_number: str, measurement_id: int | None = None) -> dict[str, Any]:
    """Return the freshest canonical order and measurement used by a LOS alert."""
    if not is_read_enabled():
        return {}
    clean_number = str(service_number or "").strip()
    if not clean_number:
        return {}
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """select btrim(co.service_number),co.canonical_order_id,co.service_area,co.sto,co.area,
                              co.ps_at,co.technician_nik,co.technician_name,
                              fh.measurement_status,fh.onu_link_status,fh.olt_rx_power,fh.onu_rx_power,
                              fh.odp_name,fh.serial_number,fh.measured_at
                       from {}.reporting_canonical_orders co
                       left join lateral (
                           select measurement_status,onu_link_status,olt_rx_power,onu_rx_power,
                                  odp_name,serial_number,measured_at
                           from {}.ffg_measurement_history
                           where service_number=btrim(co.service_number)
                             and (%s::bigint is null or id=%s)
                           order by measured_at desc,id desc limit 1
                       ) fh on true
                       where btrim(co.service_number)=%s
                       order by co.refreshed_at desc nulls last,co.canonical_order_id
                       limit 1"""
                ).format(sql.Identifier(schema), sql.Identifier(schema)),
                (measurement_id, measurement_id, clean_number),
            )
            row = cur.fetchone()
            if not row:
                return {}
            columns = [item.name for item in cur.description]
            return dict(zip(columns, row))


def pause_ffg_measurement_job(job_id: int, worker_id: str, error: str) -> bool:
    if not is_write_enabled():
        return False
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.integration_job_queue
                    set status='PAUSED_AUTH', last_error=%s, heartbeat_at=now(), updated_at=now()
                    where id=%s and worker_id=%s and job_type='FFG_MEASURE' and status='RUNNING'
                    """
                ).format(sql.Identifier(schema)),
                (str(error or "")[:2000], int(job_id), str(worker_id)),
            )
            return bool(cur.rowcount)


def resume_ffg_measurement_jobs() -> int:
    if not is_write_enabled():
        return 0
    schema = _schema_name()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.integration_job_queue
                    set status='PENDING', worker_id=null, attempts=0, available_at=now(),
                        last_error=null, completed_at=null, updated_at=now()
                    where job_type='FFG_MEASURE' and status='PAUSED_AUTH'
                    """
                ).format(sql.Identifier(schema))
            )
            return int(cur.rowcount or 0)


def fetch_ffg_warranty_dashboard(
    *,
    as_of: date,
    warranty_mode: str = "days60",
    categories: list[str] | None = None,
    service_area: str = "",
    sto: str = "",
    measurement_status: str = "",
    search: str = "",
    detail_service_area: str = "",
    detail_sto: str = "",
    detail_bucket: str = "",
    page: int = 1,
    per_page: int = 50,
) -> dict[str, Any]:
    """Active FFG warranty orders based on canonical COMPWORK/PS timestamps."""
    if not is_read_enabled():
        return {}
    # FFG uses one operational definition only: 60 calendar days from PS.
    mode = "days60"
    safe_page = max(1, int(page or 1))
    safe_per_page = max(10, min(int(per_page or 50), 200))
    clean_categories = [
        str(value).strip().upper() for value in (categories or [])
        if str(value).strip().upper() not in {"", "ALL", "SEMUA"}
    ]
    schema = _schema_name()
    expiry_sql = "(co.ps_at::date + interval '60 days')::date"
    conditions = [
        "upper(co.final_status) = 'COMPWORK'", "co.ps_at is not null",
        "co.ps_at::date <= %s", f"{expiry_sql} >= %s",
    ]
    params: list[Any] = [as_of, as_of]
    if clean_categories:
        conditions.append("(case when upper(co.order_prefix)='SC' or upper(co.product)='INDIBIZ' then 'INDIBIZ' else upper(co.order_prefix) end) = any(%s)")
        params.append(clean_categories)
    if service_area:
        conditions.append("upper(co.service_area) = %s")
        params.append(service_area.upper())
    if sto:
        conditions.append("upper(co.sto) = %s")
        params.append(sto.upper())
    if measurement_status:
        if measurement_status.upper() == "MEASURE_ERROR":
            conditions.append("coalesce(fm.measurement_status, 'BELUM_DIUKUR') = any(%s)")
            params.append(["NOT_FOUND", "NO_USAGE", "BUKAN_TREG6", "ERROR"])
        else:
            conditions.append("coalesce(fm.measurement_status, 'BELUM_DIUKUR') = %s")
            params.append(measurement_status.upper())
    if search:
        conditions.append("(co.canonical_order_id ilike %s or co.work_order_no ilike %s or co.customer ilike %s or coalesce(co.service_number,'') ilike %s)")
        term = f"%{search.strip()}%"
        params.extend([term, term, term, term])
    if detail_service_area:
        conditions.append("upper(co.service_area) = %s")
        params.append(detail_service_area.upper())
    if detail_sto:
        conditions.append("upper(co.sto) = %s")
        params.append(detail_sto.upper())
    bucket_key = str(detail_bucket or "").strip().lower()
    bucket_condition = {
        "release_24h": f"({expiry_sql} - %s) = 0",
        "release_7_days": f"({expiry_sql} - %s) between 1 and 7",
        "release_1_month": f"({expiry_sql} - %s) between 8 and 30",
        "new_ps": f"({expiry_sql} - %s) between 31 and 60",
    }.get(bucket_key)
    if bucket_condition:
        conditions.append(bucket_condition)
        params.append(as_of)
    where_sql = " and ".join(conditions)
    base_sql = f"""
        from {schema}.reporting_canonical_orders co
        left join {schema}.ffg_service_measurements fm
          on fm.canonical_order_id = co.canonical_order_id
        where {where_sql}
    """
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(f"select count(*) {base_sql}", params)
            total = int(cur.fetchone()[0])
            cur.execute(
                f"""select
                    co.canonical_order_id, co.work_order_no, co.source, co.source_status,
                    co.service_area, co.sto, co.area, co.order_prefix, co.order_category,
                    co.product, co.crm_order_type, co.ps_at,
                    (%s - co.ps_at::date) as age_days,
                    {expiry_sql} as warranty_end,
                    ({expiry_sql} - %s) as remaining_days,
                    co.technician_nik, co.technician_name, co.customer,
                    coalesce(nullif(co.service_number,''), '-') as service_number,
                    coalesce(fm.measurement_status, 'BELUM_DIUKUR') as measurement_status,
                    fm.measured_at, fm.onu_link_status,
                    fm.olt_rx_power, fm.rx_power as onu_rx_power,
                    fm.onu_tx_power, fm.olt_tx_power,
                    coalesce(nullif(fm.odp_name,''), '-') as measurement_odp,
                    coalesce(nullif(fm.serial_number,''), '-') as ont_serial_number,
                    coalesce(nullif(fm.fiber_length,''), '-') as fiber_length,
                    coalesce(nullif(fm.error_code,''), '-') as measurement_error,
                    fm.integration_job_id, co.refreshed_at
                    {base_sql}
                    order by warranty_end asc, co.ps_at desc
                    limit %s offset %s""",
                [as_of, as_of, *params, safe_per_page, (safe_page - 1) * safe_per_page],
            )
            columns = [item.name for item in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]
            cur.execute(
                f"""select
                    count(*) filter (where ({expiry_sql} - %s) between 0 and 7),
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='ONLINE_SPEC'),
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='ONLINE_UNDERSPEC'),
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='LOS'),
                    max(co.refreshed_at) {base_sql}""",
                [as_of, *params],
            )
            summary_row = cur.fetchone()
            # Hierarchy and KPI data are aggregated once in PostgreSQL. Detail rows
            # are only rendered when the user drills into a subtotal.
            hierarchy_conditions = [
                "upper(co.final_status) = 'COMPWORK'", "co.ps_at is not null",
                "co.ps_at::date <= %s", f"{expiry_sql} >= %s",
            ]
            hierarchy_params: list[Any] = [as_of, as_of]
            if clean_categories:
                hierarchy_conditions.append("(case when upper(co.order_prefix)='SC' or upper(co.product)='INDIBIZ' then 'INDIBIZ' else upper(co.order_prefix) end) = any(%s)")
                hierarchy_params.append(clean_categories)
            if service_area:
                hierarchy_conditions.append("upper(co.service_area) = %s")
                hierarchy_params.append(service_area.upper())
            if sto:
                hierarchy_conditions.append("upper(co.sto) = %s")
                hierarchy_params.append(sto.upper())
            if measurement_status:
                if measurement_status.upper() == "MEASURE_ERROR":
                    hierarchy_conditions.append("coalesce(fm.measurement_status, 'BELUM_DIUKUR') = any(%s)")
                    hierarchy_params.append(["NOT_FOUND", "NO_USAGE", "BUKAN_TREG6", "ERROR"])
                else:
                    hierarchy_conditions.append("coalesce(fm.measurement_status, 'BELUM_DIUKUR') = %s")
                    hierarchy_params.append(measurement_status.upper())
            hierarchy_where = " and ".join(hierarchy_conditions)
            cur.execute(
                f"""select co.service_area, co.sto, count(*) as active,
                    count(*) filter (where ({expiry_sql} - %s) = 0) as release_24h,
                    count(*) filter (where ({expiry_sql} - %s) between 1 and 7) as release_7_days,
                    count(*) filter (where ({expiry_sql} - %s) between 8 and 30) as release_1_month,
                    count(*) filter (where ({expiry_sql} - %s) between 31 and 60) as new_ps,
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='ONLINE_SPEC') as online_spec,
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='ONLINE_UNDERSPEC') as online_underspec,
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='LOS') as los,
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='OFFLINE') as offline,
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='DYING_GASP') as dying_gasp,
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='INVALID_NULL') as invalid_null,
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR') in ('NOT_FOUND','NO_USAGE','BUKAN_TREG6','ERROR')) as measure_error,
                    count(*) filter (where coalesce(fm.measurement_status,'BELUM_DIUKUR')='BELUM_DIUKUR') as unmeasured
                    from {schema}.reporting_canonical_orders co
                    left join {schema}.ffg_service_measurements fm on fm.canonical_order_id=co.canonical_order_id
                    where {hierarchy_where}
                    group by co.service_area, co.sto
                    order by co.service_area, active desc, co.sto""",
                [as_of, as_of, as_of, as_of, *hierarchy_params],
            )
            hierarchy_columns = [item.name for item in cur.description]
            hierarchy_leaf = [dict(zip(hierarchy_columns, row)) for row in cur.fetchall()]
            cur.execute(f"select distinct service_area from {schema}.reporting_canonical_orders where service_area<>'' order by 1")
            service_areas = [row[0] for row in cur.fetchall()]
            cur.execute(f"select distinct sto from {schema}.reporting_canonical_orders where sto<>'' order by 1")
            stos = [row[0] for row in cur.fetchall()]
    page_count = max(1, (total + safe_per_page - 1) // safe_per_page)
    hierarchy_by_sa: dict[str, dict[str, Any]] = {}
    metric_keys = (
        "active", "release_24h", "release_7_days", "release_1_month", "new_ps",
        "online_spec", "online_underspec", "los", "offline", "dying_gasp",
        "invalid_null", "measure_error", "unmeasured",
    )
    for leaf in hierarchy_leaf:
        sa_name = str(leaf.get("service_area") or "BELUM MAPPING")
        group = hierarchy_by_sa.setdefault(
            sa_name, {"service_area": sa_name, "stos": [], **{key: 0 for key in metric_keys}},
        )
        normalized_leaf = dict(leaf)
        normalized_leaf["sto"] = str(leaf.get("sto") or "BELUM MAPPING")
        group["stos"].append(normalized_leaf)
        for key in metric_keys:
            group[key] += int(leaf.get(key) or 0)
    hierarchy = sorted(hierarchy_by_sa.values(), key=lambda item: item["service_area"])
    sto_totals: dict[str, int] = {}
    for row in hierarchy_leaf:
        sto_name = str(row.get("sto") or "BELUM MAPPING")
        sto_totals[sto_name] = sto_totals.get(sto_name, 0) + int(row.get("active") or 0)
    # ``bucket_key`` juga mengaktifkan detail untuk metrik ``active`` yang tidak
    # membutuhkan kondisi SQL tambahan. Measurement harus dapat dibuka pada
    # level Branch walaupun SA/STO tidak dipilih.
    detail_active = bool(detail_service_area or detail_sto or bucket_key or measurement_status or search)
    return {
        "rows": rows if detail_active else [], "total": total if detail_active else 0,
        "detail_active": detail_active, "page": min(safe_page, page_count),
        "page_count": page_count, "per_page": safe_per_page,
        "summary": {
            "active": sum(int(row["active"] or 0) for row in hierarchy_leaf),
            "release_24h": sum(int(row["release_24h"] or 0) for row in hierarchy_leaf),
            "release_7_days": sum(int(row["release_7_days"] or 0) for row in hierarchy_leaf),
            "release_1_month": sum(int(row["release_1_month"] or 0) for row in hierarchy_leaf),
            "new_ps": sum(int(row["new_ps"] or 0) for row in hierarchy_leaf),
            "top_stos": sorted(
                ({"sto": sto_name, "count": count} for sto_name, count in sto_totals.items()),
                key=lambda item: (-item["count"], item["sto"]),
            )[:3],
            "online_spec": sum(int(row["online_spec"] or 0) for row in hierarchy_leaf),
            "online_underspec": sum(int(row["online_underspec"] or 0) for row in hierarchy_leaf),
            "los": sum(int(row["los"] or 0) for row in hierarchy_leaf),
            "offline": sum(int(row["offline"] or 0) for row in hierarchy_leaf),
            "dying_gasp": sum(int(row["dying_gasp"] or 0) for row in hierarchy_leaf),
            "invalid_null": sum(int(row["invalid_null"] or 0) for row in hierarchy_leaf),
            "measure_error": sum(int(row["measure_error"] or 0) for row in hierarchy_leaf),
            "unmeasured": sum(int(row["unmeasured"] or 0) for row in hierarchy_leaf),
            "refreshed_at": summary_row[4],
        },
        "hierarchy": hierarchy,
        "service_areas": service_areas, "stos": stos,
    }


def fetch_performance_dashboard(
    *,
    start_date: date,
    end_date: date,
    grain: str = "day",
    target_rate: float = 0.85,
    transactions: list[str] | None = None,
    products: list[str] | None = None,
    order_categories: list[str] | None = None,
    crm_order_types: list[str] | None = None,
) -> dict[str, Any]:
    """Return deduplicated management KPIs from the canonical BIMA+KPRO table."""
    if not is_read_enabled():
        return {}
    if end_date < start_date:
        raise ValueError("Rentang tanggal dashboard performansi tidak valid")
    grain_key = str(grain or "day").strip().lower()
    if grain_key not in {"month", "day", "two_hour"}:
        raise ValueError("Grain dashboard performansi tidak valid")

    schema = _schema_name()
    period_expression = {
        "month": "date_trunc('month', {column})",
        "day": "date_trunc('day', {column})",
        "two_hour": (
            "date_trunc('day', {column}) + "
            "(floor(extract(hour from {column}) / 2) * interval '2 hours')"
        ),
    }[grain_key]

    def expression(column: str) -> sql.SQL:
        return sql.SQL(period_expression.format(column=column))

    business_conditions: list[sql.Composable] = []
    business_params: list[Any] = []

    def add_multi(column: str, values: list[str] | None, *, allow_blank: bool = False) -> None:
        clean = [
            str(value).strip().upper()
            for value in (values or [])
            if str(value).strip() and str(value).strip().upper() not in {"ALL", "SEMUA"}
        ]
        if not clean:
            return
        identifier = sql.Identifier(column)
        if allow_blank:
            business_conditions.append(
                sql.SQL("(coalesce({}, '') = '' or upper({}) = any(%s))").format(identifier, identifier)
            )
        else:
            business_conditions.append(sql.SQL("upper({}) = any(%s)").format(identifier))
        business_params.append(clean)

    add_multi("transaction_type", transactions, allow_blank=True)
    add_multi("product", products)
    add_multi("order_category", order_categories)
    add_multi("crm_order_type", crm_order_types)
    business_filter = (
        sql.SQL(" and ").join(business_conditions)
        if business_conditions
        else sql.SQL("true")
    )

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select
                        count(distinct canonical_order_id)
                            filter (where re_at::date between %s and %s)::int as re_count,
                        count(distinct canonical_order_id)
                            filter (where final_status = 'COMPWORK'
                                    and ps_at::date between %s and %s)::int as ps_count,
                        count(distinct canonical_order_id)
                            filter (where final_status in ('WORKFAIL','CANCLWORK')
                                    and status_at::date between %s and %s)::int as issue_count,
                        count(distinct canonical_order_id)
                            filter (where final_status = 'WORKFAIL'
                                    and status_at::date between %s and %s)::int as workfail_count,
                        count(distinct canonical_order_id)
                            filter (where final_status = 'CANCLWORK'
                                    and status_at::date between %s and %s)::int as canclwork_count,
                        count(distinct technician_nik)
                            filter (where final_status = 'COMPWORK'
                                    and ps_at::date between %s and %s
                                    and nullif(trim(technician_nik), '') is not null)::int
                            as productive_technicians,
                        max(refreshed_at) as refreshed_at
                    from {schema}.reporting_canonical_orders
                    where {business_filter}
                    """
                ).format(schema=sql.Identifier(schema), business_filter=business_filter),
                (
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    *business_params,
                ),
            )
            summary_columns = [desc.name for desc in cur.description]
            summary = dict(zip(summary_columns, cur.fetchone()))
            cur.execute(sql.SQL("""
                SELECT coalesce(nullif(trim(order_category),''),'Belum dikategorikan') AS category,
                       coalesce(nullif(trim(product),''),'Belum tersedia') AS product,
                       count(distinct canonical_order_id)::int AS ps_count
                FROM {schema}.reporting_canonical_orders
                WHERE final_status='COMPWORK' AND ps_at::date BETWEEN %s AND %s
                  AND {business_filter}
                GROUP BY 1,2 ORDER BY 3 DESC,1,2
            """).format(schema=sql.Identifier(schema), business_filter=business_filter),
                (start_date, end_date, *business_params))
            category_columns = [desc.name for desc in cur.description]
            ps_by_category = [dict(zip(category_columns, row)) for row in cur.fetchall()]

            cur.execute(
                sql.SQL(
                    """
                    select
                        coalesce(nullif(trim(service_area), ''), 'BELUM TERMAPPING') as service_area,
                        count(distinct canonical_order_id)
                            filter (where re_at::date between %s and %s)::int as re_count,
                        count(distinct canonical_order_id)
                            filter (where final_status = 'COMPWORK'
                                    and ps_at::date between %s and %s)::int as ps_count,
                        count(distinct canonical_order_id)
                            filter (where final_status = 'WORKFAIL'
                                    and status_at::date between %s and %s)::int as workfail_count,
                        count(distinct canonical_order_id)
                            filter (where final_status = 'CANCLWORK'
                                    and status_at::date between %s and %s)::int as canclwork_count,
                        count(distinct technician_nik)
                            filter (where final_status = 'COMPWORK'
                                    and ps_at::date between %s and %s
                                    and nullif(trim(technician_nik), '') is not null)::int
                            as productive_technicians
                    from {schema}.reporting_canonical_orders
                    where ((re_at::date between %s and %s)
                       or (ps_at::date between %s and %s)
                       or (status_at::date between %s and %s))
                      and {business_filter}
                    group by 1
                    order by 1
                    """
                ).format(schema=sql.Identifier(schema), business_filter=business_filter),
                (
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    start_date, end_date,
                    *business_params,
                ),
            )
            area_columns = [desc.name for desc in cur.description]
            area_rows = [dict(zip(area_columns, row)) for row in cur.fetchall()]

            cur.execute(
                sql.SQL(
                    """
                    select
                        technician_nik,
                        max(nullif(trim(technician_name), '')) as technician_name,
                        max(nullif(trim(service_area), '')) as service_area,
                        max(nullif(trim(sto), '')) as sto,
                        count(distinct canonical_order_id)::int as ps_count,
                        count(distinct canonical_order_id) filter (where order_prefix='AO')::int as ao_count,
                        count(distinct canonical_order_id) filter (where order_prefix='MO')::int as mo_count,
                        count(distinct canonical_order_id) filter (where order_prefix='PDA')::int as pda_count,
                        count(distinct canonical_order_id) filter (where order_prefix='SC')::int as sc_count,
                        count(distinct ps_at::date)::int as active_days
                    from {schema}.reporting_canonical_orders
                    where final_status = 'COMPWORK'
                      and ps_at::date between %s and %s
                      and nullif(trim(technician_nik), '') is not null
                      and {business_filter}
                    group by technician_nik
                    order by ps_count desc, technician_name, technician_nik

                    """
                ).format(schema=sql.Identifier(schema), business_filter=business_filter),
                (start_date, end_date, *business_params),
            )
            tech_columns = [desc.name for desc in cur.description]
            top_technicians = [dict(zip(tech_columns, row)) for row in cur.fetchall()]

            trend_by_period: dict[datetime, dict[str, Any]] = {}
            for timestamp_column, status_condition, value_key in (
                ("re_at", "", "re_count"),
                ("ps_at", "final_status = 'COMPWORK' and", "ps_count"),
                ("status_at", "final_status in ('WORKFAIL','CANCLWORK') and", "issue_count"),
            ):
                period_sql = expression(timestamp_column)
                cur.execute(
                    sql.SQL(
                        """
                        select {period} as period_start,
                               count(distinct canonical_order_id)::int as value
                        from {schema}.reporting_canonical_orders
                        where {status_condition} {timestamp_column}::date between %s and %s
                          and {business_filter}
                        group by 1
                        order by 1
                        """
                    ).format(
                        period=period_sql,
                        schema=sql.Identifier(schema),
                        status_condition=sql.SQL(status_condition),
                        timestamp_column=sql.Identifier(timestamp_column),
                        business_filter=business_filter,
                    ),
                    (start_date, end_date, *business_params),
                )
                for period_start, value in cur.fetchall():
                    bucket = trend_by_period.setdefault(
                        period_start,
                        {"period_start": period_start, "re_count": 0, "ps_count": 0, "issue_count": 0},
                    )
                    bucket[value_key] = int(value or 0)

    target = max(0.0, min(float(target_rate or 0.85), 1.0))

    def calculate(row: dict[str, Any]) -> dict[str, Any]:
        re_count = int(row.get("re_count") or 0)
        ps_count = int(row.get("ps_count") or 0)
        target_ps = int((re_count * target) + 0.999999)
        row["re_count"] = re_count
        row["ps_count"] = ps_count
        row["ps_re_pct"] = round((ps_count / re_count * 100) if re_count else 0.0, 1)
        row["target_ps"] = target_ps
        row["gap_ps"] = max(target_ps - ps_count, 0)
        return row

    summary = calculate(summary)
    productive = int(summary.get("productive_technicians") or 0)
    summary["productivity_rate"] = round(summary["ps_count"] / productive, 1) if productive else 0.0
    summary["issue_rate"] = round(
        int(summary.get("issue_count") or 0) / summary["re_count"] * 100,
        1,
    ) if summary["re_count"] else 0.0
    area_rows = [calculate(row) for row in area_rows]
    for row in area_rows:
        technician_count = int(row.get("productive_technicians") or 0)
        row["productivity_rate"] = round(row["ps_count"] / technician_count, 1) if technician_count else 0.0
    trends = [calculate(row) for _, row in sorted(trend_by_period.items())]
    return {
        "summary": summary,
        "ps_by_category": ps_by_category,
        "areas": area_rows,
        "top_technicians": top_technicians[:10],
        "technician_rows": top_technicians,
        "trends": trends,
        "start_date": start_date,
        "end_date": end_date,
        "grain": grain_key,
        "target_rate": target,
    }
