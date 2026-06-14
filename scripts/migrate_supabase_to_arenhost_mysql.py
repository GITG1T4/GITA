from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

import psycopg
import pymysql
from dotenv import load_dotenv
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)

DEFAULT_TABLES = [
    "schema_migrations",
    "technicians",
    "attendance",
    "attendance_files",
    "bot_logs",
    "integration_runs",
    "sheet_import_batches",
    "sheet_raw_rows",
    "ops_requests",
    "bot_state",
    "surat_tugas_requests",
    "ops_request_events",
    "pending_account_approvals",
    "jadwal_kehadiran_entries",
    "rekap_daily_snapshots",
    "kpro_sto_mapping",
    "kpro_odc_area_mapping",
    "kpro_endstated_branch_rows",
    "integration_data_rows",
    "work_orders",
    "work_order_assignments",
    "work_order_updates",
    "work_order_events",
    "integration_job_queue",
]


def env_value(name: str, default: str = "") -> str:
    return str(os.getenv(name, default) or "").strip()


def safe_identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError(f"Identifier tidak valid: {value!r}")
    return value


def source_connection() -> psycopg.Connection:
    database_url = env_value("SOURCE_DATABASE_URL") or env_value("DATABASE_URL")
    if not database_url:
        raise RuntimeError("SOURCE_DATABASE_URL atau DATABASE_URL belum diisi")
    return psycopg.connect(
        database_url,
        connect_timeout=max(1, int(env_value("DB_CONNECT_TIMEOUT_SECONDS", "10"))),
        sslmode="require",
        row_factory=dict_row,
    )


