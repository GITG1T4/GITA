import asyncio
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock,AsyncMock
from xml.sax.saxutils import escape
from zipfile import ZipFile,ZIP_DEFLATED

from ont_mission.config import Settings
from ont_mission.tsel import parse,calling,number,validate_archive,InvalidWorkbook,TZ,CLOUD_LIMIT,XLSX_MIME
from ont_mission.reporting import summary,report,report_key
from ont_mission.tactical_worker import Worker,NeedsInteractiveAuth
from ont_mission.bot_adapter import register,WAIT_DOCUMENT
from ont_mission.sheets_guard import access_gate,validate_patch,safe_read_model_range,DASHBOARDS
from telegram.ext import ApplicationHandlerStop,ConversationHandler

NOW=datetime(2026,11,18,18,tzinfo=TZ)
MASTER={'001234567890':{'sto':'PLK'},'162400000002':{'sto':'KKP'}}


def xlsx(path, calls=None, references=None,extra=None):
    # Minimal synthetic OOXML fixture; never copies a customer's workbook.
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    def sheet(rows):
        body=''
        for i,row in enumerate(rows,1):
            cells=''.join(f'<c r="{chr(65+j)}{i}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>' for j,v in enumerate(row))
            body+=f'<row r="{i}">{cells}</row>'
        return f'<worksheet xmlns="{ns}"><sheetData>{body}</sheetData></worksheet>'
    with ZipFile(path,'w',ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'+''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in [1,2])+'</Types>')
        z.writestr('xl/workbook.xml',f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="kal" sheetId="1" r:id="rId1"/><sheet name="data_caring" sheetId="2" r:id="rId2"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'+''.join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in [1,2])+'</Relationships>')
        z.writestr('xl/worksheets/sheet1.xml',sheet([['No Internet','CP','Alamat']]+(references or [['001234567890','0800000000','Synthetic']])) )
        z.writestr('xl/worksheets/sheet2.xml',sheet([['No Internet','Hasil Call','Keputusan','updated_at']]+(calls if calls is not None else [['001234567890','Contacted','Setuju','2026-11-18 10:00:00']])))
        if extra:z.writestr(*extra)


class ParserTests(TestCase):
    def setUp(self):self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name)/'synthetic.xlsx'
    def test_valid_branch_membership_and_string_ids(self):
        xlsx(self.path,calls=[['001234567890','Contacted','Setuju','2026-11-18 10:00:00'],['162400000002','Contacted','','2026-11-18 10:00:00'],['999999999999','Contacted','Setuju','2026-11-18 10:00:00']])
        data=parse(self.path,MASTER,NOW)
        self.assertEqual(data.events[0]['no_internet'],'001234567890');self.assertEqual(data.events[1]['service_area'],'Muara Teweh')
        self.assertEqual(data.stats['outside_branch_call'],1);self.assertNotIn('status',data.events[0])
    def test_call_rules_and_contradictions(self):
        for call,decision,label,anomaly in [('Contacted','Setuju','Berminat',False),('Contacted','Tidak Setuju','Tidak Berminat',False),('Contacted','','Menunggu Keputusan',False),('Not Contacted','Setuju','Belum Berhasil Dihubungi',True),('Not Contacted','','Belum Berhasil Dihubungi',False)]:
            self.assertEqual(calling(call,decision),(label,anomaly))
    def test_idempotent_hash_and_duplicate_events(self):
        row=['001234567890','Contacted','Setuju','2026-11-18 10:00:00'];xlsx(self.path,calls=[row,row])
        first=parse(self.path,MASTER,NOW);second=parse(self.path,MASTER,NOW)
        self.assertEqual(first.file_sha256,second.file_sha256);self.assertEqual(len(first.events),1);self.assertEqual(first.stats['duplicate_events'],1)
    def test_older_events_keep_original_timestamp(self):
        xlsx(self.path,calls=[['001234567890','Contacted','Setuju','2026-10-01 10:00:00']]);data=parse(self.path,MASTER,NOW)
        self.assertTrue(data.events[0]['source_updated_at'].startswith('2026-10-01'));self.assertNotIn('called_at',data.events[0])
    def test_conflicting_same_timestamp_rejected(self):
        xlsx(self.path,calls=[['001234567890','Contacted','Setuju','2026-11-18 10:00:00'],['001234567890','Contacted','Tidak Setuju','2026-11-18 10:00:00']])
        with self.assertRaisesRegex(InvalidWorkbook,'CONFLICTING_CALL'):parse(self.path,MASTER,NOW)
    def test_conflicting_reference_rejected(self):
        xlsx(self.path,references=[['001234567890','1','A'],['001234567890','2','B']])
        with self.assertRaisesRegex(InvalidWorkbook,'CONFLICTING_REFERENCE'):parse(self.path,MASTER,NOW)
    def test_empty_master_and_empty_call_rejected(self):
        xlsx(self.path)
        with self.assertRaisesRegex(InvalidWorkbook,'EMPTY_BRANCH_MASTER'):parse(self.path,{},NOW)
        xlsx(self.path,calls=[])
        with self.assertRaisesRegex(InvalidWorkbook,'NO_MATCHED'):parse(self.path,MASTER,NOW)
    def test_future_and_formula_rejected(self):
        for value,code in [('2027-01-01','FUTURE_SOURCE'),('=NOW()','FORMULA_IN_SOURCE')]:
            xlsx(self.path,calls=[['001234567890','Contacted','Setuju',value]])
            with self.assertRaisesRegex(InvalidWorkbook,code):parse(self.path,MASTER,NOW)
    def test_magic_and_archive_safety(self):
        self.path.write_bytes(b'not excel')
        with self.assertRaises(InvalidWorkbook):validate_archive(self.path)
        for name in ['../escape.xml','xl/externalLinks/link.xml','xl/vbaProject.bin']:
            xlsx(self.path,extra=(name,'bad'))
            with self.assertRaises(InvalidWorkbook):validate_archive(self.path)
    def test_xml_entities_rejected(self):
        xlsx(self.path,extra=('xl/unsafe.xml','<!DOCTYPE a [<!ENTITY b "x">]><a/>'))
        with self.assertRaisesRegex(InvalidWorkbook,'UNSAFE_XML'):validate_archive(self.path)
    def test_invalid_number_rejected(self):
        for value in [None,True,'123','1.234E+11','=12345678901']:
            with self.assertRaises(InvalidWorkbook):number(value)


class DashboardTests(TestCase):
    def test_summary_invariants_and_manual_ready_gate(self):
        rows=[dict(no_internet=str(i),sto='PLK',status=status,source_updated_at=NOW,result='Berminat') for i,status in enumerate(['open','assign','kendala','complete','close'])]
        s=summary(rows,now=NOW);self.assertEqual((s['total'],s['active'],s['handled'],s['success'],s['ready']),(5,2,3,2,0))
        rows[0].update(scheduled_at=NOW,confirmed=True,technician='Synthetic')
        self.assertEqual(summary(rows,now=NOW)['ready'],1)
        self.assertEqual(summary(rows,sa='Muara Teweh',now=NOW)['total'],0)
        self.assertEqual(s['active']+s['handled'],s['total'])
        self.assertNotIn('Synthetic',report(summary(rows,now=NOW)))
        self.assertNotEqual(report_key(s),report_key(summary(rows,now=NOW)))
        self.assertEqual(report_key(summary(rows,now=NOW)),report_key(summary(rows,now=NOW)))
    def test_access_and_manual_fields_protected(self):
        self.assertFalse(access_gate([{'type':'anyone','role':'writer'}]));self.assertFalse(access_gate([]))
        self.assertTrue(access_gate([{'type':'user','role':'owner'}]))
        with self.assertRaises(ValueError):safe_read_model_range('ALOKASI TL',12,15)
    def test_formula_patch_matches_live_preconditions(self):
        patch=json.loads(Path('docs/ont_dashboard_formula_patch.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(len(patch),7)
        grids={'ALOKASI TL':1100,'DAPROS CALLING TELKOMSEL':1100,'TSEL IMPORT SNAPSHOT':1000}
        current={(p['sheet'],p['row'],p['column']):p['expected'] for p in patch}
        self.assertTrue(validate_patch(patch,current,DASHBOARDS,grids))
        with self.assertRaises(ValueError):validate_patch(patch,{},DASHBOARDS,grids)


class WorkerTests(TestCase):
    def test_disabled_has_no_side_effects(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)/'ont_mission';worker=Worker(root,enabled=False)
            self.assertEqual(worker.run(approved=True)['state'],'DISABLED');self.assertFalse(root.exists())
    def test_no_login_and_expiry_cooldown(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)/'ont_mission';adapter=MagicMock();worker=Worker(root,True,adapter)
            worker.session.parent.mkdir(parents=True);worker.session.write_text('{}')
            adapter.download_existing_session.side_effect=NeedsInteractiveAuth()
            self.assertEqual(worker.run(approved=True)['state'],'NEEDS_INTERACTIVE_AUTH')
            self.assertEqual(worker.run(approved=True)['state'],'COOLDOWN');adapter.login.assert_not_called()
            self.assertEqual(adapter.download_existing_session.call_count,1)
    def test_missing_selector_and_unapproved_do_not_launch(self):
        with TemporaryDirectory() as temp:
            worker=Worker(Path(temp)/'ont_mission',True)
            self.assertEqual(worker.run()['state'],'DISABLED');self.assertEqual(worker.run(approved=True)['state'],'SELECTOR_AUDIT_REQUIRED')
            with self.assertRaises(ValueError):Worker(Path(temp)/'.tactical-browser')


class BotTests(TestCase):
    def test_disabled_does_not_register_or_read_db(self):
        app=MagicMock();db=MagicMock();self.assertFalse(register(app,db,lambda _:True,Settings()))
        app.add_handler.assert_not_called();db.master.assert_not_called()
    def handlers(self,root):
        app=MagicMock();db=MagicMock();cfg=Settings(True,True,frozenset({7}),Path(root)/'ont_mission')
        register(app,db,lambda _:True,cfg)
        return app.add_handler.call_args_list[0].args[0],db
    def update(self,size=10):
        u=MagicMock();u.effective_user.id=7;u.effective_chat.type='private';u.effective_message.reply_text=AsyncMock()
        u.effective_message.document.file_size=size;u.effective_message.document.mime_type=XLSX_MIME;u.effective_message.document.file_name='source.xlsx'
        u.effective_message.document.get_file=AsyncMock();return u
    def test_47mb_never_downloaded(self):
        with TemporaryDirectory() as root:
            handler,db=self.handlers(root);u=self.update(47*1024*1024)
            with self.assertRaises(ApplicationHandlerStop) as exc:asyncio.run(handler.states[WAIT_DOCUMENT][0].callback(u,MagicMock()))
            self.assertEqual(exc.exception.state,WAIT_DOCUMENT);u.effective_message.document.get_file.assert_not_called();db.master.assert_not_called()
    def test_unauthorized_and_group_never_download(self):
        with TemporaryDirectory() as root:
            handler,db=self.handlers(root);u=self.update();u.effective_chat.type='supergroup'
            with self.assertRaises(ApplicationHandlerStop):asyncio.run(handler.states[WAIT_DOCUMENT][0].callback(u,MagicMock()))
            u.effective_message.document.get_file.assert_not_called()
