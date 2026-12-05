import unittest
from datetime import date
from unittest.mock import MagicMock
import re_distribution as r


class RangeTests(unittest.TestCase):
    def test_details_validate_metric_and_keep_search_parameterized(self):
        first,last=date(2026,11,1),date(2026,11,13)
        for metric,area,flag in [('DROP TABLE','',''),('RE','OTHER',''),('RE','','UNKNOWN')]:
            with self.assertRaises(ValueError):r.detail_conditions(first,last,metric,area,flag=flag)
        where,params,column=r.detail_conditions(first,last,'PS','SA PALANGKARAYA','KRI','INDIHOME',"WO_%' OR TRUE")
        self.assertEqual(column,'ps_at');self.assertNotIn("OR TRUE",str(where))
        self.assertEqual(params[-1],"%WO\\_\\%' OR TRUE%")
        where,_,column=r.detail_conditions(first,last,'NIGHT_NOT_SAME')
        self.assertEqual(column,'re_at');self.assertIn('ps_at IS NULL',str(where))

    def test_defaults_and_bounds(self):
        self.assertEqual(r.validate_range('', '', date(2026,11,13)),(date(2026,11,1),date(2026,11,13)))
        for first,last in [('2026-11-14','2026-11-14'),('2026-11-13','2026-11-12'),('bad','2026-11-13'),('2025-01-01','2026-11-13')]:
            with self.assertRaises(ValueError):r.validate_range(first,last,date(2026,11,13))

    def test_aggregate_query_and_cache(self):
        r._cache.clear();store=MagicMock();store._schema_name.return_value='bot_sa'
        cur=store.get_connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[('2026-11-12','SA PALANGKARAYA','PLK','INDIHOME',1,2,3,4,1,8,3)]
        first,last=r.validate_range('2026-11-01','2026-11-13',date(2026,11,13))
        a=r.fetch_distribution(store,first,last);b=r.fetch_distribution(store,first,last)
        self.assertIs(a,b);self.assertEqual(store.get_connection.call_count,1)
        row=a['rows'][0];self.assertEqual(sum(row[k] for k in ['morning','noon','afternoon','night']),10)
        self.assertEqual(row['kendala'],3);self.assertEqual(row['night_same'],1);self.assertEqual(row['ps'],8)
        query,params=cur.execute.call_args.args
        self.assertEqual(params,(first,date(2026,11,14),first,date(2026,11,14)))
        text=str(query)
        self.assertNotIn('customer',text);self.assertNotIn('assigned_technician',text)
