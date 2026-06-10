from __future__ import annotations

from pathlib import Path

import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import postgres_store  # noqa: E402


def main() -> int:
    if not postgres_store._env_value("DATABASE_URL"):
        print("DATABASE_URL belum diisi.")
        return 1

    applied = postgres_store.run_migrations()
    for migration_name in applied:
        print(f"APPLIED {migration_name}")

    health = postgres_store.health_check()
    if health.get("ok"):
        print(f"BOT_SA_TABLE_COUNT {health.get('table_count', 0)}")
        print(f"TECHNICIANS_TOTAL {health.get('technicians_total', 0)}")
    else:
        print("MIGRATION_HEALTH_ERROR")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
