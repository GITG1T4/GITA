import unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from unittest.mock import Mock,MagicMock,AsyncMock,patch

import technician_location as loc

NOW=datetime(2026,11,2,13,tzinfo=timezone.utc)


def message(period=1800,age=0,edit=None,ident=1):
    return NS(date=NOW-timedelta(seconds=age),edit_date=edit,message_id=ident,
        location=NS(latitude=-2.2,longitude=113.92,horizontal_accuracy=12,live_period=period))


class LocationTests(unittest.TestCase):
    def store(self):
        s=MagicMock();s._schema_name.return_value='bot_sa'
        s.get_technician_by_telegram_identity.return_value=[{'id':7,'active':True,'nik':'123'}]
        cur=s._connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value=(1,)
        return s,cur

    def test_actual_live_period_and_edited_timestamp(self):
        start,observed,end=loc.timing(message(age=100,edit=NOW),NOW)
        self.assertEqual(end,NOW+timedelta(seconds=1700));self.assertEqual(observed,NOW)

    def test_indefinite_is_bounded(self):
        self.assertEqual(loc.timing(message(period=2147483647),NOW)[2],NOW+timedelta(hours=24))

    def test_duplicate_identity_rejected(self):
        s,cur=self.store();s.get_technician_by_telegram_identity.return_value*=2
        with self.assertRaises(ValueError):loc.receive(s,99,message(),NOW)
        cur.execute.assert_not_called()

    def test_forwarded_location_rejected(self):
        s,cur=self.store();m=message();m.forward_origin=NS()
        with self.assertRaises(ValueError):loc.receive(s,99,m,NOW)
        s.get_technician_by_telegram_identity.assert_not_called()

    def test_no_active_wo_rejected(self):
        s,cur=self.store();cur.fetchone.return_value=None
        with self.assertRaises(ValueError):loc.receive(s,99,message(),NOW)

    def test_static_pin_not_saved_as_live(self):
        s,cur=self.store();self.assertEqual(loc.receive(s,99,message(period=None),NOW),'static')
        self.assertEqual(cur.execute.call_count,1)

    def test_stop_only_deletes_matching_message(self):
        s,cur=self.store();self.assertEqual(loc.receive(s,99,message(period=None,edit=NOW,ident=10),NOW),'stopped')
        self.assertEqual(cur.execute.call_args.args[1],(7,'99',10))

    def test_old_initial_fix_not_saved(self):
        s,cur=self.store();self.assertEqual(loc.receive(s,99,message(age=181),NOW),'old')
        self.assertEqual(cur.execute.call_count,1)

    def test_invalid_coordinate_not_saved(self):
        s,cur=self.store();m=message();m.location.latitude=114
        with self.assertRaises(ValueError):loc.receive(s,99,m,NOW)
        self.assertEqual(cur.execute.call_count,1)

    def test_upsert_latest_only_has_event_order_guard(self):
        s,cur=self.store();self.assertEqual(loc.receive(s,99,message(edit=NOW),NOW),'live')
        statement,params=cur.execute.call_args_list[1].args
        self.assertIn('excluded.observed_at>current.observed_at',statement.as_string())
        self.assertEqual(params[:6],(7,'99',1,-2.2,113.92,12.0))

    def test_groups_never_prompt(self):
        s,cur=self.store();self.assertFalse(loc.reserve_prompt(s,1,'-100123'));cur.execute.assert_not_called()


class PromptTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_copy_and_help_button(self):
        bot=NS(send_message=AsyncMock());store=Mock()
        with patch.object(loc,'reserve_prompt',return_value=True):
            self.assertTrue(await loc.send_prompt(bot,store,{'id':1},'99'))
        args=bot.send_message.call_args.kwargs
        self.assertEqual(args['text'],'📋 Anda menerima WO baru\n📍 Bagikan lokasi live')
        self.assertEqual(args['reply_markup'].inline_keyboard[0][0].callback_data,'wo:location:help')

    async def test_dedup_or_fresh_live_skips_send(self):
        bot=NS(send_message=AsyncMock())
        with patch.object(loc,'reserve_prompt',return_value=False):
            self.assertFalse(await loc.send_prompt(bot,Mock(),{'id':1},'99'))
        bot.send_message.assert_not_called()

    async def test_prompt_failure_does_not_fail_assignment(self):
        bot=NS(send_message=AsyncMock(side_effect=RuntimeError('failed')))
        with patch.object(loc,'reserve_prompt',return_value=True):
            self.assertFalse(await loc.send_prompt(bot,MagicMock(),{'id':1},'99'))


if __name__=='__main__':unittest.main()
