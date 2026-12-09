import asyncio
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from psycopg import sql

logger = logging.getLogger(__name__)
WIB = ZoneInfo('Asia/Jakarta')
STALE_AFTER = timedelta(hours=2)
WATCH_START_HOUR = 8
WATCH_END_HOUR = 22
STATE_PATH = Path(__file__).resolve().parent / 'run' / 'source_freshness_alert.json'
ALERT_LOCK = asyncio.Lock()
RECOVERY_STEPS = {
    'BIMA': 'Cek jalur inject BIMA. Cadangan manual: login WFM di n8n, lalu /downloadwfm.',
    'KPRO': 'Cek bridge KPRO n8n. Cadangan manual: /kpron8nlogin, lalu /kpron8nendstate.',
}


def read_last_updates(store):
    query = sql.SQL("""SELECT
        (SELECT greatest(inject_at, download_at) FROM {s}.bima_hybrid_state WHERE singleton),
        (SELECT max(run_time) FROM {s}.integration_runs
         WHERE upper(integration) = 'KPRO' AND upper(coalesce(status, '')) = 'SUCCESS')""").format(
        s=sql.Identifier(store._schema_name()))
    with store.get_connection() as connection, connection.cursor() as cursor:
        cursor.execute(query)
        bima_at, kpro_at = cursor.fetchone()
    return {'BIMA': bima_at, 'KPRO': kpro_at}


def stale_sources(last_updates, now):
    now = now.astimezone(WIB)
    if not WATCH_START_HOUR <= now.hour < WATCH_END_HOUR:
        return {}
    watch_start = now.replace(hour=WATCH_START_HOUR, minute=0, second=0, microsecond=0)
    stale = {}
    for source, updated_at in last_updates.items():
        counted_from = max(updated_at, watch_start) if updated_at else watch_start
        if now - counted_from > STALE_AFTER:
            stale[source] = updated_at
    return stale


def alert_text(source, updated_at):
    last_seen = updated_at.astimezone(WIB).strftime('%d/%m %H:%M WIB') if updated_at else 'belum ada'
    return (f'⚠️ Data {source} tidak ter-update lebih dari 2 jam (terakhir {last_seen}).\n'
            f'{RECOVERY_STEPS[source]}')


def read_state():
    try:
        return set(json.loads(STATE_PATH.read_text(encoding='utf-8')).get('alerted', []))
    except (OSError, ValueError, AttributeError):
        return set()


def write_state(alerted):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_PATH.with_suffix('.tmp')
    temporary.write_text(json.dumps({'alerted': sorted(alerted)}), encoding='utf-8')
    temporary.replace(STATE_PATH)


async def check_and_alert(telegram_bot, store, chat_ids, now=None):
    last_updates = await asyncio.to_thread(read_last_updates, store)
    stale = stale_sources(last_updates, now or datetime.now(WIB))
    async with ALERT_LOCK:
        alerted = read_state()
        still_alerted = alerted & set(stale)
        for source, updated_at in stale.items():
            if source in alerted:
                continue
            for chat_id in chat_ids:
                try:
                    await telegram_bot.send_message(chat_id=chat_id, text=alert_text(source, updated_at))
                except Exception:
                    logger.warning('Alert data %s gagal dikirim ke operator %s', source, chat_id)
            still_alerted.add(source)
        if still_alerted != alerted:
            write_state(still_alerted)
    return sorted(stale)
