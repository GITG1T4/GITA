from gita.web import layout
import unittest,hashlib,hmac,json,io
from urllib.parse import urlencode
from unittest.mock import patch,MagicMock,AsyncMock
from datetime import datetime,timedelta
from types import SimpleNamespace
from flask import Flask
from PIL import Image
import kegiatan_app as k
import web_security

TOKEN='test-token-not-production'
def signed(uid=123,auth_date=1000):
 values={'auth_date':str(auth_date),'user':json.dumps({'id':uid,'first_name':'Test'})}
 secret=hmac.new(b'WebAppData',TOKEN.encode(),hashlib.sha256).digest()
 values['hash']=hmac.new(secret,'\n'.join(key+'='+values[key] for key in sorted(values)).encode(),hashlib.sha256).hexdigest()
 return urlencode(values)
def jpeg():
 out=io.BytesIO();Image.new('RGB',(100,100),(15,85,120)).save(out,'JPEG');return out.getvalue()

class InitDataTests(unittest.TestCase):
 def test_valid_signature(self):self.assertEqual(k.validate_init_data(signed(),TOKEN,1001),123)
 def test_tampered_user(self):
  with self.assertRaises(k.ActivityError):k.validate_init_data(signed().replace('123','999'),TOKEN,1001)
 def test_wrong_bot_token(self):
  with self.assertRaises(k.ActivityError):k.validate_init_data(signed(),'other-token',1001)
 def test_expired_and_future(self):
  for now in (2000,900):
   with self.assertRaises(k.ActivityError):k.validate_init_data(signed(),TOKEN,now)
 def test_duplicate_fields(self):
  with self.assertRaises(k.ActivityError):k.validate_init_data(signed()+'&auth_date=1000',TOKEN,1001)
 def test_invalid_user(self):
  with self.assertRaises(k.ActivityError):k.validate_init_data(signed(uid=True),TOKEN,1001)

class ReportTests(unittest.TestCase):
 def setUp(self):self.now=datetime(2026,10,20,7,30,tzinfo=k.TZ);self.issued=self.now-timedelta(seconds=20)
 def test_present_camera_photo(self):
  note,clean,digest,captured=k.validate_report('PRESENT',' test ',jpeg(),self.now.isoformat(),self.issued,self.now,True)
  self.assertEqual(note,'test');self.assertTrue(clean.startswith(b'\xff\xd8'));self.assertEqual(len(digest),64)
 def test_present_requires_photo(self):
  with self.assertRaises(k.ActivityError):k.validate_report('PRESENT','',None,'',self.issued,self.now,True)
 def test_absent_requires_reason(self):
  with self.assertRaises(k.ActivityError):k.validate_report('ABSENT',' ',None,'',self.issued,self.now,True)
 def test_absent_without_photo_allowed(self):
  result=k.validate_report('ABSENT','Sakit',None,'',self.issued,self.now,False);self.assertEqual(result[0],'Sakit');self.assertIsNone(result[1])
 def test_old_or_future_capture_rejected(self):
  for capture in [self.now-timedelta(days=1),self.now+timedelta(minutes=10)]:
   with self.assertRaises(k.ActivityError):k.validate_report('PRESENT','',jpeg(),capture.isoformat(),self.issued,self.now,True)
 def test_camera_challenge_capture_window(self):
  with self.assertRaises(k.ActivityError):k.validate_report('PRESENT','',jpeg(),self.now.isoformat(),self.now-timedelta(minutes=3),self.now,True)
 def test_invalid_image_rejected(self):
  with self.assertRaises(k.ActivityError):k.validate_report('PRESENT','',b'not-a-photo',self.now.isoformat(),self.issued,self.now,True)
 def test_present_after_cutoff_rejected_without_existing_presence(self):
  with self.assertRaises(k.ActivityError):k.validate_report('PRESENT','',jpeg(),self.now.isoformat(),self.issued,self.now,False)
 def test_numeric_identity_only(self):
  with patch.object(k.store,'get_technician_by_telegram_identity',return_value=[{'id':3,'active':True}]) as find:
   k.find_technician(123)
  find.assert_called_once_with('123','')
 def test_ambiguous_identity_rejected(self):
  with patch.object(k.store,'get_technician_by_telegram_identity',return_value=[{'active':True},{'active':True}]):
   with self.assertRaises(k.ActivityError):k.find_technician(123)