def target_connection() -> pymysql.Connection:
    required = {
        "MYSQL_DATABASE": env_value("MYSQL_DATABASE"),
        "MYSQL_USER": env_value("MYSQL_USER"),
        "MYSQL_PASSWORD": env_value("MYSQL_PASSWORD"),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError(f"Konfigurasi MariaDB belum lengkap: {', '.join(missing)}")
    return pymysql.connect(
        host=env_value("MYSQL_HOST", "localhost"),
        port=int(env_value("MYSQL_PORT", "3306")),
        user=required["MYSQL_USER"],
        password=required["MYSQL_PASSWORD"],
        database=required["MYSQL_DATABASE"],
        charset="utf8mb4",
        autocommit=False,
        connect_timeout=max(1, int(env_value("MYSQL_CONNECT_TIMEOUT_SECONDS", "10"))),
        cursorclass=pymysql.cursors.DictCursor,
    )


def load_columns(
    source: psycopg.Connection,
    schema: str,
    table: str,
) -> list[dict[str, Any]]:
    with source.cursor() as cur:
        cur.execute(
            """
            select
                c.column_name,
                c.data_type,
                c.udt_name,
                c.is_nullable,
                c.column_default,
                c.character_maximum_length,
                c.numeric_precision,
                c.numeric_scale,
                c.is_identity
            from information_schema.columns c
            where c.table_schema = %s and c.table_name = %s
            order by c.ordinal_position
            """,
            (schema, table),
        )
        return list(cur.fetchall())


def load_primary_key(
    source: psycopg.Connection,
    schema: str,
    table: str,
) -> list[str]:
    with source.cursor() as cur:
        cur.execute(
            """
            select a.attname as column_name
            from pg_index i
            join pg_class t on t.oid = i.indrelid
            join pg_namespace n on n.oid = t.relnamespace
            join unnest(i.indkey) with ordinality k(attnum, ord) on true
            join pg_attribute a on a.attrelid = t.oid and a.attnum = k.attnum
            where n.nspname = %s
              and t.relname = %s
              and i.indisprimary
            order by k.ord
            """,
            (schema, table),
        )
        return [str(row["column_name"]) for row in cur.fetchall()]


def mysql_type(column: dict[str, Any]) -> str:
    data_type = str(column["data_type"])
    udt_name = str(column["udt_name"])
    length = column.get("character_maximum_length")
    precision = column.get("numeric_precision")
    scale = column.get("numeric_scale")

    if data_type == "bigint":
        return "BIGINT"
    if data_type in {"integer", "smallint"}:
        return "INT"
    if data_type == "boolean":
        return "TINYINT(1)"
    if data_type == "date":
        return "DATE"
    if data_type.startswith("timestamp"):
        return "DATETIME(6)"
    if data_type == "time without time zone":
        return "TIME(6)"
    if data_type in {"json", "jsonb"}:
        return "JSON"
    if data_type == "numeric":
        return f"DECIMAL({int(precision or 38)},{int(scale or 10)})"
    if data_type in {"double precision", "real"}:
        return "DOUBLE"
    if data_type == "uuid":
        return "CHAR(36)"
    if data_type == "character varying" and length and int(length) <= 16000:
        return f"VARCHAR({int(length)})"
    if data_type == "ARRAY" or udt_name.startswith("_"):
        return "JSON"
    return "LONGTEXT"


def mysql_default(column: dict[str, Any]) -> str:
    default = str(column.get("column_default") or "").strip()
    data_type = str(column["data_type"])
    if not default:
        return ""
    if default.startswith("nextval("):
        return ""
    if default.lower() in {"now()", "current_timestamp"}:
        return " DEFAULT CURRENT_TIMESTAMP(6)"
    if default.lower() in {"true", "false"}:
        return f" DEFAULT {1 if default.lower() == 'true' else 0}"
    if data_type in {"json", "jsonb", "ARRAY"}:
        return ""
    match = re.fullmatch(r"'(.*)'::[A-Za-z0-9_ ]+", default)
    if match:
        escaped = match.group(1).replace("'", "''")
        return f" DEFAULT '{escaped}'"
    if re.fullmatch(r"-?\d+(?:\.\d+)?", default):
        return f" DEFAULT {default}"
    return ""


def create_target_table(
    target: pymysql.Connection,
    table: str,
    columns: list[dict[str, Any]],
    primary_key: list[str],
    *,
    replace_schema: bool,
) -> None:
    quoted_table = f"`{safe_identifier(table)}`"
    definitions: list[str] = []
    for column in columns:
        name = safe_identifier(str(column["column_name"]))
        nullable = " NULL" if column["is_nullable"] == "YES" else " NOT NULL"
        auto_increment = ""
        if column.get("is_identity") == "YES" and name in primary_key:
            auto_increment = " AUTO_INCREMENT"
        column_type = mysql_type(column)
        if name in primary_key and column_type == "LONGTEXT":
            column_type = "VARCHAR(512)"
        definitions.append(
            f"`{name}` {column_type}{nullable}"
            f"{mysql_default(column)}{auto_increment}"
        )
    if primary_key:
        keys = ", ".join(f"`{safe_identifier(name)}`" for name in primary_key)
        definitions.append(f"PRIMARY KEY ({keys})")

    with target.cursor() as cur:
        if replace_schema:
            cur.execute(f"DROP TABLE IF EXISTS {quoted_table}")
        cur.execute(
            f"CREATE TABLE IF NOT EXISTS {quoted_table} "
            f"({', '.join(definitions)}) "
            "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
        )
    target.commit()


def normalize_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    if isinstance(value, Decimal):
        return value
    return value


def chunked(rows: Iterable[dict[str, Any]], size: int) -> Iterable[list[dict[str, Any]]]:
    batch: list[dict[str, Any]] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def copy_table(
    source: psycopg.Connection,
    target: pymysql.Connection,
    schema: str,
    table: str,
    columns: list[dict[str, Any]],
    *,
    batch_size: int,
    truncate: bool,
) -> tuple[int, int]:
    names = [safe_identifier(str(column["column_name"])) for column in columns]
    select_columns = ", ".join(f'"{name}"' for name in names)
    mysql_columns = ", ".join(f"`{name}`" for name in names)
    placeholders = ", ".join(["%s"] * len(names))
    insert_sql = (
        f"INSERT INTO `{safe_identifier(table)}` ({mysql_columns}) "
        f"VALUES ({placeholders})"
    )

    with target.cursor() as target_cur:
        if truncate:
            target_cur.execute(f"TRUNCATE TABLE `{safe_identifier(table)}`")
        target.commit()

    copied = 0
    cursor_name = f"migrate_{re.sub(r'[^A-Za-z0-9_]', '_', table)}"
    with source.cursor(name=cursor_name) as source_cur:
        source_cur.itersize = batch_size
        source_cur.execute(
            f'SELECT {select_columns} FROM "{safe_identifier(schema)}"."{safe_identifier(table)}"'
        )
        for batch in chunked(source_cur, batch_size):
            values = [
                tuple(normalize_value(row.get(name)) for name in names)
                for row in batch
            ]
            with target.cursor() as target_cur:
                target_cur.executemany(insert_sql, values)
            target.commit()
            copied += len(values)
            print(f"  {table}: {copied} baris", flush=True)

    with target.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) AS total FROM `{safe_identifier(table)}`")
        target_count = int(cur.fetchone()["total"])
    return copied, target_count


