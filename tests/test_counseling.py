import unittest
from uuid import uuid4
from flask import Flask
from counseling import validated,register,save
class Counseling(unittest.TestCase):
 def body(self,**kwargs):
  d={'request_id':str(uuid4()),'month':'2026-11','session_date':'2026-11-06','place':'SA Palangkaraya','counselor':'Konselor Uji','topic':'Kehadiran kegiatan','participants':[{'id':1},{'id':2}]};d.update(kwargs);return d
 def test_group_and_duplicate_validation(self):
  self.assertEqual(len(validated(self.body())['participants']),2)
  with self.assertRaises(ValueError):validated(self.body(participants=[{'id':1},{'id':1}]))
 def test_completed_session_allows_handwritten_commitments(self):
  d=validated(self.body(state='DILAKSANAKAN'));self.assertEqual(d['participants'][0]['commitment'],'');self.assertIsNone(d['participants'][0]['target_date'])
 def test_viewer_cannot_write(self):
  with self.assertRaises(PermissionError):save(self.body(),'viewer','VIEWER')
 def test_reader_cannot_access_history(self):
  a=Flask(__name__);register(a,lambda write=False:('viewer','VIEWER'))
  self.assertEqual(a.test_client().get('/api/konseling?nik=1').status_code,403)
 def test_group_payload_is_valid_without_trusting_facts(self):
  d=self.body();d['participants'][0]['facts']={'absent_confirmed':99};v=validated(d);self.assertNotIn('facts',v['participants'][0])
if __name__=='__main__':unittest.main()
