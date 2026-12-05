import unittest
from datetime import date
from control_center_contracts import paginate, activity_state

class ContractsTests(unittest.TestCase):
    def test_pagination_is_bounded_and_complete(self):
        rows=list(range(198));collected=[]
        for page in range(1,9):
            part,meta=paginate(rows,page,25);collected+=part
            self.assertLessEqual(len(part),25);self.assertEqual(meta['total'],198)
        self.assertEqual(collected,rows)
        self.assertEqual(paginate(rows,'oops',999)[1]['per_page'],100)
        self.assertEqual(paginate([],999,25)[1]['page'],1)
    def test_no_compliance_inference_from_missing_evidence(self):
        friday=date(2026,10,30)
        self.assertEqual(activity_state(friday,'L','LIBUR',{},{}),(False,'Tidak wajib kegiatan'))
        self.assertIsNone(activity_state(friday,None,'MASUK',{},{} )[0])
        self.assertIsNone(activity_state(friday,'M','LIBUR',{},{} )[0])
        self.assertEqual(activity_state(friday,'M','MASUK',{},{} )[1],'Belum melaporkan kegiatan')
        self.assertEqual(activity_state(friday,'M','MASUK',{}, {'checked_in_at':'fixture'})[1],'Hadir · belum mengirim evidence')
        self.assertEqual(activity_state(friday,'M','MASUK',{'validation_status':'PENDING'},{} )[1],'Menunggu validasi evidence')
        self.assertEqual(activity_state(friday,'M','MASUK',{'validation_status':'REJECTED'},{} )[1],'Evidence ditolak')
        self.assertFalse(activity_state(date(2026,11,1),'M','MASUK',{},{} )[0])

if __name__=='__main__':unittest.main()
