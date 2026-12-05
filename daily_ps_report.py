"""Daily PS target, live roster and BEST screenshot reports."""
import asyncio
import html
from datetime import date, datetime
from collections import defaultdict
import postgres_store

HOURS = tuple(range(10, 23))
LABELS = ("Perlu konseling", "Peringatan keras", "Kurang produktif", "Sesuai target", "Mantap jiwa")

def category(ps):
    return LABELS[min(max(int(ps or 0), 0), 4)]

def load_day_rows(day, **filters):
    metrics = postgres_store.fetch_performance_dashboard(start_date=day, end_date=day, grain="two_hour", **filters)
    profiles = {postgres_store.normalize_nik(t.get("nik")): t for t in postgres_store.fetch_technicians(active_only=False, include_archived=True)}
    latest = {}
    for entry in postgres_store.fetch_jadwal_kehadiran_for_month(day.year, day.month):
        if str(entry.get("schedule_date"))[:10] != day.isoformat(): continue
        nik = postgres_store.normalize_nik(entry.get("nik"))
        if nik not in profiles or not profiles[nik].get("active", True) or profiles[nik].get("archived_at"): continue
        def version(r): return (str(r.get("input_timestamp") or r.get("updated_at") or ""), int(r.get("id") or 0))
        if nik not in latest or version(entry) > version(latest[nik]): latest[nik] = entry
    scheduled = {nik for nik, r in latest.items() if str(r.get("status") or "").strip().upper() in {"M", "MASUK", "H", "HADIR", "PRESENT"}}
    holidays = {nik for nik, r in latest.items() if str(r.get("status") or "").strip().upper() in {"L", "LIBUR", "OFF"}}
    rows = {postgres_store.normalize_nik(r.get("technician_nik")): dict(r) for r in metrics.get("technician_rows", [])}
    for nik in scheduled | holidays:
        if nik not in rows:
            t = profiles.get(nik, {})
            rows[nik] = dict(technician_nik=nik, technician_name=t.get("full_name") or latest[nik].get("full_name") or nik, service_area=t.get("service_area") or "", sto=t.get("sto") or "", ps_count=0, ao_count=0, mo_count=0, pda_count=0, sc_count=0, active_days=0)
    for nik, row in rows.items():
        t = profiles.get(nik, {})
        row.update(scheduled_off_h=nik in holidays, scheduled_on_h=nik in scheduled, category=category(row.get("ps_count")), telegram_username=str(t.get("telegram_username") or "").lstrip("@"), telegram_chat_id=str(t.get("telegram_user_id") or t.get("telegram_chat_id") or ""))
        if nik in scheduled: row["sto"] = t.get("sto") or row.get("sto") or "BELUM MAPPING"
    return sorted(rows.values(), key=lambda r: (-int(r.get("ps_count") or 0), str(r.get("technician_name") or ""), r["technician_nik"]))

def mention(row):
    if row.get("telegram_username"): return "@" + html.escape(row["telegram_username"])
    if row.get("telegram_chat_id", "").isdigit(): return '<a href="tg://user?id=' + row["telegram_chat_id"] + '">' + html.escape(row["technician_name"]) + '</a>'
    return html.escape(row["technician_name"])

