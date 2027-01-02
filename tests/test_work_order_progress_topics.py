import unittest
from unittest.mock import patch,AsyncMock
from types import SimpleNamespace
import bot
from technician_progress_report import Delivery

class ProgressTopicTests(unittest.TestCase):
    def test_kri_kereng_pangi_separate_from_samba_manggu(self):
        for area in ('KRI', 'KERENG PANGI', ''):
            self.assertEqual(bot.route_work_order_topic({'sto2':'KRI','area':area})[0], bot.WORK_ORDER_TOPIC_KERENG_PANGI)
        for area in ('SAMBA', 'MANGGU', 'SAMBA MANGGU'):
            self.assertEqual(bot.route_work_order_topic({'sto2':'KRI','area':area})[0], bot.WORK_ORDER_TOPIC_SAMBA_MANGGU)
        self.assertEqual(bot.route_work_order_topic({'sto2':'KSO'})[0], bot.WORK_ORDER_TOPIC_KRI_KSO)

    def test_routes_by_order_sto_not_technician_sto(self):
        rows=[{'id':1,'sto2':'PLK','main_technician_nik':'same'}, {'id':2,'sto2':'KKN','main_technician_nik':'same'},
              {'id':3,'sto2':'KRI','area':'SAMBA MANGGU'}, {'id':4,'sto2':'KSO'}, {'id':5,'sto2':'UNKNOWN'}]
        topics,unrouted=bot.partition_work_order_progress_topics(rows)
        self.assertEqual([r['id'] for r in topics[bot.WORK_ORDER_TOPIC_PLK_PYM]],[1])
        self.assertEqual([r['id'] for r in topics[bot.WORK_ORDER_TOPIC_KKN]],[2])
        self.assertEqual([r['id'] for r in topics[bot.WORK_ORDER_TOPIC_SAMBA_MANGGU]],[3])
        self.assertEqual([r['id'] for r in topics[bot.WORK_ORDER_TOPIC_KRI_KSO]],[4])
        self.assertEqual([r['id'] for r in unrouted],[5])

class ScheduledProgressTopicTests(unittest.IsolatedAsyncioTestCase):
    async def test_sends_all_orders_to_general_group(self):
        rows=[{'id':1,'sto2':'PLK'},{'id':2,'sto2':'KKN'}]
        with patch.object(bot,'WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS',('-1003936924358',)),patch.object(bot,'WORK_ORDER_PROGRESS_REPORT_MESSAGE_THREAD_ID',1),patch.object(bot.postgres_store,'fetch_work_orders',return_value={'rows':rows}),patch.object(bot,'send_work_order_progress_report',new=AsyncMock(return_value=Delivery(2,2))) as send,patch.object(bot,'log_bot_usage',new=AsyncMock()):
            await bot.send_scheduled_work_order_progress_report(SimpleNamespace(bot='MOCK'))
            self.assertEqual(send.call_count,1)
            self.assertEqual(send.call_args.args[1],'-1003936924358')
            self.assertEqual(send.call_args.args[2],rows)
            self.assertEqual(send.call_args.kwargs['message_kwargs'],{})

if __name__=='__main__':unittest.main()
