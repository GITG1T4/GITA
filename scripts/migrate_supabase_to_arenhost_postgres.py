from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.types.json import Jsonb


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)

DEFAULT_TABLES = [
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

DEFERRED_COLUMNS = {
    "work_orders": {"latest_assignment_id"},
}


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
        autocommit=True,
        options=(
            "-c statement_timeout=120000 "
            "-c idle_in_transaction_session_timeout=120000"
        ),
        keepalives=1,
        keepalives_idle=15,
        keepalives_interval=5,
        keepalives_count=3,
        tcp_user_timeout=30000,
    )


def target_connection() -> psycopg.Connection:
    database_url = env_value("TARGET_DATABASE_URL")
    if not database_url:
        raise RuntimeError("TARGET_DATABASE_URL belum diisi")
    return psycopg.connect(
        database_url,
        connect_timeout=max(1, int(env_value("DB_CONNECT_TIMEOUT_SECONDS", "10"))),
    )


def migration_files() -> list[Path]:
    root = ROOT / "migrations" / "supabase"
    files = sorted(root.glob("*.sql"))
    if not files:
        raise RuntimeError(f"Tidak ada migration SQL di {root}")
    return files


def run_target_migrations(target: psycopg.Connection, schema: str) -> list[str]:
    applied: list[str] = []
    server_version = int(target.info.server_version or 0)
    with target.cursor() as cur:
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
        cur.execute(
            sql.SQL("select version from {}.schema_migrations").format(
                sql.Identifier(schema)
            )
        )
        existing = {str(row[0]) for row in cur.fetchall()}
        for migration_file in migration_files():
            version = migration_file.stem
            if version in existing:
                continue
            migration_sql = migration_file.read_text(encoding="utf-8")
            if server_version and server_version < 110000:
                migration_sql = re.sub(
                    r"\bexecute\s+function\b",
                    "execute procedure",
                    migration_sql,
                    flags=re.IGNORECASE,
                )
            cur.execute(migration_sql)
            cur.execute(
                sql.SQL(
                    "insert into {}.schema_migrations (version) values (%s) "
                    "on conflict do nothing"
                ).format(sql.Identifier(schema)),
                (version,),
            )
            existing.add(version)
            applied.append(migration_file.name)
    target.commit()
    return applied


def table_exists(conn: psycopg.Connection, schema: str, table: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            select exists (
                select 1
                from information_schema.tables
                where table_schema = %s and table_name = %s
            )
            """,
            (schema, table),
        )
        return bool(cur.fetchone()[0])


def table_columns(
    conn: psycopg.Connection,
    schema: str,
    table: str,
) -> list[tuple[str, str]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select column_name, data_type
            from information_schema.columns
            where table_schema = %s and table_name = %s
            order by ordinal_position
            """,
            (schema, table),
        )
        return [(str(row[0]), str(row[1])) for row in cur.fetchall()]


def table_count(conn: psycopg.Connection, schema: str, table: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("select count(*) from {}.{}").format(
                sql.Identifier(schema),
                sql.Identifier(table),
            )
        )
        return int(cur.fetchone()[0])