class RulesTests(unittest.TestCase):
 def test_automatic_calendar(self):
  self.assertEqual(k.attendance_control.activity_name('2026-10-21'),'Apel DOW')
  self.assertEqual(k.attendance_control.activity_name('2026-10-24'),'Zoom LMB')
  self.assertEqual(k.attendance_control.activity_name('2026-10-20'),'Briefing')
 def test_sunday_and_non_masuk_rejected(self):
  cur=MagicMock()
  with self.assertRaises(k.ActivityError):k.rule_context(cur,{'nik':'1'},datetime(2026,10,25,7,tzinfo=k.TZ))
  cur.fetchone.return_value=('L',)
  with self.assertRaises(k.ActivityError):k.rule_context(cur,{'nik':'1'},datetime(2026,10,20,7,tzinfo=k.TZ))
 def test_existing_checkin_can_upload_after_8(self):
  cur=MagicMock();cur.fetchone.side_effect=[('M',),(datetime(2026,10,20,7,50,tzinfo=k.TZ),None)]
  data=k.rule_context(cur,{'id':1,'nik':'1','full_name':'Test'},datetime(2026,10,20,9,10,tzinfo=k.TZ))
  self.assertTrue(data['can_present']);self.assertTrue(data['evidence_late'])

class RouteTests(unittest.TestCase):
 def setUp(self):self.app=Flask(__name__,template_folder='../templates');self.app.config['TESTING']=True;self.app.secret_key='fixture-only';web_security.install(self.app);layout.install(self.app);k.register(self.app,SimpleNamespace(TOKEN=TOKEN));self.client=self.app.test_client()
 def test_page_bundles_camera_code_without_gallery(self):
  response=self.client.get('/miniapp/kegiatan')
  self.assertEqual(response.status_code,200);self.assertIn(b'getUserMedia',response.data);self.assertNotIn(b'type="file"',response.data)
 def test_anonymous_context_denied(self):self.assertEqual(self.client.post('/api/kegiatan/context').status_code,400)
 def test_submit_calls_bound_identity_not_client_id(self):
  with patch.object(k,'current_user',return_value=123),patch.object(k.store,'is_read_enabled',return_value=True),patch.object(k,'submit',return_value={'ok':True,'message':'saved'}) as save:
   response=self.client.post('/api/kegiatan/submit',data={'token':'t','status':'ABSENT','note':'sakit','user_id':'999'},headers={'X-Telegram-Init-Data':'signed'})
  self.assertEqual(response.status_code,200);self.assertEqual(save.call_args.args[0],123)
 def test_no_gallery_input_in_page(self):
  from pathlib import Path
  html=Path('templates/kegiatan_camera.html').read_text(encoding='utf-8-sig');js=Path('static/kegiatan_camera.js').read_text(encoding='utf-8-sig')
  self.assertNotIn('type="file"',html);self.assertIn('getUserMedia',js);self.assertNotIn('input[type=file]',js)

class CommandTests(unittest.IsolatedAsyncioTestCase):
 async def test_private_webapp_button(self):
  message=SimpleNamespace(reply_text=AsyncMock());update=SimpleNamespace(effective_user=SimpleNamespace(id=123),effective_message=message,effective_chat=SimpleNamespace(type='private'))
  with patch.dict(k.os.environ,{'WEB_PUBLIC_BASE_URL':'https://example.test'}),patch.object(k,'context_for',return_value={'activity':'Briefing','date':'2026-10-20','name':'Test'}):await k.kegiatan_command(update,None)
  markup=message.reply_text.call_args.kwargs['reply_markup'];self.assertTrue(markup.inline_keyboard[0][0].web_app.url.endswith('/miniapp/kegiatan'))
 async def test_group_redirect_no_identity_lookup(self):
  message=SimpleNamespace(reply_text=AsyncMock());update=SimpleNamespace(effective_user=SimpleNamespace(id=123),effective_message=message,effective_chat=SimpleNamespace(type='supergroup'))
  with patch.object(k,'context_for') as read:await k.kegiatan_command(update,None)
  read.assert_not_called()

class OwnerAccessTests(unittest.TestCase):
 def test_owner_can_report_outside_roster_and_deadline(self):
  cur=MagicMock();cur.fetchone.side_effect=[None,None]
  tech={'id':50,'nik':'88250008','full_name':'HSA','telegram_user_id':'147679171'}
  with patch.dict(k.os.environ,{'TELEGRAM_OWNER_CHAT_ID':'147679171'}):
   result=k.rule_context(cur,tech,datetime(2026,10,20,22,30,tzinfo=k.TZ))
  self.assertTrue(result['owner_override']);self.assertTrue(result['can_present'])
 def test_nonowner_still_requires_roster(self):
  cur=MagicMock();cur.fetchone.return_value=None
  with patch.dict(k.os.environ,{'TELEGRAM_OWNER_CHAT_ID':'147679171'}):
   with self.assertRaises(k.ActivityError):k.rule_context(cur,{'id':51,'nik':'x','telegram_user_id':'999'},datetime(2026,10,20,22,30,tzinfo=k.TZ))