def report_pages(rows, timestamp):
    members = sorted((r for r in rows if r.get("scheduled_on_h")), key=lambda r: (-int(r.get("ps_count") or 0), str(r.get("technician_name") or ""), str(r.get("technician_nik") or "")))
    holidays = sorted((r for r in rows if r.get("scheduled_off_h")), key=lambda r: (str(r.get("sto") or ""), str(r.get("technician_name") or "")))
    if not members and not holidays:
        return []
    icons = {'Mantap jiwa': '🔵', 'Sesuai target': '🟢', 'Kurang produktif': '🟡', 'Peringatan keras': '🟠', 'Perlu konseling': '🔴'}
    caption = '<b>Pencapaian Produktifitas</b>\n' + timestamp + '\n' + str(len(members)) + ' teknisi MASUK · Target 3 PS/orang\n\n'
    caption += '\n'.join(str(rank) + '. ' + icons.get(r['category'], '⚪') + ' ' + mention(r) + ' — <b>' + str(r['ps_count']) + ' PS</b>' for rank, r in enumerate(members, 1))
    caption += '\n\n🔵 Mantap jiwa · 🟢 Sesuai target\n🟡 Kurang produktif · 🟠 Peringatan keras\n🔴 Perlu konseling'
    if holidays:
        caption += '\n\n<b>Teknisi jadwal LIBUR · '+str(len(holidays))+' orang</b>\n'
        caption += '\n'.join(str(i)+'. ⚪ '+mention(r)+' — <b>'+str(r.get('ps_count') or 0)+' PS</b>' for i,r in enumerate(holidays,1))
        caption += '\nTidak masuk penilaian target teknisi MASUK.'
    body = ''.join('<tr><td>' + html.escape(r['technician_name']) + '<small>' + html.escape(r['technician_nik']) + '</small></td><td>' + html.escape(str(r.get('sto') or '-')) + '</td><td>' + str(r['ao_count']) + '</td><td>' + str(r['mo_count']) + '</td><td>' + str(r['pda_count']) + '</td><td>' + str(r['sc_count']) + '</td><td><b>' + str(r['ps_count']) + '</b></td><td>' + r['category'] + '</td></tr>' for r in members)
    document = '<html><meta charset="utf-8"><style>body{font:18px Arial;background:#0b1c27;color:#edf6fc;padding:24px}table{width:100%;border-collapse:collapse}th,td{padding:10px;text-align:left;border-bottom:1px solid #365465}th{color:#24d8ee}small{display:block;font-size:12px;color:#a3bdcc}</style><h2>Produktivitas PS · Semua Teknisi MASUK</h2><p>' + timestamp + ' · Target 3 PS / teknisi</p><table><tr><th>Teknisi / NIK</th><th>STO</th><th>AO</th><th>MO</th><th>PDA</th><th>SC</th><th>PS</th><th>Keterangan</th></tr>' + body + '</table></html>'
    if holidays:
        document=document.replace('</body>', '') if '</body>' in document else document
        extra='<h3>Teknisi jadwal LIBUR</h3><p>Tidak masuk penilaian target teknisi MASUK.</p><table><tr><th>Teknisi / NIK</th><th>STO</th><th>PS</th><th>Jadwal</th></tr>'
        extra+=''.join('<tr><td>'+html.escape(str(r['technician_name']))+'<small>'+html.escape(str(r['technician_nik']))+'</small></td><td>'+html.escape(str(r.get('sto') or '-'))+'</td><td>'+str(r.get('ps_count') or 0)+'</td><td>LIBUR</td></tr>' for r in holidays)+'</table>'
        document=document.replace('</html>',extra+'</html>')
    return [(document, caption)]

def capture_table(document):
    from playwright.sync_api import sync_playwright
    from pathlib import Path
    import base64
    font = base64.b64encode((Path(__file__).parent / "report_font.ttf").read_bytes()).decode("ascii")
    document = document.replace('<style>', '<style>@font-face{font-family:Report;src:url(data:font/ttf;base64,' + font + ')}body{font-family:Report!important}')
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1200, "height": 100}, device_scale_factor=1)
        page.set_content(document)
        page.evaluate("document.fonts.ready")
        image = page.locator("body").screenshot()
        browser.close()
        return image

