import unittest
import sys
from types import SimpleNamespace
from datetime import datetime
from unittest.mock import Mock,AsyncMock,patch
import hourly_order_report as r

NOW=datetime(2026,11,3,6,tzinfo=r.TZ)
def order(id='AO1',**kw):
    result=dict(canonical_order_id=id,order_prefix='AO',final_status='STARTWORK',transaction_type='NEW SALES',product='INDIHOME',order_category='AO — INDIHOME CREATE',crm_order_type='CREATE',sto='PLK',re_at=datetime(2026,11,1,23,tzinfo=r.TZ),assignment_id=1,main_technician_name='Ripani',partner_technician_name=None,technician_status=None,technician_update_at=None)
    result.update(kw);return result

class ReportTests(unittest.TestCase):
    def test_web_saldo_flag_scope_excludes_unflagged_and_unknown(self):
        rows=[order('A'),order('M',order_prefix='MO',order_category='MO — INDIHOME MODIFY'),
              order('P',order_prefix='PDA',order_category='PDA — INDIHOME MIGRATE'),
              order('S',order_prefix='SC',order_category='SC — INDIBIZ'),
              order('UNFLAGGED',order_prefix='',order_category=''),order('OTHER',order_prefix='OTHER')]
        reports=r.build_reports(rows,NOW)
        self.assertEqual({p['kind']:p['total'] for p in reports},{'AO':1,'NON-AO':3})
        self.assertNotIn('UNFLAGGED',''.join(p['text'] for p in reports))
        self.assertNotIn('• OTHER',''.join(p['text'] for p in reports))
    def test_exact_ao_filter_and_complement(self):
        rows=[order('AO'),order('MO',order_category='MO — MODIFY',crm_order_type='MODIFY'),order('ORBIT',product='ORBIT'),order('PS',final_status='COMPWORK')]
        reports=r.build_reports(rows,NOW)
        self.assertEqual([(x['kind'],x['total']) for x in reports],[('AO',1),('NON-AO',2)])
        self.assertNotIn('<code>PS</code>',''.join(p['text'] for p in reports))

    def test_assigned_no_technician_update(self):
        row=order(technician_status='ACCEPTED',main_technician_username='ripani_test')
        self.assertIn('@ripani_test | Teknisi belum Update',r.line(row,NOW))

    def test_web_progress_without_telegram_event_or_timestamp_is_shown(self):
        row=order(technician_status='PROGRESS',technician_update_at=None,technician_note='OTW sepang')
        text=r.build_reports([row],NOW)[0]['text']
        self.assertIn('🔵 PROGRESS',text)
        self.assertIn('Ket.   : OTW sepang',text)
        self.assertNotIn('Teknisi belum Update',text)

    def test_web_ahr_and_blocked_without_telegram_timestamp(self):
        for status in ('AHR_DONE','BLOCKED'):
            text=r.build_reports([order(technician_status=status,technician_note='Catatan web')],NOW)[0]['text']
            self.assertIn(status,text)
            self.assertIn('Ket.   : Catatan web',text)

    def test_automatic_acceptance_timestamp_does_not_claim_technician_update(self):
        text=r.build_reports([order(technician_status='ACCEPTED',technician_update_at=NOW)],NOW)[0]['text']
        self.assertIn('Teknisi belum Update',text)

    def test_current_technician_update_with_note(self):
        row=order(technician_status='BLOCKED',technician_update_at=NOW,technician_note='Material\nkurang')
        self.assertIn('BLOCKED — Material kurang',r.line(row,NOW))

    def test_unassigned_does_not_show_old_technician(self):
        self.assertIn('| Belum di-assign | Belum di-assign',r.line(order(assignment_id=None),NOW))

    def test_partner_and_calendar_age(self):
        self.assertIn('| 2 hari | @ripani_test / @soni_test |',r.line(order(main_technician_username='ripani_test',partner_technician_name='Soni',partner_technician_username='soni_test'),NOW))

    def test_id_mention_fallback_and_html_escape(self):
        row=order(main_technician_name='A & B',main_technician_user_id='12345',technician_status='BLOCKED',technician_update_at=NOW,technician_note='<kendala> & material')
        text=r.line(row,NOW)
        self.assertIn('<a href="tg://user?id=12345">A &amp; B</a>',text)
        self.assertIn('&lt;kendala&gt; &amp; material',text)

    def test_invalid_or_group_identity_never_becomes_mention(self):
        text=r.line(order(main_technician_username='<b>bad</b>',main_technician_user_id='-100123'),NOW)
        self.assertIn('Telegram belum terdaftar',text)
        self.assertNotIn('tg://',text)
        self.assertNotIn('<b>',text)

    def test_same_main_partner_is_only_tagged_once(self):
        text=r.line(order(main_technician_username='same_user',partner_technician_username='same_user',partner_technician_name='Same'),NOW)
        self.assertEqual(text.count('@same_user'),1)

    def test_timezone_and_future_age(self):
        self.assertEqual(r.age('2026-11-02T18:30:00Z',NOW),0)
        self.assertIsNone(r.age('2026-11-04',NOW))

    def test_deduplicate_case_and_empty_reports(self):
        reports=r.build_reports([order('aOi123'),order('AOI123')],NOW)
        self.assertEqual(reports[0]['total'],1)
        self.assertIn('Tidak ada WO STARTWORK',reports[1]['text'])

    def test_oldest_first_per_sto(self):
        text=r.build_reports([order('NEW',re_at=NOW),order('OLD',re_at='2026-10-01')],NOW)[0]['text']
        self.assertLess(text.index('OLD'),text.index('NEW'))

    def test_only_order_ids_are_monospace_mentions_stay_outside(self):
        text=r.build_reports([order('AO<&>',main_technician_username='ripani_test',technician_update_at=NOW,technician_status='BLOCKED',technician_note='Material <belum ada>')],NOW)[0]['text']
        self.assertIn('<pre>AO&lt;&amp;&gt;',text)
        self.assertIn('👷 @ripani_test',text)
        self.assertNotIn('<code>@ripani_test',text)
        self.assertIn('Ket.   : Material &lt;belum ada&gt;',text)
        self.assertIn('<pre>',text)

    def test_same_team_orders_have_no_blank_line_and_footer_total(self):
        rows=[order('FIRST',main_technician_id=7,re_at='2026-10-01'),order('SECOND',main_technician_id=7)]
        text=r.build_reports(rows,NOW)[0]['text']
        self.assertIn('SECOND\nUmur',text)
        self.assertNotIn('Teknisi belum Update\n\n└',text)
        self.assertTrue(text.endswith('Total: 2 WO'))

    def test_safe_chunking_no_dropped_orders(self):
        rows=[order(str(i),main_technician_name='Teknisi '*20,technician_update_at=NOW,technician_status='BLOCKED',technician_note='Kendala '*40) for i in range(150)]
        parts=r.build_reports(rows,NOW)
        self.assertTrue(all(r.units(p['text'])<=3800 for p in parts))
        self.assertEqual(sum(p['text'].count('Umur   :') for p in parts),150)
        self.assertTrue(all('📍 STO PLK' in p['text'] for p in parts if p['kind']=='AO'))

    def test_technician_header_once_and_separate_note(self):
        rows=[order('OLD',main_technician_id=7,main_technician_username='ripani_test',re_at='2026-10-01',technician_update_at=NOW,technician_status='BLOCKED',technician_note='Material kurang'),
              order('NEW',main_technician_id=7,main_technician_username='ripani_test',re_at=NOW)]
        text=r.build_reports(rows,NOW)[0]['text']
        self.assertEqual(text.count('@ripani_test'),1)
        self.assertIn('👷 @ripani_test · 2 WO',text)
        self.assertIn('Ket.   : Material kurang',text)
        self.assertIn('⏸ Teknisi belum Update',text)

    def test_partner_changes_create_separate_team_headers(self):
        rows=[order('A',main_technician_id=7,partner_technician_id=8,partner_technician_username='partner_a'),
              order('B',main_technician_id=7,partner_technician_id=9,partner_technician_username='partner_b')]
        text=r.build_reports(rows,NOW)[0]['text']
        self.assertEqual(text.count('👷 '),2)
        self.assertIn('@partner_a',text);self.assertIn('@partner_b',text)

    def test_unassigned_section_comes_last_without_repeated_status(self):
        text=r.build_reports([order('U',assignment_id=None),order('A',main_technician_username='ripani_test')],NOW)[0]['text']
        self.assertGreater(text.index('⚪ BELUM DI-ASSIGN'),text.index('👷 @ripani_test'))
        self.assertNotIn('Belum di-assign |',text)

    def test_each_continuation_repeats_sto_and_team(self):
        rows=[order(str(i),main_technician_id=7,main_technician_username='ripani_test',technician_update_at=NOW,technician_status='BLOCKED',technician_note='Kendala '*40) for i in range(80)]
        pages=[p for p in r.build_reports(rows,NOW) if p['kind']=='AO']
        self.assertGreater(len(pages),1)
        for p in pages:
            self.assertIn('📍 STO PLK',p['text']);self.assertIn('👷 @ripani_test · 80 WO',p['text'])

    def test_timestamp_assignment_and_missing_update(self):
        row=order(assigned_at=NOW.replace(hour=5,minute=15),technician_update_at=NOW,technician_status='ACCEPTED')
        text=r.build_reports([row],NOW)[0]['text']
        self.assertIn('Assign : 05:15 WIB · 45 menit lalu',text)
        self.assertNotIn('Update :',text)
        row.update(technician_status='PROGRESS',technician_update_at=None)
        self.assertIn('Update : Belum tersedia',r.build_reports([row],NOW)[0]['text'])

    def test_non_ao_same_team_one_block_with_types(self):
        rows=[order('MO_TEST',order_prefix='MO',order_category='MO - MODIFY',main_technician_id=7),order('PDA_TEST',order_prefix='PDA',order_category='PDA - MIGRATE',main_technician_id=7)]
        text=[p['text'] for p in r.build_reports(rows,NOW) if p['kind']=='NON-AO'][0]
        self.assertEqual(text.count('<pre>'),1)
        self.assertIn('Jenis  : MO - MODIFY',text)
        self.assertIn('Jenis  : PDA - MIGRATE',text)

    def test_all_17_hours_and_timezone(self):
        app=Mock();r.register_jobs(app,Mock(),r.TZ)
        calls=app.job_queue.run_daily.call_args_list
        self.assertEqual([c.kwargs['time'].hour for c in calls],list(range(6,23)))
        self.assertTrue(all(c.kwargs['time'].tzinfo==r.TZ for c in calls))

