"""Edit delivered WO messages when source facts change; never alter assignments."""
import asyncio
import hashlib
import json
import logging
from psycopg import sql
import postgres_store as store

logger = logging.getLogger(__name__)

def table():
    return sql.Identifier(store._schema_name(), 'work_order_live_messages')

def install():
    with store.get_connection() as conn:
        conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {} (
            chat_id text NOT NULL, message_id bigint NOT NULL,
            work_order_id bigint NOT NULL, assignment_id bigint, notification_id bigint,
            content_hash text NOT NULL DEFAULT '', checked_at timestamptz NOT NULL DEFAULT 'epoch',
            disabled boolean NOT NULL DEFAULT false,
            PRIMARY KEY(chat_id,message_id))''').format(table()))
        conn.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS source_signature text NOT NULL DEFAULT ''").format(table()))

def track_assignment_message(assignment, chat_id, message_id):
    with store.get_connection() as conn:
        conn.execute(sql.SQL('''INSERT INTO {} (chat_id,message_id,work_order_id,assignment_id)
            VALUES (%s,%s,%s,%s) ON CONFLICT (chat_id,message_id) DO NOTHING''').format(table()),
            (str(chat_id),int(message_id),int(assignment['work_order_id']),int(assignment['id'])))

def candidates():
    schema=sql.Identifier(store._schema_name())
    with store.get_connection() as conn:
        # Existing notification messages have durable Telegram IDs. Register once, never resend.
        conn.execute(sql.SQL('''INSERT INTO {t} (chat_id,message_id,work_order_id,notification_id)
            SELECT d.chat_id,d.telegram_message_id,n.work_order_id,n.id
            FROM {s}.work_order_notification_deliveries d
            JOIN {s}.work_order_new_notifications n ON n.id=d.notification_id
            JOIN {s}.work_orders w ON w.id=n.work_order_id
            WHERE d.delivery_status='SENT' AND d.telegram_message_id IS NOT NULL
              AND upper(coalesce(w.kpro_status,'')) NOT IN ('COMPWORK','CANCLWORK','WORKFAIL')
            ON CONFLICT (chat_id,message_id) DO NOTHING''').format(t=table(),s=schema))
        cur=conn.execute(sql.SQL("""SELECT t.*, md5((to_jsonb(w)-'last_seen_at'-'updated_at'-'first_seen_at')::text
                || coalesce(n.assignment_id::text,t.assignment_id::text,'') || ':update-buttons-v2') AS current_signature
            FROM {t} t JOIN {s}.work_orders w ON w.id=t.work_order_id
            LEFT JOIN {s}.work_order_new_notifications n ON n.id=t.notification_id
            WHERE NOT t.disabled AND t.source_signature <> md5((to_jsonb(w)-'last_seen_at'-'updated_at'-'first_seen_at')::text
                || coalesce(n.assignment_id::text,t.assignment_id::text,'') || ':update-buttons-v2')
            ORDER BY w.last_seen_at DESC,t.checked_at,t.chat_id,t.message_id LIMIT 100""").format(t=table(),s=schema))
        return [dict(zip([d.name for d in cur.description],r)) for r in cur.fetchall()]

def save_result(row, digest=None, disabled=False):
    with store.get_connection() as conn:
        conn.execute(sql.SQL('''UPDATE {} SET checked_at=now(),content_hash=coalesce(%s,content_hash),disabled=%s,source_signature=coalesce(%s,source_signature)
            WHERE chat_id=%s AND message_id=%s''').format(table()),
            (digest,disabled,row.get('current_signature') if digest else None,row['chat_id'],row['message_id']))

def render(api,row):
    if row.get('notification_id'):
        n=store.get_work_order_new_notification(row['notification_id'])
        if not n:return None
        order=store.get_work_order_detail(n['work_order_id'])
        if not order:return None
        keyboard=(api.build_bot_assignment_keyboard(int(n['assignment_id']))
            if n.get('assignment_id') else api.build_new_order_admin_keyboard(n['id'],n['work_order_id']))
        return api.build_new_order_admin_message(n,order),keyboard
    assignment=store.get_work_order_assignment(row['assignment_id'])
    if not assignment or not assignment.get('active'):return None
    return api.build_bot_assignment_message(assignment),api.build_bot_assignment_keyboard(assignment['id'])

def content_hash(text,keyboard):
    return hashlib.sha256((text+json.dumps(keyboard.to_dict(),sort_keys=True,ensure_ascii=False)).encode()).hexdigest()

async def refresh_live_messages(context):
    import bot as api
    if not store.is_write_enabled():return
    for row in await asyncio.to_thread(candidates):
        digest=None;disabled=False
        try:
            rendered=await asyncio.to_thread(render,api,row)
            if not rendered:
                disabled=True
                continue
            text,keyboard=rendered
            digest=content_hash(text,keyboard)
            if digest==row['content_hash']:continue
            try:
                await context.bot.edit_message_text(chat_id=row['chat_id'],message_id=row['message_id'],
                    text=text,parse_mode='HTML',reply_markup=keyboard,disable_web_page_preview=True)
            except Exception as exc:
                error=str(exc).lower()
                if 'message is not modified' not in error:
                    if 'message to edit not found' in error or "message can't be edited" in error:disabled=True
                    digest=None
                    logger.warning('WO message refresh %s/%s: %s',row['chat_id'],row['message_id'],str(exc)[:180])
        except Exception:
            digest=None
            logger.exception('WO message refresh failed')
        finally:
            await asyncio.to_thread(save_result,row,digest,disabled)