def capture_web_report(day, timestamp):
    """Capture the actual performance dashboard table with the live roster switch."""
    import web_app
    from pathlib import Path
    import base64, mimetypes
    from urllib.parse import urlparse, unquote
    from playwright.sync_api import sync_playwright
    root = Path(__file__).resolve().parent
    with web_app.app.test_request_context('/performance?start_date=' + day.isoformat() + '&end_date=' + day.isoformat() + '&scheduled_only=1'):
        document = web_app.performance_dashboard_page()
    document = document.replace('<head>', '<head><base href="https://sa-palangkaraya.telkomakses-borneo.id/">', 1)
    font = base64.b64encode((root / 'report_font.ttf').read_bytes()).decode('ascii')
    profiles = {postgres_store.normalize_nik(t.get('nik')): t for t in postgres_store.fetch_technicians(active_only=False, include_archived=True)}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width':1600, 'height':100}, device_scale_factor=1)
        def resource(route):
            path = unquote(urlparse(route.request.url).path)
            target = (root / path.lstrip('/')).resolve()
            if path.startswith('/static/') and target.is_relative_to((root/'static').resolve()) and target.is_file():
                route.fulfill(body=target.read_bytes(), content_type=mimetypes.guess_type(str(target))[0] or 'application/octet-stream')
            else: route.abort()
        page.route('**/*', resource)
        page.set_content(document, wait_until='load')
        page.add_style_tag(content='@font-face{font-family:Report;src:url(data:font/ttf;base64,' + font + ')}#productivityTable{font-family:Report!important;font-size:16px} .scheduled-only-switch,.productivity-table-filter,.column-picker{display:none!important}')
        section = page.locator('#productivityTable').locator('xpath=ancestor::section[1]')
        section.evaluate("el => {el.id='psWebCapture';document.body.appendChild(el);el.style.width='1600px';el.style.maxWidth='none'}")
        page.add_style_tag(content='body{display:block!important;margin:0!important;padding:0!important}body>:not(#psWebCapture){display:none!important}#psWebCapture,#psWebCapture *{font-family:Report!important}#psWebCapture .table-wrap{overflow:visible!important}#psWebCapture table{min-width:0!important;width:100%!important}#psWebCapture{overflow:visible!important}#psWebCapture .ps-total-button{font-family:Report!important}')
        section.locator('h3').evaluate('(el) => {el.textContent="Pencapaian Produktifitas"}')
        section.locator('.section-heading p').evaluate('(el, value) => {el.textContent=value}', timestamp)
        page.evaluate('document.fonts.ready')
        members = page.locator('[data-productivity-row]').evaluate_all('(rows) => rows.map(r=>({technician_nik:r.dataset.nik,technician_name:r.dataset.name,sto:r.dataset.stoReport,ps_count:Number(r.dataset.psReport),category:r.dataset.categoryReport,scheduled_on_h:true}))')
        for member in members:
            profile = profiles.get(member['technician_nik'], {})
            member['telegram_username'] = str(profile.get('telegram_username') or '').lstrip('@')
            member['telegram_chat_id'] = str(profile.get('telegram_user_id') or profile.get('telegram_chat_id') or '')
            for key in ['ao_count','mo_count','pda_count','sc_count']:member[key]=0
        holidays=[r for r in load_day_rows(day) if r.get('scheduled_off_h')]
        if holidays:
            extra=report_pages(holidays,timestamp)[0][0].split('<h3>Teknisi jadwal LIBUR</h3>',1)[1].removesuffix('</html>')
            section.evaluate('(el, extra) => {el.insertAdjacentHTML("beforeend", "<h3>Teknisi jadwal LIBUR</h3>"+extra)}',extra)
        image = section.screenshot()
        browser.close()
    pages = report_pages(members+holidays, timestamp)
    return image, pages[0][1] if pages else '<b>Pencapaian Produktifitas</b>\n' + timestamp + '\nBelum ada teknisi terjadwal MASUK.', len(members)

async def send_scheduled_daily_ps_report(context):
    import bot
    now = datetime.now(bot.LOCAL_TIMEZONE)
    try:
        image, caption, total = await asyncio.to_thread(capture_web_report, now.date(), now.strftime("%d/%m/%Y %H:%M WIB"))
        kwargs = {}
        kwargs['message_thread_id'] = 193
        for chat_id in bot.WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS:
            await context.bot.send_photo(chat_id=chat_id, photo=image, caption=caption if len(caption)<=1000 else 'Pencapaian Produktifitas · ' + now.strftime('%d/%m/%Y %H:%M WIB'), parse_mode='HTML', **kwargs)
            if len(caption)>1000:
                chunks = ['']
                for line in caption.splitlines():
                    if len(chunks[-1]) + len(line) + 1 > 3500: chunks.append('')
                    chunks[-1] += line + '\n'
                for chunk in chunks:
                    await context.bot.send_message(chat_id=chat_id,text=chunk,parse_mode='HTML',**kwargs)
        bot.logger.info("DAILY_PS_BEST_SENT date=%s scheduled=%s pages=1 source=WEB", now.date(), total)
    except Exception:
        bot.logger.exception("DAILY_PS_BEST_FAILED")
        raise
