import asyncio,tempfile,time,unittest
from datetime import date,datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
from flask import Flask,g
from report_read_model import SnapshotStore,SnapshotUnavailable,query_for_view,request_view
import bima_hybrid_web

class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.cache=SnapshotStore(self.temp.name)
        self.view=[['2026-11-03',['NEW SALES'],['INDIHOME'],['ALL'],['ALL'],.85,None],'scope','code1']
        self.payload=[{'date':'2026-11-03','cards':{'PS':17},'details':[{'id':'fixture'}]},[],10,5]

    def test_stale_complete_snapshot_stays_readable_during_new_revision(self):
        old=self.cache.publish(self.view,'one',self.payload)
        self.cache.request(self.view,query_for_view(self.view))
        self.assertEqual(self.cache.latest(self.view)['token'],old['token'])

    def test_pinned_old_version_survives_atomic_publish(self):
        old=self.cache.publish(self.view,'one',self.payload)
        new=self.cache.publish(self.view,'two',[{'cards':{'PS':18}},[],11,5])
        self.assertNotEqual(old['token'],new['token'])
        self.assertEqual(self.cache.latest(self.view,old['token'])['payload'],self.payload)
        self.assertEqual(self.cache.latest(self.view)['payload'][0]['cards']['PS'],18)

    def test_warning_or_empty_source_never_overwrites_good_snapshot(self):
        old=self.cache.publish(self.view,'one',self.payload)
        for bad in [[{},['timeout'],1,1],[{},[],0,1],[{},[],1,0]]:
            with self.assertRaises(SnapshotUnavailable):self.cache.publish(self.view,'two',bad)
            self.assertEqual(self.cache.latest(self.view)['token'],old['token'])

    def test_scope_filter_code_and_token_are_isolated(self):
        old=self.cache.publish(self.view,'one',self.payload)
        for view in [self.view[:-1]+['code2'],[self.view[0],'other-user',self.view[2]], [['different'],*self.view[1:]]]:
            self.assertIsNone(self.cache.latest(view,old['token']))
        self.assertIsNone(self.cache.latest(self.view,'../../secrets'))

    def test_failed_atomic_pointer_write_preserves_previous_generation(self):
        old=self.cache.publish(self.view,'one',self.payload)
        write=self.cache.write
        def fail(path,value):
            if path.suffix=='.active':raise OSError('fixture interrupted publication')
            return write(path,value)
        with patch.object(self.cache,'write',side_effect=fail):
            with self.assertRaises(OSError):self.cache.publish(self.view,'two',self.payload)
        self.assertEqual(self.cache.latest(self.view)['token'],old['token'])
        recovered=self.cache.publish(self.view,'two',self.payload)
        self.assertEqual(self.cache.latest(self.view)['token'],recovered['token'])

    def test_concurrent_request_files_are_complete_and_same_revision_is_immutable(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _:self.cache.request(self.view,'date=2026-11-03'),range(16)))
        request=self.cache.read(next(Path(self.temp.name).glob('*.request')))
        self.assertEqual(request['query'],'date=2026-11-03')
        old=self.cache.publish(self.view,'one',self.payload)
        again=self.cache.publish(self.view,'one',[{'cards':{'PS':99}},[],10,5])
        self.assertEqual(again['payload'],old['payload'])

    def test_cache_budget_retains_current_snapshot(self):
        old=self.cache.publish(self.view,'one',self.payload)
        with patch.dict('os.environ',REPORT_SNAPSHOT_MAX_BYTES='1'):
            with self.assertRaises(SnapshotUnavailable):self.cache.publish(self.view,'two',self.payload)
        self.assertEqual(self.cache.latest(self.view)['token'],old['token'])

    def test_full_storage_drops_the_oldest_view_instead_of_the_new_report(self):
        import os
        idle=[['lama'],*self.view[1:]]
        old=self.cache.publish(idle,'one',self.payload)
        path=self.cache.root/(old['token']+'.snapshot');os.utime(path,(1,1))
        with patch.dict('os.environ',REPORT_SNAPSHOT_MAX_BYTES=str(int(path.stat().st_size*1.5))):
            new=self.cache.publish(self.view,'one',self.payload)
        self.assertEqual(self.cache.latest(self.view)['token'],new['token'])
        self.assertIsNone(self.cache.metadata(idle))

    def test_status_metadata_does_not_load_payload(self):
        self.cache.publish(self.view,'one',self.payload)
        with patch.object(self.cache,'read',wraps=self.cache.read) as read:
            self.assertIsNotNone(self.cache.metadata(self.view))
        self.assertEqual(read.call_count,1)
        self.assertEqual(read.call_args.args[0].suffix,'.active')

    def test_active_requests_skip_idle_history_and_prioritize_recent_reader(self):
        import os
        from report_read_model import active_requests
        self.cache.request(self.view,'date=2026-11-03')
        old=next(self.cache.root.glob('*.request'))
        os.utime(old,(time.time()-1000,time.time()-1000))
        other=[['different'],*self.view[1:]]
        self.cache.request(other,'date=2026-11-04')
        self.assertEqual(len(active_requests(self.cache)),1)
        self.assertNotEqual(active_requests(self.cache)[0],old)
        self.cache.request(self.view,'date=2026-11-03')
        self.assertIn(old,active_requests(self.cache))
        self.assertEqual(len(active_requests(self.cache)),2)

    def test_default_query_pins_date_not_worker_wall_clock(self):
        query=query_for_view(self.view)
        self.assertIn('date=2026-11-03',query)

    def test_previous_days_token_cannot_be_used_for_next_day(self):
        old=self.cache.publish(self.view,'one',self.payload)
        next_day=[list(self.view[0]),*self.view[1:]]
        next_day[0][0]='2026-11-04'
        self.assertIsNone(self.cache.latest(next_day,old['token']))

