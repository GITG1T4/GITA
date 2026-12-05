import unittest
import bot

class DedicatedRouteTests(unittest.TestCase):
 def test_only_kkp_pps(self):
  for order in [{'sto2':'KKP'},{'sto2':' pps '},{'workzone':'PPS'},{'sto':'KKP'}]:
   self.assertEqual(bot.dedicated_work_order_group(order),'-1003910570674')
  for sto in ['PLK','MTW','KRI','KKP,PPS','']:
   self.assertEqual(bot.dedicated_work_order_group({'sto2':sto}),'')
