import unittest
from datetime import date
from unittest.mock import Mock, MagicMock, patch

from flask import Flask
import wo_map as m


class CoordinateTests(unittest.TestCase):
    def test_indonesia_finite_and_axis_order(self):
        self.assertEqual(m.point('-2.20961', '113.9213'), (-2.20961,113.9213))
        for a,b in [(113,-2),(float('nan'),114),(0,0),(True,114),(-95,114)]:
            with self.assertRaises((ValueError,TypeError)):
                m.point(a,b)

    def test_missing_source_coordinates_are_not_fabricated(self):
        store=Mock();store._work_order_coordinates.return_value=('','')
        self.assertIsNone(m.coordinates(store,{}))


class WebTests(unittest.TestCase):
    def setUp(self):
        self.app=Flask(__name__);self.app.secret_key='test'
        self.store=Mock()
        m.register(self.app,self.store,lambda d:{},lambda d:d,'admin')
        self.client=self.app.test_client()

    def login(self,name='admin',csrf=True):
        with self.client.session_transaction() as s:
            s['web_authenticated']=True;s['web_username']=name
            if csrf:s['wo_map_csrf']='test-csrf'

    def post(self,path,data):
        return self.client.post(path,json=data,headers={'X-CSRF-Token':'test-csrf'})

    def test_anonymous_cannot_read_or_route(self):
        self.assertEqual(self.client.get('/api/wo-map').status_code,403)
        self.assertEqual(self.post('/api/wo-map/route',{}).status_code,403)
        self.store.get_work_order_detail.assert_not_called()

    def test_write_csrf(self):
        self.login(csrf=False)
        self.assertEqual(self.post('/api/wo-map/origin',{}).status_code,403)

    def test_non_admin_cannot_edit(self):
        self.login('viewer')
        self.assertEqual(self.post('/api/wo-map/origin',{}).status_code,403)

    def test_future_date_rejected(self):
        self.login()
        self.assertEqual(self.client.get('/api/wo-map?date=2999-01-01').status_code,400)

    @patch.object(m,'snapshot')
    def test_filters_and_response_no_store(self,snapshot):
        self.login();snapshot.return_value={'orders':[]}
        r=self.client.get('/api/wo-map?date=2026-10-01&mode=ps')
        self.assertEqual(r.status_code,200)
        snapshot.assert_called_once_with(self.store,date(2026,10,1),'ps')
        self.assertIn('no-store',r.headers['Cache-Control'])

    @patch.object(m,'catalog')
    def test_unconfigured_origin_never_calls_provider(self,catalog):
        self.login();catalog.return_value=([],[{'key':'sto:PLK'}])
        with patch.object(m,'road_route') as route:
            self.assertEqual(self.post('/api/wo-map/route',{'work_order_id':1,'origin_key':'sto:PLK'}).status_code,400)
            route.assert_not_called()

    @patch.object(m,'catalog')
    def test_no_coordinates_never_fallback_to_distance(self,catalog):
        self.login();catalog.return_value=([],[{'key':'sto:PLK','latitude':-2.2,'longitude':113.9}])
        self.store.get_work_order_detail.return_value={'kpro_raw':{}}
        self.store._work_order_coordinates.return_value=('','')
        with patch.object(m,'road_route') as route:
            self.assertEqual(self.post('/api/wo-map/route',{'work_order_id':1,'origin_key':'sto:PLK'}).status_code,400)
            route.assert_not_called()

    @patch.object(m,'road_route')
    @patch.object(m,'catalog')
    def test_route_resolves_trusted_stored_points(self,catalog,route):
        self.login();catalog.return_value=([],[{'key':'sto:PLK','latitude':-2.2,'longitude':113.9}])
        self.store.get_work_order_detail.return_value={'kpro_raw':{}}
        self.store._work_order_coordinates.return_value=('-2.21','113.92')
        route.return_value={'distance_m':1200,'duration_s':300}
        r=self.post('/api/wo-map/route',{'work_order_id':1,'origin_key':'sto:PLK','url':'http://localhost','destination':[0,0]})
        self.assertEqual(r.status_code,200)
        route.assert_called_once_with(self.store,(-2.2,113.9),(-2.21,113.92))

    @patch.object(m,'road_route')
    @patch.object(m,'catalog')
    def test_other_technician_live_cannot_route_unassigned_order(self,catalog,route):
        self.login();catalog.return_value=([],[{'key':'live:7','kind':'live','technician_id':7,'latitude':-2.2,'longitude':113.9}])
        self.store.get_work_order_detail.return_value={'active_assignment':{'main_technician_id':8}}
        self.assertEqual(self.post('/api/wo-map/route',{'work_order_id':1,'origin_key':'live:7'}).status_code,400)
        route.assert_not_called()

    @patch.object(m,'catalog')
    def test_live_coordinate_cannot_be_edited_manually(self,catalog):
        self.login();catalog.return_value=([],[{'key':'live:7','kind':'live'}])
        self.assertEqual(self.post('/api/wo-map/origin',{'key':'live:7','revision':0,'latitude':-2.2,'longitude':113.9}).status_code,400)


class RouteTests(unittest.TestCase):
    def store(self,answers):
        store=MagicMock();store._schema_name.return_value='bot_sa'
        cur=store._connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.side_effect=answers
        return store,cur

    def test_cache_hit_sends_no_external_request(self):
        store,cur=self.store([({'distance_m':5},)])
        fetch=Mock()
        r=m.road_route(store,(-2.2,113.9),(-2.21,113.92),fetch)
        self.assertTrue(r['cached']);fetch.assert_not_called()

    def test_cross_worker_busy_never_sends_request(self):
        store,cur=self.store([None,(False,)])
        fetch=Mock()
        with self.assertRaises(m.RouteBusy):m.road_route(store,(-2.2,113.9),(-2.21,113.92),fetch)
        fetch.assert_not_called()

    def test_cooldown_never_sends_request(self):
        store,cur=self.store([None,(True,),(True,)])
        fetch=Mock()
        with self.assertRaises(m.RouteBusy):m.road_route(store,(-2.2,113.9),(-2.21,113.92),fetch)
        fetch.assert_not_called()

    def test_real_road_response_and_bounded_timeout(self):
        store,cur=self.store([None,(True,),None]);response=Mock()
        response.json.return_value={'code':'Ok','routes':[{'distance':6800,'duration':1080,'geometry':{'type':'LineString','coordinates':[[113.9,-2.2],[113.92,-2.21]]}}]}
        fetch=Mock(return_value=response)
        r=m.road_route(store,(-2.2,113.9),(-2.21,113.92),fetch)
        self.assertEqual(r['duration_s'],1080);self.assertFalse(r['traffic'])
        self.assertTrue(fetch.call_args.args[0].startswith(m.ROUTER))
        self.assertEqual(fetch.call_args.kwargs['timeout'],(4,12))

    def test_no_route_never_fabricates_eta(self):
        store,cur=self.store([None,(True,),None]);response=Mock()
        response.json.return_value={'code':'NoRoute'}
        with self.assertRaises(ValueError):m.road_route(store,(-2.2,113.9),(-2.21,113.92),Mock(return_value=response))


if __name__=='__main__':unittest.main()