class DefaultReportTests(unittest.TestCase):
    def setUp(self):
        import report_read_model as model
        self.model=model
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        for target,value in (('directory',Path(self.temp.name)),('revision_stamp',('baru',{}))):
            started=patch.object(model,target,return_value=value);started.start();self.addCleanup(started.stop)
        started=patch.object(model.subprocess,'run');self.run_worker=started.start();self.addCleanup(started.stop)
        self.cache=SnapshotStore(self.temp.name);self.day=date(2027,1,2);self.view=model.default_view(self.day)
        self.payload=[{'cards':{'PS':1}},[],10,5]

    def prepare(self):return self.model.prepare_default_reports(Mock(),[self.day])

    def test_default_report_is_the_one_readers_open_without_filters(self):
        import web_app as web
        with web.app.test_request_context('/bima-kpro-report?date=2027-01-02'):
            self.assertEqual(SnapshotStore.digest(request_view(web)),SnapshotStore.digest(self.view))
            with patch('report_read_model.queue_worker'),self.assertRaises(SnapshotUnavailable):web._build_bima_kpro_report_from_args()
        self.assertEqual([p.stem for p in self.cache.root.glob('*.request')],[SnapshotStore.digest(self.view)])

    def test_every_account_reads_the_same_report(self):
        import web_app as web
        views=set()
        for name in ('andi','budi'):
            with web.app.test_request_context('/bima-kpro-report?date=2027-01-02'):
                web.session.update(web_username=name,web_role=name,web_authenticated=True)
                views.add(SnapshotStore.digest(request_view(web)))
        self.assertEqual(len(views),1)

    def test_report_is_built_once_for_each_new_data_revision(self):
        self.assertEqual(self.prepare(),1)
        self.cache.publish(self.view,'baru',self.payload)
        self.assertEqual(self.prepare(),0)
        self.model.revision_stamp.return_value=('lebih baru',{})
        self.assertEqual(self.prepare(),1)
        self.assertEqual(self.run_worker.call_count,2)
        self.assertEqual(Path(self.run_worker.call_args.args[0][1]).name,'report_read_model.py')

    def test_failed_build_waits_before_trying_again(self):
        job=self.cache.root/(SnapshotStore.digest(self.view)+'.job')
        self.cache.write(job,{'state':'ERROR','finished_at':time.time()})
        self.assertEqual(self.prepare(),0)
        self.cache.write(job,{'state':'ERROR','finished_at':time.time()-700})
        self.assertEqual(self.prepare(),1)

    def test_nothing_is_built_while_sources_are_moving(self):
        self.model.revision_stamp.side_effect=SnapshotUnavailable('bergerak')
        self.assertEqual(self.prepare(),0);self.run_worker.assert_not_called()

