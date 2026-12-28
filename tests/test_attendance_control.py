import unittest
from datetime import datetime, date
from unittest.mock import patch
from unittest.mock import AsyncMock
from types import SimpleNamespace

import attendance_control as ac


class AttendanceControlTests(unittest.TestCase):
    def test_reminder_includes_all_jobs_scheduled_today(self):
        base = dict(schedule='M', present=False, attendance='Belum terverifikasi',
                    activity_present=False, evidence_time=None, sppd='—', reason='')
        rows = [dict(base, real_job=job, username=name, name=name)
                for job, name in [('PROVISIONING', 'prov'), ('ASSURANCE', 'assur'), ('HELPDESK', 'help')]]
        rows.append(dict(base, schedule='L', real_job='ASSURANCE', username='libur', name='libur'))
        with patch.object(ac, 'overview', return_value={'rows': rows, 'activity': 'Briefing'}), patch.object(ac, '_rows') as queue:
            ac.queue_report(datetime(2026, 10, 9, 7, tzinfo=ac.TZ))
        message = ''.join(call.args[1][-1] for call in queue.call_args_list)
        self.assertIn('Terjadwal masuk: 3 teknisi', message)
        for name in ['prov', 'assur', 'help']:
            self.assertIn('@' + name, message)
        self.assertNotIn('@libur', message)

    def project(self, schedules=None, tactical=None, proof=None, checkins=None, trips=None, hour=14):
        tech = [{"id":1,"nik":"001","full_name":"TEST","job_id_real":"PROVISIONING"}]
        return ac.assemble(date(2026,10,3),tech,schedules or [{"schedule_date":date(2026,10,3),"nik":"001","status":"M"}],tactical or [],proof or [],checkins or [],trips or [],datetime(2026,10,3,hour,tzinfo=ac.TZ))[0]

    def test_plan_and_sppd_never_mean_present(self):
        row=self.project(trips=[{"nik":"001","tanggal_mulai":"02/10/2026","tanggal_selesai":"04/10/2026","lokasi":"KKN"}])
        self.assertFalse(row['present'])
        self.assertEqual(row['attendance'],'Belum terverifikasi')
        self.assertIn('KKN',row['sppd'])
        self.assertEqual(ac.totals([row])['required'],1)

    def test_a_requires_afternoon_tactical_confirmation(self):
        source={"nik":"001","status_date":date(2026,10,3),"is_present":False,"last_sync_at":datetime(2026,10,3,12,tzinfo=ac.TZ)}
        self.assertNotIn('A —',self.project(tactical=[source])['attendance'])
        source['last_sync_at']=datetime(2026,10,3,13,46,tzinfo=ac.TZ)
        self.assertIn('A —',self.project(tactical=[source])['attendance'])
        source['attendance_code']='S'
        self.assertNotIn('A —',self.project(tactical=[source])['attendance'])

    def test_evidence_does_not_register_presence_and_late_is_independent(self):
        row=self.project(proof=[{"technician_id":1,"validation_status":"VALID","submitted_at":datetime(2026,10,3,9,18,tzinfo=ac.TZ)}])
        self.assertEqual(row['evidence_late'],18)
        self.assertFalse(row['activity_present'])

    def test_two_percentages_and_libur_exclusion(self):
        rows=[dict(self.project(),present=True) for _ in range(18)]+[self.project() for _ in range(2)]+[dict(self.project(),schedule='L') for _ in range(4)]
        result=ac.totals(rows)
        self.assertEqual(result['percent_total'],75)
        self.assertEqual(result['percent_schedule'],90)

    @patch('attendance_control._rows',return_value=[{'status':'M'}])
    def test_activity_closes_at_eight_but_reason_is_allowed(self,mock):
        ac.record_activity(1,datetime(2026,10,3,7,59,tzinfo=ac.TZ))
        with self.assertRaises(ValueError):
            ac.record_activity(1,datetime(2026,10,3,8,tzinfo=ac.TZ))
        ac.record_activity(1,datetime(2026,10,3,9,tzinfo=ac.TZ),'SPPD perjalanan')

    def test_month_matrix_starts_blank_and_filters_master_fields(self):
        techs=[{'id':1,'nik':'001','full_name':'SATU','service_area':'SA PALANGKARAYA','sto':'PLK/PYM','job_id_real':'PROVISIONING'},
               {'id':2,'nik':'002','full_name':'DUA','service_area':'SA MUARA TEWEH','sto':'MTW','job_id_real':'B2C'}]
        result=ac.build_month_matrix(date(2026,10,1),techs,[],[],[],[],[],sa='SA PALANGKARAYA',job='PROVISIONING',sto='PYM')
        self.assertEqual(result['technician_count'],1)
        self.assertEqual(len(result['rows'][0]['cells']),31)
        self.assertEqual(result['empty'],31)
        self.assertEqual(result['counts']['M'],0)
        self.assertTrue(all(c['code']=='' for c in result['rows'][0]['cells']))
        self.assertEqual(result['rows'][0]['nik'],'001')

    def test_month_matrix_counts_each_status_and_uses_actual_presence(self):
        techs=[{'id':1,'nik':'001','full_name':'SATU','job_id_real':'PROVISIONING'}]
        planned=[{'nik':'001','schedule_date':date(2026,10,1),'status':'M'},
                 {'nik':'001','schedule_date':date(2026,10,2),'status':'L'}]
        actual=[{'nik':'001','status_date':date(2026,10,1),'is_present':True}]
        result=ac.build_month_matrix(date(2026,10,1),techs,planned,actual,[],[],[],now=datetime(2026,10,3,tzinfo=ac.TZ))
        self.assertEqual(result['counts']['M'],1)
        self.assertEqual(result['counts']['L'],1)
        self.assertEqual(result['empty'],29)
        self.assertEqual(result['daily'][0]['counts']['M'],1)
        self.assertEqual(result['daily'][0]['stats']['percent_schedule'],100)
        self.assertIsNone(result['daily'][1]['stats']['percent_total'])

    def test_month_matrix_leap_year(self):
        result=ac.build_month_matrix(date(2028,2,1),[],[],[],[],[],[])
        self.assertEqual(len(result['days']),29)

    def test_search_comparison_and_activity_filters_share_reference_day(self):
        techs=[{'id':1,'nik':'001','full_name':'AHMAD TEST'}, {'id':2,'nik':'002','full_name':'BUDI TEST'}]
        planned=[{'nik':'001','schedule_date':date(2026,10,3),'status':'M'}, {'nik':'002','schedule_date':date(2026,10,3),'status':'L'}]
        actual=[{'nik':'001','status_date':date(2026,10,3),'is_present':True}, {'nik':'002','status_date':date(2026,10,3),'is_present':True}]
        checked=[{'technician_id':1,'activity_date':date(2026,10,3),'checked_in_at':datetime(2026,10,3,7,tzinfo=ac.TZ)}]
        args=(date(2026,10,1),techs,planned,actual,[],checked,[])
        matching=ac.build_month_matrix(*args,compare_day=3,comparison='MATCH',activity='PRESENT',search='ahmad',now=datetime(2026,10,3,10,tzinfo=ac.TZ))
        self.assertEqual([r['nik'] for r in matching['rows']],['001'])
        mismatch=ac.build_month_matrix(*args,compare_day=3,comparison='MISMATCH',search='002',now=datetime(2026,10,3,10,tzinfo=ac.TZ))
        self.assertEqual([r['nik'] for r in mismatch['rows']],['002'])
        self.assertEqual(mismatch['daily'][2]['counts']['L'],1)

    def test_missing_actual_and_future_are_never_mismatch(self):
        techs=[{'id':1,'nik':'001','full_name':'TEST'}]
        planned=[{'nik':'001','schedule_date':date(2026,10,3),'status':'M'}]
        args=(date(2026,10,1),techs,planned,[],[],[],[])
        result=ac.build_month_matrix(*args,compare_day=3,comparison='MISMATCH',now=datetime(2026,10,3,10,tzinfo=ac.TZ))
        self.assertEqual(result['technician_count'],0)
        result=ac.build_month_matrix(*args,compare_day=3,comparison='UNVERIFIED',now=datetime(2026,10,3,10,tzinfo=ac.TZ))
        self.assertEqual(result['technician_count'],1)
        result=ac.build_month_matrix(*args,compare_day=3,comparison='FUTURE',now=datetime(2026,10,2,10,tzinfo=ac.TZ))
        self.assertEqual(result['technician_count'],1)

    def test_activity_absence_starts_after_eight_and_leave_has_no_obligation(self):
        row=self.project(hour=7)
        self.assertEqual(row['activity_status'],'PENDING')
        row=self.project(hour=8)
        self.assertEqual(row['activity_status'],'ABSENT')
        row=self.project(schedules=[{'nik':'001','schedule_date':date(2026,10,3),'status':'L'}])
        self.assertEqual(row['activity_status'],'NOT_REQUIRED')
        row=self.project(schedules=[{'nik':'001','schedule_date':date(2026,10,3),'status':'L'}],checkins=[{'technician_id':1,'checked_in_at':datetime(2026,10,3,7,tzinfo=ac.TZ)}])
        self.assertEqual(row['activity_status'],'PRESENT')

    def test_replacement_mandatory_before_database_write(self):
        with self.assertRaises(ValueError):
            ac.update_schedule(1,'2026-10-03','I','alasan','operator')

    def test_monthly_unknown_status_never_becomes_false_absence(self):
        result=ac.merge_tactical([], [{'status_date':date(2026,10,3),'nik':'001','normalized_status':''}])
        self.assertEqual(result,[])
        self.assertIsNone(ac.totals([self.project()])['percent_total'])


class NotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_delivery_escapes_text_and_supports_id_mentions(self):
        import bot
        context=SimpleNamespace(bot_data={},bot=SimpleNamespace(send_message=AsyncMock()))
        item={'id':9,'chat_id':ac.BEST_CHAT,'thread_id':193,'message':'A & B (tg://user?id=12345)'}
        with patch('attendance_control.pending_notifications',return_value=[item]),patch('attendance_control.mark_sent') as mark:
            await bot.deliver_attendance_notifications(context)
            sent=context.bot.send_message.call_args.kwargs
            self.assertIn('A &amp; B',sent['text'])
            self.assertIn('<a href="tg://user?id=12345">',sent['text'])
            self.assertEqual(sent['message_thread_id'],193)
            mark.assert_called_once_with(9)

    async def test_rejected_message_waits_an_hour_without_blocking_others(self):
        import bot
        from telegram.error import Forbidden
        clock=[1000.0]
        rejected,healthy=[dict(id=i,chat_id=str(i),thread_id=None,message='x') for i in (1,2)]
        async def send(**kwargs):
            if kwargs['chat_id']=='1' and clock[0]<5000:
                raise Forbidden("bot can't initiate conversation with a user")
        context=SimpleNamespace(bot_data={},bot=SimpleNamespace(send_message=AsyncMock(side_effect=send)))
        sent_to=lambda: [call.kwargs['chat_id'] for call in context.bot.send_message.call_args_list]
        with patch('attendance_control.pending_notifications',side_effect=[[rejected,healthy],[rejected],[rejected]]),patch('attendance_control.mark_sent') as mark,patch.object(bot.time,'monotonic',side_effect=lambda: clock[0]):
            await bot._deliver_attendance_notifications(context)
            self.assertEqual(sent_to(),['1','2'])
            mark.assert_called_once_with(2)
            clock[0]+=30
            await bot._deliver_attendance_notifications(context)
            self.assertEqual(sent_to(),['1','2'])
            clock[0]=5000.0
            await bot._deliver_attendance_notifications(context)
            self.assertEqual(sent_to(),['1','2','1'])
            self.assertEqual(mark.call_args.args,(1,))

    async def test_temporary_failure_is_retried_on_next_round(self):
        import bot
        from telegram.error import TimedOut
        item=dict(id=3,chat_id='3',thread_id=None,message='x')
        context=SimpleNamespace(bot_data={},bot=SimpleNamespace(send_message=AsyncMock(side_effect=[TimedOut(),None])))
        with patch('attendance_control.pending_notifications',return_value=[item]),patch('attendance_control.mark_sent') as mark:
            await bot._deliver_attendance_notifications(context)
            mark.assert_not_called()
            await bot._deliver_attendance_notifications(context)
            mark.assert_called_once_with(3)

    def test_pending_query_stops_after_three_days(self):
        with patch.object(ac,'_rows',return_value=[]) as rows:
            ac.pending_notifications()
        self.assertIn("interval '3 days'",rows.call_args.args[0])


if __name__=='__main__':
    unittest.main()

class CompactRecapTests(unittest.TestCase):
 def test_completed_names_remain_in_single_list(self):
  import attendance_control as a
  from unittest.mock import patch
  from datetime import datetime
  row=dict(schedule='M',present=True,activity_present=True,evidence_time=True,username='tester',name='Test',reason='',sppd='\u2014',attendance='M')
  summary=dict(activity=1,percent_schedule=100.0,verified=True)
  with patch.object(a,'overview',return_value={'rows':[row],'activity':'Briefing'}),patch.object(a,'totals',return_value=summary),patch.object(a,'_rows') as queue:
   a.queue_report(datetime(2026,10,20,14,tzinfo=a.TZ))
  text=''.join(call.args[1][-1] for call in queue.call_args_list if 'attendance_notifications' in call.args[0])
  self.assertIn('@tester \U0001f4f7 \u2705',text)
  self.assertEqual(text.count('@tester'),1)
  self.assertNotIn('Status kegiatan',text)
  self.assertIn('Silakan update melalui /kegiatan.',text)