def source_count(source: psycopg.Connection, schema: str, table: str) -> int:
    with source.cursor() as cur:
        cur.execute(
            f'SELECT COUNT(*) AS total FROM "{safe_identifier(schema)}"."{safe_identifier(table)}"'
        )
        return int(cur.fetchone()["total"])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Migrasi aman schema bot_sa Supabase PostgreSQL ke MariaDB ArenHost."
    )
    parser.add_argument(
        "--tables",
        nargs="*",
        default=DEFAULT_TABLES,
        help="Daftar tabel. Default: semua tabel operasional bot_sa.",
    )
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument(
        "--replace-schema",
        action="store_true",
        help="Hapus dan buat ulang tabel target sebelum menyalin.",
    )
    parser.add_argument(
        "--schema-only",
        action="store_true",
        help="Hanya buat schema, jangan salin data.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    schema = safe_identifier(env_value("DB_SCHEMA", "bot_sa"))
    tables = [safe_identifier(table) for table in args.tables]
    batch_size = max(50, min(int(args.batch_size), 5000))

    print("Menghubungkan Supabase PostgreSQL dan MariaDB ArenHost...")
    with source_connection() as source, target_connection() as target:
        with target.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
        target.commit()

        results: list[tuple[str, int, int]] = []
        try:
            for table in tables:
                columns = load_columns(source, schema, table)
                if not columns:
                    print(f"LEWATI {table}: tabel sumber tidak ditemukan")
                    continue
                primary_key = load_primary_key(source, schema, table)
                print(f"Membuat tabel {table}...")
                create_target_table(
                    target,
                    table,
                    columns,
                    primary_key,
                    replace_schema=args.replace_schema,
                )
                if args.schema_only:
                    continue
                expected = source_count(source, schema, table)
                copied, actual = copy_table(
                    source,
                    target,
                    schema,
                    table,
                    columns,
                    batch_size=batch_size,
                    truncate=True,
                )
                results.append((table, expected, actual))
                if copied != expected or actual != expected:
                    raise RuntimeError(
                        f"Verifikasi gagal untuk {table}: "
                        f"sumber={expected}, disalin={copied}, target={actual}"
                    )
        finally:
            with target.cursor() as cur:
                cur.execute("SET FOREIGN_KEY_CHECKS=1")
            target.commit()

    if args.schema_only:
        print("Schema MariaDB selesai dibuat.")
        return 0

    print("\nVERIFIKASI MIGRASI")
    for table, source_rows, target_rows in results:
        print(f"- {table}: sumber={source_rows}, target={target_rows}, OK")
    print(f"Migrasi selesai: {len(results)} tabel tervalidasi.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"MIGRASI GAGAL: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
