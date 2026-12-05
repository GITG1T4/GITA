"""Role-scoped Telegram reassignment; old assignment history is retained."""
import asyncio
import time
from html import escape
from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup, ForceReply
from telegram.ext import CallbackQueryHandler, ConversationHandler, MessageHandler, CommandHandler, filters
KEY='wo_reassign_pending'
STATE='wo_reassign_picker'

def allowed(api, update):
    if not update.effective_user: return False
    ids={str(api.get_primary_owner_chat_id()),str(api.WORK_ORDER_DECKY_CHAT_ID)}
    ids.update(str(uid) for uid,label in api.build_work_order_admin_destinations() if label.strip().casefold()=='fachry')
    return str(update.effective_user.id) in ids

def create_handler(api):
    store=api.postgres_store
    async def validate(update,context):
        if not allowed(api,update):
            if update.callback_query: await update.callback_query.answer('Hanya owner, Fachry, dan Decky.',show_alert=True)
            else: await update.message.reply_text('⛔ Hanya owner, Fachry, dan Decky.')
            return None
        pending=context.user_data.get(KEY)
        if not pending or pending['expires']<time.monotonic():
            context.user_data.pop(KEY,None)
            if update.callback_query: await update.callback_query.answer('Sesi berakhir. Klik Reassign lagi.',show_alert=True)
            return None
        if update.effective_chat.id != pending['chat_id']: return None
        return pending

    async def show(update,context,term='',page=0,edit=False):
        pending=context.user_data[KEY]
        techs=await asyncio.to_thread(store.fetch_active_technicians)
        query=term.strip().casefold()
        techs=[t for t in techs if (str(t['id'])!=str(pending.get('main')) if pending['phase']=='partner' else True) and (not query or query in (str(t.get('full_name') or '')+' '+str(t.get('nik') or '')).casefold())]
        techs.sort(key=lambda t:(str(t.get('full_name') or '').casefold(),str(t.get('nik') or '')))
        pages=max(1,(len(techs)+11)//12);page=max(0,min(int(page),pages-1))
        visible=techs[page*12:(page+1)*12]
        pending.update(query=term,page=page,choices=[int(t['id']) for t in visible])
        rows=[[Button(str(t.get('full_name') or t['id'])+' · '+str(t.get('nik') or '-'),callback_data='wo:rapick:'+str(t['id']))] for t in visible]
        if pending['phase']=='partner':rows.insert(0,[Button('Solo / tanpa pendamping',callback_data='wo:rapick:0')])
        navigation=[]
        if page>0:navigation.append(Button('◀ Sebelumnya',callback_data='wo:rapage:'+str(page-1)))
        navigation.append(Button(str(page+1)+' / '+str(pages),callback_data='wo:ranop'))
        if page+1<pages:navigation.append(Button('Berikutnya ▶',callback_data='wo:rapage:'+str(page+1)))
        rows.append(navigation)
        rows.append([Button('🔎 Cari Teknisi',callback_data='wo:rasearch')])
        if query:rows.append([Button('Tampilkan semua teknisi',callback_data='wo:raall')])
        rows.append([Button('Batal',callback_data='wo:racancel')])
        text='🔄 REASSIGN · '+pending['order']+'\nPilih '+('teknisi utama' if pending['phase']=='main' else 'pendamping')+'.\n'+str(len(techs))+' teknisi · Halaman '+str(page+1)+'/'+str(pages)
        if query:text+='\nPencarian: '+term
        if not visible:text+='\nTidak ada teknisi yang cocok. Coba nama atau NIK lain.'
        text+='\nGunakan Cari Teknisi untuk mencari seluruh teknisi aktif.'
        msg=update.callback_query.message if update.callback_query else update.message
        if edit:await msg.edit_text(text,reply_markup=Markup(rows))
        else:await msg.reply_text(text,reply_markup=Markup(rows))
        return STATE

    async def navigate(update,context):
        pending=await validate(update,context)
        if not pending:return ConversationHandler.END
        if pending['phase'] not in {'main','partner'}:
            await update.callback_query.answer('Gunakan konfirmasi atau Batal.',show_alert=True);return STATE
        await update.callback_query.answer()
        data=update.callback_query.data
        if data=='wo:ranop':return STATE
        if data=='wo:raall':return await show(update,context,edit=True)
        return await show(update,context,pending.get('query',''),int(data.rsplit(':',1)[1]),edit=True)

    async def search_prompt(update,context):
        pending=await validate(update,context)
        if not pending:return ConversationHandler.END
        if pending['phase'] not in {'main','partner'}:
            await update.callback_query.answer('Gunakan konfirmasi atau Batal.',show_alert=True);return STATE
        await update.callback_query.answer()
        username=getattr(update.effective_user,'username',None)
        recipient='@'+escape(username) if username else '<a href="tg://user?id='+str(update.effective_user.id)+'">Admin</a>'
        await update.callback_query.message.reply_text('🔎 '+recipient+', balas pesan ini dengan nama atau NIK teknisi. Pencarian mencakup seluruh teknisi aktif, bukan hanya halaman ini.',parse_mode='HTML',reply_markup=ForceReply(selective=True,input_field_placeholder='Nama atau NIK teknisi'))
        return STATE

    async def start(update,context):
        if not allowed(api,update):
            await update.callback_query.answer('Hanya owner, Fachry, dan Decky.',show_alert=True);return ConversationHandler.END
        assignment=await asyncio.to_thread(store.get_work_order_assignment,int(update.callback_query.data.rsplit(':',1)[1]))
        # Group messages can outlive a reassignment from Telegram or the web.
        # Resolve only the latest active team of the very same work order.
        if assignment and not assignment.get('active') and assignment.get('work_order_id'):
            order=await asyncio.to_thread(store.get_work_order_detail,int(assignment['work_order_id']))
            latest_id=order.get('latest_assignment_id') if isinstance(order,dict) else None
            latest=await asyncio.to_thread(store.get_work_order_assignment,int(latest_id)) if latest_id else None
            if latest and latest.get('active') and int(latest['work_order_id'])==int(assignment['work_order_id']):
                assignment=latest
        if not assignment or not assignment.get('active'):
            await update.callback_query.answer('Assignment sudah berubah/tidak aktif. Gunakan pesan terbaru.',show_alert=True);return ConversationHandler.END
        if str(assignment.get('kpro_status') or '').upper() in {'COMPWORK','CANCLWORK','WORKFAIL'}:
            await update.callback_query.answer('Order sudah berstatus final dan tidak dapat direassign.',show_alert=True);return ConversationHandler.END
        await update.callback_query.answer()
        context.user_data[KEY]={'assignment_id':int(assignment['id']),'work_order_id':int(assignment['work_order_id']),'order':str(assignment.get('order_code') or assignment.get('wonum') or assignment['work_order_id']),'old':assignment,'phase':'main','expires':time.monotonic()+600,'chat_id':update.effective_chat.id}
        return await show(update,context)

    async def search(update,context):
        pending=await validate(update,context)
        if not pending:return ConversationHandler.END
        if pending['phase']=='confirm':
            await update.message.reply_text('Gunakan tombol konfirmasi atau Batal.');return STATE
        return await show(update,context,update.message.text)

    async def pick(update,context):
        pending=await validate(update,context)
        if not pending:return ConversationHandler.END
        value=int(update.callback_query.data.rsplit(':',1)[1])
        if pending['phase'] not in {'main','partner'} or (value not in pending.get('choices',[]) and not (pending['phase']=='partner' and value==0)):
            await update.callback_query.answer('Pilihan tidak valid.',show_alert=True);return STATE
        await update.callback_query.answer()
        if pending['phase']=='main':
            pending['main']=value;pending['phase']='partner';return await show(update,context)
        pending['partner']=value;pending['phase']='confirm'
        main=await asyncio.to_thread(store.get_technician_by_id,pending['main'])
        partner=await asyncio.to_thread(store.get_technician_by_id,value) if value else None
        await update.callback_query.message.reply_text('Konfirmasi reassign '+pending['order']+'\nTim lama: '+str(pending['old'].get('main_technician_name') or '-')+'\nTeknisi utama baru: '+str(main.get('full_name') if main else '-')+'\nPendamping: '+str(partner.get('full_name') if partner else 'Solo'),reply_markup=Markup([[Button('✅ Simpan Reassign',callback_data='wo:raconfirm'),Button('Batal',callback_data='wo:racancel')]]))
        return STATE

    async def confirm(update,context):
        pending=await validate(update,context)
        if not pending:return ConversationHandler.END
        if pending['phase']!='confirm':
            await update.callback_query.answer('Pilihan belum lengkap.',show_alert=True);return STATE
        await update.callback_query.answer('Menyimpan reassign…')
        pending['phase']='saving'
        try:
            assignment=await asyncio.to_thread(store.create_work_order_assignment,pending['work_order_id'],main_technician_id=pending['main'],partner_technician_id=pending['partner'] or None,assigned_by='TELEGRAM:'+str(update.effective_user.id),priority=pending['old'].get('priority') or 'NORMAL',target_date=pending['old'].get('target_date'),note='Reassign via Telegram dari assignment '+str(pending['assignment_id']),expected_assignment_id=pending['assignment_id'])
        except Exception as exc:
            context.user_data.pop(KEY,None)
            await update.callback_query.message.reply_text('❌ Reassign tidak tersimpan: '+str(exc));return ConversationHandler.END
        context.user_data.pop(KEY,None)
        notification_ids=assignment.get('notification_ids') or []
        assignment=await asyncio.to_thread(store.get_work_order_assignment,int(assignment['id']))
        for notification_id in notification_ids:
            try: await api.update_new_order_admin_messages(context.bot,int(notification_id))
            except Exception: api.logger.exception('Pesan admin reassign gagal diperbarui')
        sent=set();errors=[]
        for field in ['main_technician_chat_id','partner_technician_chat_id']:
            uid=str(assignment.get(field) or '').strip()
            if not uid or uid in sent:continue
            try:
                sent_message = await context.bot.send_message(chat_id=uid,text=api.build_bot_assignment_message(assignment),parse_mode='HTML',reply_markup=api.build_bot_assignment_keyboard(int(assignment['id'])))
                from wo_live_messages import track_assignment_message
                await asyncio.to_thread(track_assignment_message, assignment, uid, sent_message.message_id)
                from technician_location import send_prompt as send_location_prompt
                await send_location_prompt(context.bot, store, assignment, uid)
                sent.add(uid)
            except Exception:errors.append(uid)
        for uid in {str(pending['old'].get(k) or '') for k in ['main_technician_chat_id','partner_technician_chat_id']} - sent - {''}:
            try:await context.bot.send_message(chat_id=uid,text='🔄 Order '+pending['order']+' telah direassign oleh admin. Tim baru: '+str(assignment.get('main_technician_name') or '-')+'. Gunakan assignment terbaru.')
            except Exception:errors.append(uid)
        if sent:await asyncio.to_thread(store.mark_work_order_assignment_sent,int(assignment['id']))
        await update.callback_query.message.reply_text('✅ Reassign tersimpan. Tim baru: '+str(assignment.get('main_technician_name') or '-')+'\nNotifikasi teknisi: '+str(len(sent))+(' · Sebagian notifikasi gagal; assignment tetap tersimpan.' if errors else ''),reply_markup=Markup([[Button('🔄 Reassign',callback_data='wo:reassign:'+str(assignment['id']))]]))
        return ConversationHandler.END

    async def cancel(update,context):
        if not allowed(api,update):return ConversationHandler.END
        context.user_data.pop(KEY,None)
        if update.callback_query:await update.callback_query.answer('Reassign dibatalkan.')
        else:await update.message.reply_text('Reassign dibatalkan.')
        return ConversationHandler.END

    return ConversationHandler(entry_points=[CallbackQueryHandler(start,pattern=r'^wo:reassign:\d+$')],states={STATE:[CallbackQueryHandler(pick,pattern=r'^wo:rapick:\d+$'),CallbackQueryHandler(confirm,pattern=r'^wo:raconfirm$'),CallbackQueryHandler(cancel,pattern=r'^wo:racancel$'),CallbackQueryHandler(navigate,pattern=r'^wo:(?:rapage:\d+|raall|ranop)$'),CallbackQueryHandler(search_prompt,pattern=r'^wo:rasearch$'),MessageHandler(filters.TEXT & ~filters.COMMAND,search)]},fallbacks=[CommandHandler('batal',cancel)],allow_reentry=True,name='work_order_reassign',persistent=False)
