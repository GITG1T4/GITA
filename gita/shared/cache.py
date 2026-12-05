import time
from typing import Any

from gita.config import (
    CACHE_TTL_SECONDS,
    SHEET_STALE_CACHE_TTL_SECONDS,
)
from gita.shared.text import parse_positive_integer


sheet_cache: dict[tuple[str, str], tuple[float, Any]] = {}


READ_CACHEABLE_SHEET_METHODS = {"get_all_records", "get_all_values", "row_values", "col_values", "get"}


def build_cache_key(namespace: str, method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[str, str]:
    return (
        namespace,
        f"{method_name}|{repr(args)}|{repr(sorted(kwargs.items()))}",
    )


def get_cached_value(
    namespace: str,
    method_name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    *,
    ttl_seconds: int | None = None,
) -> Any | None:
    cache_key = build_cache_key(namespace, method_name, args, kwargs)
    cached = sheet_cache.get(cache_key)
    if not cached:
        return None

    cached_at, value = cached
    ttl = CACHE_TTL_SECONDS if ttl_seconds is None else ttl_seconds
    cache_age = time.time() - cached_at
    if cache_age > ttl:
        if cache_age > SHEET_STALE_CACHE_TTL_SECONDS:
            sheet_cache.pop(cache_key, None)
        return None

    return value


def set_cached_value(namespace: str, method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any], value: Any) -> None:
    cache_key = build_cache_key(namespace, method_name, args, kwargs)
    sheet_cache[cache_key] = (time.time(), value)


def get_derived_cached_value(
    namespace: str,
    method_name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    *,
    ttl_seconds: int | None = None,
) -> tuple[bool, Any]:
    if kwargs:
        return False, None

    all_values = get_cached_value(namespace, "get_all_values", (), {}, ttl_seconds=ttl_seconds)
    if all_values is None:
        return False, None

    if method_name == "row_values" and len(args) == 1:
        row_number = parse_positive_integer(str(args[0]))
        if row_number is None or row_number <= 0:
            return True, []
        row_index = row_number - 1
        if row_index >= len(all_values):
            return True, []
        return True, list(all_values[row_index])

    if method_name == "col_values" and len(args) == 1:
        column_number = parse_positive_integer(str(args[0]))
        if column_number is None or column_number <= 0:
            return True, []
        column_index = column_number - 1
        return True, [
            row[column_index] if len(row) > column_index else ""
            for row in all_values
        ]

    return False, None


def invalidate_cache(*namespaces: str) -> None:
    if not namespaces:
        sheet_cache.clear()
        return

    cache_keys = [key for key in sheet_cache if key[0] in namespaces]
    for key in cache_keys:
        sheet_cache.pop(key, None)


def get_stale_cached_sheet_value(
    namespace: str,
    method_name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> tuple[bool, Any]:
    if method_name not in READ_CACHEABLE_SHEET_METHODS:
        return False, None

    has_derived, derived_value = get_derived_cached_value(
        namespace,
        method_name,
        args,
        kwargs,
        ttl_seconds=SHEET_STALE_CACHE_TTL_SECONDS,
    )
    if has_derived:
        return True, derived_value

    cached_value = get_cached_value(
        namespace,
        method_name,
        args,
        kwargs,
        ttl_seconds=SHEET_STALE_CACHE_TTL_SECONDS,
    )
    if cached_value is not None:
        return True, cached_value

    return False, None
