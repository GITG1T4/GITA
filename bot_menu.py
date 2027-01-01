from html import escape
from telegram import BotCommand, BotCommandScopeDefault, BotCommandScopeChat, BotCommandScopeChatMember, InlineKeyboardButton, InlineKeyboardMarkup

CATALOG = []
def add(category,audience,rows):
    for command,description,*usage in rows:
        CATALOG.append((command,description,category,audience,usage[0] if usage else ''))

add('utama','all',[
 ('start','Informasi awal bot'),('menu','Buka semua kategori menu'),('ping','Cek bot aktif'),('batal','Batalkan input yang sedang berjalan'),
 ('isi','Isi absensi teknisi'),('kegiatan','Hadir / tidak hadir, foto kamera dan keterangan'),
 ('statussaya','Lihat status absensi saya'),('laporansaya','Lihat riwayat absensi saya')])
add('operasional','all',[
 ('ops','Ajukan uang operasional'),('opsselesai','Selesaikan OPS dengan ODO dan nota'),('opssaya','Lihat riwayat OPS saya'),('surattugas','Ajukan surat tugas')])
add('monitoring','all',[
 ('cari','Cari teknisi berdasarkan nama atau NIK','nama/NIK'),('belumabsen','Lihat teknisi yang belum absen'),('rekapabsen','Lihat rekap absensi harian'),('rekaptelat','Lihat rekap keterlambatan'),('leaderboard','Lihat peringkat disiplin teknisi'),
 ('idgroup','Lihat ID chat dan grup')])
add('kpro','operator',[
 ('kpron8nlogin','Login KPRO melalui bot dengan CAPTCHA dan OTP'),('kpron8nstatus','Cek sesi KPRO n8n'),('kpron8nendstate','Ambil data Endstate melalui KPRO n8n')])
add('integrasi','owner',[
 ('bimastatus','Cek sesi BIMA / WFM'),('downloadwfm','Unduh data workorder WFM'),('kirimfile','Kirim hasil unduhan terbaru','wfm/kpro/semua'),
 ('tacticallogin','Login Tactical melalui bot'),('tacticalstatus','Cek sesi Tactical'),('tacticalsummary','Capture Summary Provisioning'),('tacticalassurance','Capture Summary Assurance'),('tacticalsummaryall','Capture Provisioning dan Assurance'),('tacticalabsensync','Sinkron absensi Tactical','[YYYY-MM-DD]'),('tacticalmonthsync','Sinkron absensi historis bulanan','YYYY-MM'),('tacticalmastersync','Sinkron master teknisi Tactical'),('tacticalsyncall','Sinkron master, absensi hari ini, dan rekap bulanan Tactical'),
 ('kprostatus','Cek sesi KPRO worker'),('kproendstate','Capture Fulfillment Endstate KPRO'),('synckprosnapshot','Sinkron snapshot KPRO ke database'),('sessionstatus','Cek sesi layanan integrasi')])
add('admin','owner',[
 ('ordernotif','Atur notifikasi WO personal dan grup'),('approveops','Setujui OPS dan unggah bukti transfer','REQUEST_ID'),('rejectops','Tolak permintaan OPS','REQUEST_ID alasan'),('rekapops','Lihat rekap permintaan OPS'),('pendingapproval','Lihat akun yang menunggu persetujuan'),('approveakun','Setujui akun teknisi','NIK'),('rejectakun','Tolak akun teknisi','NIK alasan'),('broadcastjob','Broadcast berdasarkan Job ID','JOB_ID pesan'),('syncrekap','Sinkron ulang rekap absensi'),
 ('restartbot','Restart layanan bot'),('restartweb','Muat ulang layanan web'),('restartotp','Restart layanan OTP'),('restartall','Restart seluruh layanan'),('cleanupstorage','Bersihkan penyimpanan sesuai kebijakan'),('testreminder','Kirim uji reminder absensi'),('testlaporanakhir','Kirim uji laporan akhir'),('testkproreport','Uji capture laporan KPRO')])
add('monitoring','all',[('penilaian','Ranking teknisi dan penilaian Korlap / HSA')])
add('monitoring','all',[('pekerjaanmanual','Pekerjaan manual produktivitas · HSA/Korlap')])
add('monitoring','all',[('validasimapping','Validasi mapping STO / Real Job HSA dan Korlap')])
add('monitoring','primary',[('ai','Tanya data operasional atau dokumen','pertanyaan'),('aireset','Reset percakapan AI'),('aidiag','Lihat status layanan AI')])
add('admin','primary',[('aturtopik','Bagi pesan pribadi bot ke topik grup','[mati]')])
add('integrasi','primary',[('bimaakun','Pilih akun BIMA 1 atau 2','[1/2]')])
add('integrasi','primary',[('bimadownload','Atur download BIMA per jam','on/off/status')])
add('integrasi','owner',[('ontactical','Nyalakan login otomatis Tactical'),('offtactical','Matikan login otomatis Tactical')])
add('ont','all',[
 ('replace','Daftar ONT yang perlu diganti'),('replaceall','Daftar replacement ONT semua STO'),('replaceprio','Daftar replacement ONT prioritas'),
 ('ontcari','Cari ONT dari nomor layanan, tiket, atau SN','kunci')])
add('ont','primary',[
 ('ontupload','Impor Excel follow-up Admin CC Telkomsel'),('ontexport','Unggah export Tactical ONT manual dengan pratinjau'),
 ('ontlist','Daftar order panggilan ONT per kategori','[kategori] [STO] [hal]'),('onttactical','Panel login dan update Tactical ONT'),
 ('ontlogin','Login Tactical ONT'),('ontupdate','Update Tactical ONT sekarang'),('ontbrief','Ringkasan harian ONT'),
 ('ontbatal','Hentikan alur login Tactical ONT'),('ontcancel','Batalkan unggah file ONT')])
