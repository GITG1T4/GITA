import unittest
from unittest.mock import Mock
from ont_mission.sheets_projection import plan,apply


class ProjectionTests(unittest.TestCase):
    def test_off_does_not_read_or_write_any_google_resource(self):
        gateway=Mock();self.assertEqual(apply(gateway,{}),{'state':'DISABLED'})
        gateway.read_branch.assert_not_called();gateway.apply_branch_changes.assert_not_called()

    def test_keyed_update_append_and_missing_retention_protects_manual(self):
        rows=[['001234567890','Palangkaraya','PLK','open'],['001234567891','Palangkaraya','KKN','open']]
        records=[dict(no_internet='001234567890',sto='PLK',status='assign'),dict(no_internet='001234567892',sto='PPS',status='open')]
        projection=plan(rows,records)
        self.assertEqual(projection['retained_missing'],1)
        gateway=Mock();gateway.read_branch.side_effect=[rows,[records_to_row(records[0]),rows[1],records_to_row(records[1])]]
        gateway.manual_fingerprint.return_value='unchanged-manual-hash'
        self.assertEqual(apply(gateway,projection,enabled=True,access_reviewed=True,backup_receipt='synthetic-backup')['state'],'VERIFIED')
        self.assertEqual([c['row'] for c in projection['changes']],[6,8])

    def test_drift_formula_and_access_gate_stop_before_write(self):
        with self.assertRaisesRegex(ValueError,'FORMULA_SOURCE'):
            plan([['001234567890','=source','PLK','open']],[dict(no_internet='001234567890',sto='PLK',status='open')])
        gateway=Mock();projection=plan([],[])
        with self.assertRaises(ValueError):apply(gateway,projection,enabled=True)
        gateway.apply_branch_changes.assert_not_called()
        gateway.read_branch.return_value=[['changed']]
        with self.assertRaisesRegex(ValueError,'SHEET_CHANGED'):
            apply(gateway,projection,enabled=True,access_reviewed=True,backup_receipt='synthetic')
        gateway.apply_branch_changes.assert_not_called()


def records_to_row(record):
    return [record['no_internet'],'Muara Teweh' if record['sto']=='PPS' else 'Palangkaraya',record['sto'],record['status']]