def primary_key_columns(
    conn: psycopg.Connection,
    schema: str,
    table: str,
) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select a.attname
            from pg_index i
            join pg_class c on c.oid = i.indrelid
            join pg_namespace n on n.oid = c.relnamespace
            join unnest(i.indkey) with ordinality k(attnum, ord) on true
            join pg_attribute a
              on a.attrelid = c.oid
             and a.attnum = k.attnum
            where n.nspname = %s
              and c.relname = %s
              and i.indisprimary
            order by k.ord
            """,
            (schema, table),
        )
        return [str(row[0]) for row in cur.fetchall()]


def truncate_tables(
    target: psycopg.Connection,
    schema: str,
    tables: list[str],
) -> None:
    existing = [table for table in tables if table_exists(target, schema, table)]
    if not existing:
        return
    identifiers = [
        sql.SQL("{}.{}").format(sql.Identifier(schema), sql.Identifier(table))
        for table in existing
    ]
    with target.cursor() as cur:
        cur.execute(
            sql.SQL("truncate table {} restart identity cascade").format(
                sql.SQL(", ").join(identifiers)
            )
        )
    target.commit()


def copy_table(
    source: psycopg.Connection,
    target: psycopg.Connection,
    schema: str,
    table: str,
    batch_size: int,
) -> tuple[int, int]:
    source_columns = table_columns(source, schema, table)
    target_columns = {name for name, _ in table_columns(target, schema, table)}
    columns = [
        (name, data_type)
        for name, data_type in source_columns
        if name in target_columns
    ]
    if not columns:
        raise RuntimeError(f"Tidak ada kolom kompatibel untuk {schema}.{table}")

    names = [name for name, _ in columns]
    json_indexes = {
        index
        for index, (_, data_type) in enumerate(columns)
        if data_type in {"json", "jsonb"}
    }
    deferred_indexes = {
        index
        for index, (name, _) in enumerate(columns)
        if name in DEFERRED_COLUMNS.get(table, set())
    }
    select_query = sql.SQL("select {} from {}.{}").format(
        sql.SQL(", ").join(sql.Identifier(name) for name in names),
        sql.Identifier(schema),
        sql.Identifier(table),
    )
    primary_key = primary_key_columns(source, schema, table)
    order_columns = primary_key or [names[0]]
    select_page_query = sql.SQL("{} order by {} limit %s offset %s").format(
        select_query,
        sql.SQL(", ").join(sql.Identifier(name) for name in order_columns),
    )
    insert_query = sql.SQL("insert into {}.{} ({}) values ({})").format(
        sql.Identifier(schema),
        sql.Identifier(table),
        sql.SQL(", ").join(sql.Identifier(name) for name in names),
        sql.SQL(", ").join(sql.Placeholder() for _ in names),
    )

    source_total = table_count(source, schema, table)
    copied = 0
    while copied < source_total:
        # Supabase transaction pooler can leave a long-running shared-hosting
        # connection stuck after a successful read. A short connection per page
        # prevents one stale socket from freezing the entire migration.
        with source_connection() as page_source:
            with page_source.cursor() as source_cur:
                source_cur.execute(select_page_query, (batch_size, copied))
                rows = source_cur.fetchall()
        if not rows:
            break
        normalized_rows = []
        for row in rows:
            values = list(row)
            for index in json_indexes:
                if values[index] is not None:
                    values[index] = Jsonb(values[index])
            for index in deferred_indexes:
                values[index] = None
            normalized_rows.append(tuple(values))
        with target.cursor() as target_cur:
            target_cur.executemany(insert_query, normalized_rows)
        target.commit()
        copied += len(normalized_rows)
        print(f"  {table}: {copied}/{source_total} baris", flush=True)
    return source_total, table_count(target, schema, table)


def restore_work_order_assignment_links(
    source: psycopg.Connection,
    target: psycopg.Connection,
    schema: str,
    batch_size: int,
) -> int:
    restored = 0
    offset = 0
    select_query = sql.SQL(
        """
        select id, latest_assignment_id
        from {}.work_orders
        where latest_assignment_id is not null
        order by id
        limit %s offset %s
        """
    ).format(sql.Identifier(schema))
    update_query = sql.SQL(
        "update {}.work_orders set latest_assignment_id = %s where id = %s"
    ).format(sql.Identifier(schema))
    while True:
        with source.cursor() as source_cur:
            source_cur.execute(select_query, (batch_size, offset))
            rows = source_cur.fetchall()
        if not rows:
            break
        updates = [(assignment_id, work_order_id) for work_order_id, assignment_id in rows]
        with target.cursor() as target_cur:
            target_cur.executemany(update_query, updates)
        target.commit()
        restored += len(updates)
        offset += len(rows)
        print(f"  work_orders assignment link: {restored} dipulihkan", flush=True)
    return restored


def reset_sequences(
    target: psycopg.Connection,
    schema: str,
    table: str,
) -> None:
    with target.cursor() as cur:
        cur.execute(
            """
            select
                a.attname,
                pg_get_serial_sequence(%s, a.attname)
            from pg_attribute a
            join pg_class c on c.oid = a.attrelid
            join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = %s
              and c.relname = %s
              and a.attnum > 0
              and not a.attisdropped
            """,
            (f"{schema}.{table}", schema, table),
        )
        sequences = [(str(row[0]), row[1]) for row in cur.fetchall() if row[1]]
        for column, sequence in sequences:
            cur.execute(
                sql.SQL(
                    "select setval(%s, coalesce((select max({}) from {}.{}), 1), "
                    "(select count(*) > 0 from {}.{}))"
                ).format(
                    sql.Identifier(column),
                    sql.Identifier(schema),
                    sql.Identifier(table),
                    sql.Identifier(schema),
                    sql.Identifier(table),
                ),
                (sequence,),
            )
    target.commit()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Migrasi schema bot_sa dari Supabase ke PostgreSQL ArenHost."
    )
    parser.add_argument("--tables", nargs="*", default=DEFAULT_TABLES)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument(
        "--no-truncate",
        action="store_true",
        help="Jangan kosongkan tabel target sebelum copy.",
    )
    parser.add_argument(
        "--schema-only",
        action="store_true",
        help="Hanya jalankan migration SQL pada target.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    schema = safe_identifier(env_value("DB_SCHEMA", "bot_sa"))
    tables = [safe_identifier(table) for table in args.tables]
    batch_size = max(50, min(int(args.batch_size), 2000))

    print("Menghubungkan Supabase dan PostgreSQL ArenHost...", flush=True)
    with source_connection() as source, target_connection() as target:
        applied = run_target_migrations(target, schema)
        print(f"Migration target diterapkan: {len(applied)} file", flush=True)
        if args.schema_only:
            return 0

        if not args.no_truncate:
            truncate_tables(target, schema, tables)

        results: list[tuple[str, int, int]] = []
        for table in tables:
            if not table_exists(source, schema, table):
                print(f"Lewati {table}: tidak ada di source", flush=True)
                continue
            if not table_exists(target, schema, table):
                raise RuntimeError(f"Tabel target belum tersedia: {schema}.{table}")
            print(f"Menyalin {table}...", flush=True)
            source_total, target_total = copy_table(
                source,
                target,
                schema,
                table,
                batch_size,
            )
            reset_sequences(target, schema, table)
            results.append((table, source_total, target_total))
            print(
                f"  {table}: source={source_total}, target={target_total}",
                flush=True,
            )
            if table == "work_order_assignments":
                restore_work_order_assignment_links(
                    source,
                    target,
                    schema,
                    batch_size,
                )

        source_migrations = table_count(source, schema, "schema_migrations")
        target_migrations = table_count(target, schema, "schema_migrations")
        results.append(("schema_migrations", source_migrations, target_migrations))

        mismatches = [
            (table, source_total, target_total)
            for table, source_total, target_total in results
            if source_total != target_total
        ]
        if mismatches:
            print("VERIFIKASI GAGAL:", flush=True)
            for table, source_total, target_total in mismatches:
                print(
                    f"  {table}: source={source_total}, target={target_total}",
                    flush=True,
                )
            return 2

        print("MIGRASI POSTGRESQL SELESAI DAN TERVERIFIKASI.", flush=True)
        for table, source_total, target_total in results:
            print(
                f"  {table}: source={source_total}, target={target_total}",
                flush=True,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
