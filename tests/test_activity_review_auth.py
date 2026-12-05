import unittest
from types import SimpleNamespace
from flask import Flask
from unittest.mock import patch
import technician_evaluation_web as web
class ReviewAuth(unittest.TestCase):
 def setUp(self):
  app=Flask(__name__);app.secret_key='test';web.register(app,SimpleNamespace(TOKEN='test',get_primary_owner_chat_id=lambda:'1'));self.client=app.test_client()
 def test_anonymous_review_denied(self):self.assertEqual(self.client.post('/api/ranking-teknisi/verifikasi-kegiatan',json={}).status_code,403)
 def test_signed_viewer_cannot_review(self):
  with patch.object(web,'validate_init_data',return_value=9),patch.object(web,'identity',return_value=('9','VIEWER')):
   self.assertEqual(self.client.post('/api/ranking-teknisi/verifikasi-kegiatan',json={},headers={'X-Telegram-Init-Data':'signed'}).status_code,403)
 def test_web_owner_same_origin_only(self):
  with self.client.session_transaction() as session:session['web_authenticated']=True;session['web_username']='owner-fixture'
  with patch.dict('os.environ',{'WEB_LOGIN_USERNAME':'owner-fixture'}),patch('activity_evaluation.save_review',return_value={'revision':1}) as save:
   self.assertEqual(self.client.post('/api/ranking-teknisi/verifikasi-kegiatan',json={},headers={'Origin':'https://outside.example'}).status_code,403);save.assert_not_called()
   self.assertEqual(self.client.post('/api/ranking-teknisi/verifikasi-kegiatan',json={},headers={'Origin':'http://localhost'}).status_code,200);self.assertEqual(save.call_args.args[1:],('WEB:owner-fixture','HSA'))
if __name__=='__main__':unittest.main()
