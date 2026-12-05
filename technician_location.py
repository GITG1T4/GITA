"""Voluntary Telegram Live Location: one latest fix, never device polling."""
import asyncio
import logging
import math
from datetime import datetime, timedelta, timezone

from psycopg import sql

PROMPT = '📋 Anda menerima WO baru\n📍 Bagikan lokasi live'
HELP = 'Ketuk 📎 → Lokasi → Bagikan Lokasi Live, lalu pilih durasi. Untuk berhenti, hentikan berbagi lokasi di Telegram.'
MAX_AGE = 180  # An old fix must never be presented as a current live position.
logger = logging.getLogger(__name__)


def migrate(store):
    s=sql.Identifier(store._schema_name())
    with store._connect() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.technician_live_locations (
            technician_id bigint PRIMARY KEY, telegram_user_id text NOT NULL,
            message_id bigint NOT NULL, latitude double precision NOT NULL,
            longitude double precision NOT NULL, accuracy_m double precision,
            started_at timestamptz NOT NULL, observed_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL, updated_at timestamptz NOT NULL DEFAULT now())''').format(s))
        cur.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.technician_location_prompts (
            assignment_id bigint NOT NULL, chat_id text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(assignment_id,chat_id))''').format(s))


def active_assignment_sql():
    return '''EXISTS(SELECT 1 FROM {s}.work_orders w
      JOIN {s}.work_order_assignments a ON a.id=w.latest_assignment_id AND a.active IS TRUE
      WHERE (a.main_technician_id=t.id OR a.partner_technician_id=t.id)
      AND upper(coalesce(w.kpro_status,'')) NOT IN ('COMPWORK','CANCLWORK','WORKFAIL'))'''


def locations(store, now=None):
    now=now or datetime.now(timezone.utc);s=sql.Identifier(store._schema_name())
    with store._connect() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('''SELECT l.technician_id,l.latitude,l.longitude,l.accuracy_m,
          l.observed_at,l.expires_at,t.full_name,t.nik,t.sto
          FROM {s}.technician_live_locations l JOIN {s}.technicians t ON t.id=l.technician_id
          WHERE t.active IS TRUE AND l.expires_at>%s AND {active}
          ORDER BY t.full_name''').format(s=s,active=sql.SQL(active_assignment_sql()).format(s=s)),(now,))
        result=[dict(zip([d.name for d in cur.description],r)) for r in cur.fetchall()]
    for r in result:
        age=max(0,(now-r['observed_at']).total_seconds())
        r.update(key='live:'+str(r['technician_id']),kind='live',label='Lokasi teknisi '+r['full_name'],
                 fresh=age<=MAX_AGE,age_seconds=round(age))
    return result


def reserve_prompt(store, assignment_id, chat_id):
    if not str(chat_id).isdigit() or int(chat_id)<=0:
        return False
    s=sql.Identifier(store._schema_name())
    with store._connect() as conn,conn.cursor() as cur:
        # Do not repeat the request while this recipient already shares a fresh fix.
        cur.execute(sql.SQL('''SELECT 1 FROM {s}.technician_live_locations
           WHERE telegram_user_id=%s AND expires_at>now()
             AND observed_at>now()-interval '3 minutes' LIMIT 1''').format(s=s),(str(chat_id),))
        if cur.fetchone():return False
        cur.execute(sql.SQL('''INSERT INTO {}.technician_location_prompts(assignment_id,chat_id)
           VALUES(%s,%s) ON CONFLICT DO NOTHING RETURNING assignment_id''').format(s),(int(assignment_id),str(chat_id)))
        reserved=bool(cur.fetchone())
        cur.execute(sql.SQL("DELETE FROM {}.technician_location_prompts WHERE created_at<now()-interval '14 days'").format(s))
        return reserved


async def send_prompt(bot, store, assignment, chat_id):
    """Notification failure must not turn successful WO delivery into a failure."""
    reserved=False
    try:
        reserved=await asyncio.to_thread(reserve_prompt,store,int(assignment['id']),str(chat_id))
        if not reserved:return False
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        await bot.send_message(chat_id=str(chat_id),text=PROMPT,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('📍 Cara bagikan lokasi live',callback_data='wo:location:help')]]))
        return True
    except Exception:
        logger.warning('Permintaan Live Location belum terkirim; assignment tetap berlaku.')
        if reserved:
            try:
                with store._connect() as conn,conn.cursor() as cur:
                    cur.execute(sql.SQL('DELETE FROM {}.technician_location_prompts WHERE assignment_id=%s AND chat_id=%s').format(sql.Identifier(store._schema_name())),(int(assignment['id']),str(chat_id)))
            except Exception:pass
        return False


def resolve_technician(store,uid):
    matches=[t for t in store.get_technician_by_telegram_identity(str(uid),'') if t.get('active')]
    if len(matches)!=1:
        raise ValueError('Akun Telegram harus terhubung ke tepat satu teknisi aktif. Hubungi admin.')
    t=matches[0];s=sql.Identifier(store._schema_name())
    with store._connect() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('SELECT 1 FROM {s}.technicians t WHERE t.id=%s AND {active}').format(s=s,active=sql.SQL(active_assignment_sql()).format(s=s)),(t['id'],))
        if not cur.fetchone():raise ValueError('Belum ada WO aktif yang di-assign kepada Anda.')
    return t


