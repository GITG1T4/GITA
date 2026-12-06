from __future__ import annotations

from typing import Any

from psycopg import sql

import postgres_store as store

MAX_PAGE_ROWS = 100


def fetch_page_with_total(query: sql.Composed, params: list[Any], limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
    with store._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(query, [*params, max(1, min(int(limit), MAX_PAGE_ROWS)), max(0, int(offset))])
            columns = [desc.name for desc in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]
    total = int(rows[0]["total_rows"]) if rows else 0
    for row in rows:
        del row["total_rows"]
    return rows, total


def text_filters(filters: list[tuple[str, str]], status: str, search_columns: list[str], search: str) -> tuple[sql.Composable, list[Any]]:
    clauses: list[sql.Composable] = []
    params: list[Any] = []
    for column, value in filters:
        if str(value or "").strip():
            clauses.append(sql.SQL("{} ilike %s").format(sql.Identifier(column)))
            params.append(f"%{str(value).strip()}%")
    if str(status or "").strip():
        clauses.append(sql.SQL("upper(coalesce(status, '')) = %s"))
        params.append(str(status).strip().upper())
    if str(search or "").strip():
        matches = [sql.SQL("{} ilike %s").format(sql.Identifier(column)) for column in search_columns]
        clauses.append(sql.SQL("(") + sql.SQL(" or ").join(matches) + sql.SQL(")"))
        params.extend([f"%{str(search).strip()}%"] * len(search_columns))
    where_sql = sql.SQL(" where ") + sql.SQL(" and ").join(clauses) if clauses else sql.SQL("")
    return where_sql, params


def fetch_bot_log_page(*, command: str = "", status: str = "", search: str = "", limit: int = 25, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    if not store.is_read_enabled():
        return [], 0
    where_sql, params = text_filters([("command", command)], status, ["command", "message", "detail", "username", "full_name"], search)
    query = sql.SQL(
        """
        select to_char(log_time, 'DD/MM/YYYY HH24:MI:SS') as log_time_text, command, status,
               coalesce(full_name, '') as full_name,
               coalesce('@' || nullif(username, ''), user_id::text, '') as user_handle,
               coalesce(chat_id::text, '') as chat_id, coalesce(chat_type, '') as chat_type,
               left(coalesce(nullif(detail, ''), message, ''), 240) as summary,
               count(*) over () as total_rows
        from {}.bot_logs
        {where_sql}
        order by log_time desc, id desc
        limit %s offset %s
        """
    ).format(sql.Identifier(store._schema_name()), where_sql=where_sql)
    return fetch_page_with_total(query, params, limit, offset)


def fetch_integration_run_page(*, integration: str = "", status: str = "", search: str = "", limit: int = 25, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    if not store.is_read_enabled():
        return [], 0
    where_sql, params = text_filters([("integration", integration)], status, ["integration", "command", "file_name", "detail"], search)
    query = sql.SQL(
        """
        select id, to_char(run_time, 'DD/MM/YYYY HH24:MI:SS') as run_time_text, integration, command, status,
               coalesce(rows_written::text, '-') || '/' || coalesce(rows_read::text, '-') as rows_text,
               coalesce(rows_written, 0) > 0 as has_rows, file_name, left(coalesce(detail, ''), 240) as summary,
               count(*) over () as total_rows
        from {}.integration_runs
        {where_sql}
        order by run_time desc, id desc
        limit %s offset %s
        """
    ).format(sql.Identifier(store._schema_name()), where_sql=where_sql)
    return fetch_page_with_total(query, params, limit, offset)