class SendTests(unittest.IsolatedAsyncioTestCase):
    async def test_additional_report_goes_only_to_best_info_topic(self):
        fake=SimpleNamespace(postgres_store=Mock(),logger=Mock())
        modules={'bot_menu':SimpleNamespace(api_module=lambda:fake),
                 'attendance_control':SimpleNamespace(BEST_CHAT='-1003936924358',BEST_THREAD=193)}
        with patch.dict(sys.modules,modules),patch.object(r,'send',new=AsyncMock(return_value={'orders':2,'sent':2})) as send:
            context=SimpleNamespace(bot=Mock())
            await r.scheduled(context)
        self.assertEqual(send.call_args.args[2],['-1003936924358'])
        self.assertEqual(send.call_args.kwargs['thread_id'],193)

    async def test_claim_skip_never_sends(self):
        client=Mock(send_message=AsyncMock())
        with patch.object(r,'load_rows',return_value=[order()]),patch.object(r,'claim',return_value=False):
            result=await r.send(client,Mock(),['group'],now=NOW)
        self.assertEqual(result['sent'],0);client.send_message.assert_not_called()

    async def test_two_reports_same_target_topic_mentions_enabled(self):
        client=Mock(send_message=AsyncMock(return_value=Mock(message_id=10)))
        with patch.object(r,'load_rows',return_value=[order()]),patch.object(r,'claim',return_value=True),patch.object(r,'progress'),patch.object(r.asyncio,'sleep',new=AsyncMock()):
            result=await r.send(client,Mock(),['group','group'],now=NOW,thread_id=193)
        self.assertEqual(result['sent'],2)
        self.assertTrue(all(c.kwargs['parse_mode']=='HTML' and c.kwargs['message_thread_id']==193 for c in client.send_message.call_args_list))

    async def test_outside_hours_no_query(self):
        with patch.object(r,'load_rows') as load:
            result=await r.send(Mock(),Mock(),['group'],now=NOW.replace(hour=23))
        load.assert_not_called();self.assertTrue(result['skipped_outside_hours'])

if __name__=='__main__':unittest.main()