def timing(message, now):
    started=message.date.astimezone(timezone.utc)
    observed=(message.edit_date or message.date).astimezone(timezone.utc)
    period=getattr(message.location,'live_period',None)
    if not period:return started,observed,None
    # Telegram supports indefinite live sharing; require a fresh fix after restart
    # and never retain an old coordinate for more than 24 hours after its last event.
    expires=started+timedelta(seconds=int(period)) if int(period)!=2147483647 else observed+timedelta(hours=24)
    if observed>now+timedelta(seconds=60):raise ValueError('Waktu lokasi tidak valid.')
    return started,observed,min(expires,observed+timedelta(hours=24))


def receive(store,uid,message,now=None):
    now=now or datetime.now(timezone.utc)
    if getattr(message,'forward_origin',None) or getattr(message,'forward_from',None):
        raise ValueError('Bagikan Live Location sendiri, bukan pesan lokasi yang diteruskan.')
    t=resolve_technician(store,uid);started,observed,expires=timing(message,now)
    s=sql.Identifier(store._schema_name())
    if not expires or expires<=now:
        # A normal pin is not a live fix. A stop edit clears only the matching share.
        if message.edit_date:
            with store._connect() as conn,conn.cursor() as cur:
                cur.execute(sql.SQL('DELETE FROM {}.technician_live_locations WHERE technician_id=%s AND telegram_user_id=%s AND message_id=%s').format(s),(t['id'],str(uid),message.message_id))
        return 'stopped' if message.edit_date else 'static'
    if (now-observed).total_seconds()>MAX_AGE:return 'old'
    from wo_map import point
    latitude,longitude=point(message.location.latitude,message.location.longitude)
    accuracy=getattr(message.location,'horizontal_accuracy',None)
    if accuracy is not None:
        accuracy=float(accuracy)
        if not math.isfinite(accuracy) or accuracy<0:raise ValueError('Akurasi GPS tidak valid.')
    with store._connect() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('''INSERT INTO {}.technician_live_locations AS current
            (technician_id,telegram_user_id,message_id,latitude,longitude,accuracy_m,started_at,observed_at,expires_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(technician_id) DO UPDATE SET telegram_user_id=excluded.telegram_user_id,
            message_id=excluded.message_id,latitude=excluded.latitude,longitude=excluded.longitude,
            accuracy_m=excluded.accuracy_m,started_at=excluded.started_at,observed_at=excluded.observed_at,
            expires_at=excluded.expires_at,updated_at=now()
            WHERE (excluded.started_at>current.started_at OR
               (excluded.message_id=current.message_id AND excluded.observed_at>current.observed_at))''').format(s),
            (t['id'],str(uid),message.message_id,latitude,longitude,accuracy,started,observed,expires))
        cur.execute(sql.SQL('DELETE FROM {}.technician_live_locations WHERE expires_at<now()').format(s))
    return 'live'


async def location_message(update,context):
    if not update.effective_chat or update.effective_chat.type!='private':return
    if not update.effective_user or not update.effective_message:return
    message=update.effective_message
    if not message.location:return
    import postgres_store as store
    try:
        state=await asyncio.to_thread(receive,store,update.effective_user.id,message)
        if not message.edit_date:
            if state=='live':await message.reply_text('📍 Lokasi live diterima. Jarak ke WO akan diperbarui di peta SA.')
            elif state=='static':await message.reply_text('Lokasi ini berupa titik biasa. '+HELP)
    except ValueError as exc:
        if not message.edit_date:await message.reply_text(str(exc))
    except Exception:
        logger.warning('Live Location belum dapat disimpan; koordinat tidak ditulis ke log.')
        if not message.edit_date:await message.reply_text('Lokasi belum tersimpan. Coba bagikan kembali nanti.')


async def help_callback(update,context):
    if update.callback_query:
        await update.callback_query.answer()
        if update.effective_chat and update.effective_chat.type=='private':
            await update.effective_message.reply_text(HELP)


async def cleanup_job(context):
    import postgres_store as store
    def clean():
        s=sql.Identifier(store._schema_name())
        with store._connect() as conn,conn.cursor() as cur:
            cur.execute(sql.SQL('DELETE FROM {}.technician_live_locations WHERE expires_at<now()').format(s))
            cur.execute(sql.SQL("DELETE FROM {}.technician_location_prompts WHERE created_at<now()-interval '14 days'").format(s))
    try:await asyncio.to_thread(clean)
    except Exception:logger.warning('Pembersihan lokasi kedaluwarsa belum berhasil.')


def register_handlers(app):
    from telegram.ext import CallbackQueryHandler,MessageHandler,filters
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.LOCATION,location_message),group=-2)
    app.add_handler(CallbackQueryHandler(help_callback,pattern=r'^wo:location:help$'),group=-2)
    if app.job_queue:
        app.job_queue.run_repeating(cleanup_job,interval=3600,first=60,name='technician_location_cleanup')