class HeavyJobTests(unittest.IsolatedAsyncioTestCase):
    async def test_report_never_runs_beside_another_heavy_job(self):
        import bot
        with patch('report_read_model.prepare_default_reports') as prepare,patch.object(bot,'postgres_store',Mock()):
            busy=asyncio.Lock();await busy.acquire()
            await bot.prepare_web_reports(busy);prepare.assert_not_called()
            free=asyncio.Lock()
            prepare.side_effect=lambda *_:self.assertTrue(free.locked())
            await bot.prepare_web_reports(free);prepare.assert_called_once()
            self.assertFalse(free.locked())

    async def test_next_day_is_prepared_from_ten_at_night(self):
        import bot
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return cls(2027,1,2,cls.hour_now,0,tzinfo=tz)
        for hour,expected in ((21,['2027-01-02']),(22,['2027-01-02','2027-01-03'])):
            Clock.hour_now=hour
            with patch('report_read_model.prepare_default_reports') as prepare,patch.object(bot,'postgres_store',Mock()),patch.object(bot,'datetime',Clock):
                await bot.prepare_web_reports(asyncio.Lock())
            self.assertEqual([str(day) for day in prepare.call_args.args[1]],expected)

class ReaderTests(unittest.TestCase):
    def test_version_observation_is_shared_without_caching_builder_checks(self):
        import report_read_model as model
        with tempfile.TemporaryDirectory() as root,patch.object(model,'directory',return_value=Path(root)),patch.object(model,'revision_stamp',return_value=('revision',{'status':'READY'})) as check:
            self.assertEqual(model.observed_revision(Mock())[0],'revision')
            self.assertEqual(model.observed_revision(Mock())[0],'revision')
            self.assertEqual(check.call_count,1)
            model.revision_stamp(Mock())
            self.assertEqual(check.call_count,2)

    def test_repeated_launch_requests_spawn_one_worker(self):
        import report_read_model as model
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as root,patch.object(model,'directory',return_value=Path(root)),patch.object(model.subprocess,'Popen') as spawn:
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda _:model.queue_worker(),range(8)))
            self.assertEqual(spawn.call_count,1)

    def test_worker_failure_or_moving_source_preserves_complete_snapshot(self):
        import report_read_model as model
        from contextlib import contextmanager
        app=Flask(__name__)
        @contextmanager
        def context(query):
            with app.test_request_context(query):yield
        fake=SimpleNamespace(app=SimpleNamespace(test_request_context=context,logger=Mock()),
                             _BIMA_KPRO_REPORT_CACHE={},
                             _build_bima_kpro_report_from_args=Mock(return_value=({'cards':{'PS':99}}, {}, [], 100, 50)))
        with tempfile.TemporaryDirectory() as root,patch.object(model,'directory',return_value=Path(root)),patch.dict('sys.modules',web_app=fake),patch.object(model,'revision_stamp',side_effect=[('new',{}),('moved',{})]):
            cache=SnapshotStore(root);view=['view'];old=cache.publish(view,'old',[{'cards':{'PS':17}},[],100,50])
            cache.request(view,'date=2026-11-03');model.run_worker()
            self.assertEqual(cache.latest(view)['token'],old['token'])
            self.assertEqual(cache.read(next(Path(root).glob('*.job')))['state'],'WAITING')

    def test_worker_releases_previous_report_before_building_next_filter(self):
        import weakref
        import report_read_model as model
        class Report(dict):
            pass
        app=Flask(__name__)
        fake=SimpleNamespace(app=app,_BIMA_KPRO_REPORT_CACHE={})
        created=[];alive_at_start=[]
        def build():
            alive_at_start.append(sum(reference() is not None for reference in created))
            number=len(created)+1
            report=Report(cards={'PS':number})
            created.append(weakref.ref(report))
            fake._BIMA_KPRO_REPORT_CACHE[number]=(time.monotonic(),report,[],100,50)
            return report,{},[],100,50
        fake._build_bima_kpro_report_from_args=build
        with tempfile.TemporaryDirectory() as root,patch.object(model,'directory',return_value=Path(root)),patch.dict('sys.modules',web_app=fake),patch.object(model,'revision_stamp',return_value=('new',{})):
            cache=SnapshotStore(root);views=[['one'],['two'],['three']]
            for view in views:cache.request(view,'date=2026-11-03')
            model.run_worker()
            self.assertEqual(alive_at_start,[0,0,0])
            published=sorted(cache.latest(view)['payload'][0]['cards']['PS'] for view in views)
            self.assertEqual(published,[1,2,3])
            self.assertEqual({cache.read(path)['state'] for path in Path(root).glob('*.job')},{'READY'})

    def test_http_reader_never_aggregates_sources_on_hit_or_miss(self):
        import web_app as web
        with tempfile.TemporaryDirectory() as root,patch('report_read_model.directory',return_value=Path(root)),patch('report_read_model.queue_worker'),patch.object(web,'postgres_store') as db,patch.object(web,'build_bima_kpro_report') as heavy:
            with web.app.test_request_context('/bima-kpro-report?date=2026-11-03'):
                view=request_view(web)
                cache=SnapshotStore(root)
                with self.assertRaises(SnapshotUnavailable):web._build_bima_kpro_report_from_args()
                cache.publish(view,'one',[{'date':'2026-11-03'},[],100,50])
                result=web._build_bima_kpro_report_from_args()
                self.assertEqual(result[3:],(100,50))
            heavy.assert_not_called();db.fetch_latest_integration_data_rows.assert_not_called()

    def test_report_guard_serves_pinned_snapshot_while_projection_moves(self):
        app=Flask(__name__)
        bima_hybrid_web.register(app,Mock())
        @app.get('/bima-kpro-report')
        def report():
            g.report_snapshot={'token':'immutable'}
            return 'complete dashboard'
        with patch.dict('os.environ',BIMA_HYBRID_ENABLED='true'),patch.object(bima_hybrid_web,'health',return_value={'status':'PROCESSING','version':'moving'}):
            response=app.test_client().get('/bima-kpro-report')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers['X-Report-Snapshot'],'immutable')

    def test_status_endpoint_still_requires_login(self):
        import web_app as web
        with patch.object(web,'WEB_AUTH_ENABLED',True),patch.object(web,'web_auth_is_configured',return_value=True):
            self.assertEqual(web.app.test_client().get('/api/report-snapshot/status').status_code,302)

    def test_pinned_detail_and_export_work_during_sync_without_live_canonical_query(self):
        import web_app as web
        from bima_kpro_analysis import build_bima_kpro_report
        report=build_bima_kpro_report([],[])
        with tempfile.TemporaryDirectory() as root,patch('report_read_model.directory',return_value=Path(root)),patch('report_read_model.queue_worker'),patch.object(web,'WEB_AUTH_ENABLED',False),patch.object(web,'postgres_store') as db,patch.dict('os.environ',BIMA_HYBRID_ENABLED='true'),patch.object(bima_hybrid_web,'health',return_value={'status':'PROCESSING','version':'changing'}):
            with web.app.test_request_context('/bima-kpro-report?date=2026-11-03'):
                view=request_view(web);cache=SnapshotStore(root)
                item=cache.publish(view,'stable',[report,[],10,5])
            client=web.app.test_client()
            for path in ('/api/bima-kpro-report/details','/bima-kpro-report/details.xlsx'):
                response=client.get(path+'?date=2026-11-03&report_snapshot='+item['token'])
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.headers['X-Report-Snapshot'],item['token'])
            db.fetch_bima_kpro_reporting_details.assert_not_called()

    def test_first_view_is_informative_not_zero_dashboard(self):
        import web_app as web
        with tempfile.TemporaryDirectory() as root,patch('report_read_model.directory',return_value=Path(root)),patch('report_read_model.queue_worker'),patch.object(web,'WEB_AUTH_ENABLED',False):
            response=web.app.test_client().get('/bima-kpro-report?date=2026-11-03')
        self.assertEqual(response.status_code,503)
        self.assertIn('Laporan sedang disiapkan',response.text)
        self.assertNotIn('id="kpiSection"',response.text)

    def test_canonical_publication_does_not_take_truncate_lock(self):
        import ast
        source=Path('postgres_store.py').read_text(encoding='utf-8')
        f=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='refresh_bima_kpro_reporting_canonical')
        self.assertNotIn('truncate table',ast.get_source_segment(source,f).lower())

if __name__=='__main__':unittest.main()