add('admin','primary',[('laporanprogres','Lihat laporan progres WO di chat pribadi'),('kprootp','Kelola relay OTP KPRO di chat pribadi')])
ALIASES={'hadirkegiatan':'kegiatan','alasankegiatan':'kegiatan','briefing':'kegiatan','sbbsaya':'opssaya','rekapsbb':'rekapops','rejectsbb':'rejectops','sbb':'ops','approvesbb':'approveops','sbbselesai':'opsselesai','st':'surattugas','tactical_login':'tacticallogin','synctacticalabsen':'tacticalabsensync','lensasummary':'tacticalsummary','lensaassurance':'tacticalassurance'}
LABELS={'utama':'Absensi & kegiatan','operasional':'OPS & surat tugas','monitoring':'Monitoring & AI','ont':'ONT Replacement','kpro':'Login KPRO','integrasi':'Integrasi data','admin':'Administrasi & layanan'}

def api_module():
    import sys
    main=sys.modules.get('__main__')
    if main and hasattr(main,'is_kpro_operator_user'):return main
    import bot
    return bot

def allowed(audience,role):
    return audience=='all' or audience=='operator' and role in {'operator','owner','primary'} or audience=='owner' and role in {'owner','primary'} or audience=='primary' and role=='primary'

def role_for(update):
    api=api_module()
    if api.is_primary_owner_user(update):return 'primary'
    if api.is_owner_user(update):return 'owner'
    if api.is_kpro_operator_user(update):return 'operator'
    return 'all'

def entries(role):return [row for row in CATALOG if allowed(row[3],role)]

def page(role,category='home'):
    available=entries(role)
    categories=[key for key in LABELS if any(r[2]==key for r in available)]
    if category not in categories:category='home'
    if category=='home':
        text='<b>📚 MENU SA PALANGKA</b>\n\nPilih kategori untuk melihat perintah yang tersedia.\n\n<b>Work Order</b>\nAssign dan Reassign tersedia pada pesan WO untuk admin berwenang. Teknisi memakai tombol Progress, Kendala, dan DONE AHR pada pesan tugasnya.'
    else:
        text='<b>'+escape(LABELS[category])+'</b>\n\n'
        for cmd,description,_,audience,usage in available:
            if _==category:text+='/'+cmd+(' '+escape(usage) if usage else '')+' — '+escape(description)+'\n'
        aliases=[f'/{alias} = /{cmd}' for alias,cmd in ALIASES.items() if any(r[0]==cmd and r[2]==category for r in available)]
        if aliases:text+='\n<b>Alias yang tetap aktif</b>\n'+'\n'.join(aliases)
        if category=='ont':
            from ont_mission.tsel import SA_BY_STO
            text+='\nPer STO: '+' '.join('/replace'+sto.lower() for sto in SA_BY_STO)
        if category=='kpro':text+='\n\nJalankan login di chat pribadi bot; ikuti CAPTCHA dan OTP yang diminta.'
    buttons=[[InlineKeyboardButton(LABELS[key],callback_data='menuv2:'+key)] for key in categories if key!=category]
    if category!='home':buttons.append([InlineKeyboardButton('‹ Menu utama',callback_data='menuv2:home')])
    return text,InlineKeyboardMarkup(buttons)

async def menu_callback(update,context):
    query=update.callback_query
    if not query:return
    from gita.owner_topics.routes import is_personal
    if update.effective_chat and not is_personal(update.effective_chat):
        await query.answer('Buka /menu di chat pribadi bot untuk menu sesuai akses Anda.',show_alert=True)
        return
    await query.answer()
    category=str(query.data or '').partition(':')[2]
    text,keyboard=page(role_for(update),category)
    if query.message and query.message.text_html==text:return
    try:await query.edit_message_text(text,parse_mode='HTML',reply_markup=keyboard)
    except Exception as exc:
        if 'message is not modified' not in str(exc).lower():raise

async def publish_commands(telegram_bot):
    api=api_module()
    def commands(role):return [BotCommand(cmd,description[:256]) for cmd,description,*_ in entries(role)]
    await telegram_bot.set_my_commands(commands('all'),scope=BotCommandScopeDefault())
    owners=set(api.build_owner_chat_ids());primary=str(api.get_primary_owner_chat_id())
    operators=set(api.build_kpro_operator_chat_ids())
    from gita.owner_topics.routes import active_routes
    routes=active_routes()
    owner_group=str(routes.group) if routes else ''
    groups={str(api.GROUP_CHAT_ID or ''),str(api.WORK_ORDER_NEW_GROUP_CHAT_ID or '')}- {''}
    for uid in sorted(owners|operators):
        if not str(uid).isdigit():continue
        role='primary' if str(uid)==primary else 'owner' if uid in owners else 'operator'
        await telegram_bot.set_my_commands(commands(role),scope=BotCommandScopeChat(int(uid)))
        for gid in groups|({owner_group} if owner_group and str(uid)==primary else set()):
            try:await telegram_bot.set_my_commands(commands(role),scope=BotCommandScopeChatMember(int(gid),int(uid)))
            except Exception:api.logger.warning('Gagal memperbarui command scope grup %s untuk %s',gid,uid)
    return {'public':len(commands('all')),'operator':len(commands('operator')),'owner':len(commands('primary'))}

async def post_init(application):
    try:await publish_commands(application.bot)
    except Exception:api_module().logger.exception('Gagal memperbarui menu perintah Telegram')

add("monitoring","all",[("ps_bulan","Excel PS bulanan BIMA + KPRO dan pivot teknisi","BULAN [TAHUN]")])
