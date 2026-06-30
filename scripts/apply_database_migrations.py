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

    backend = postgres_store.database_backend_info()
    print(f"DATABASE_BACKEND {backend['label']}")
    for migration_name in postgres_store.run_migrations():
        print(f"APPLIED {migration_name}")

    health = postgres_store.health_check()
    if not health.get("ok"):
        print(f"MIGRATION_HEALTH_ERROR {health.get('error', 'unknown')}")
        return 1
    print(f"BOT_SA_TABLE_COUNT {health.get('table_count', 0)}")
    print(f"TECHNICIANS_TOTAL {health.get('technicians_total', 0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
