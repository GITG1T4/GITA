from flask import request,g,jsonify,Response
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from io import BytesIO
import bima_hybrid as model
from bima_hybrid_store import health,effective_rows
LIVE_PATHS=('/performance','/api/performance/','/work-orders','/dispatch','/api/ranking-teknisi')
PATHS=LIVE_PATHS+('/bima-kpro-report','/api/bima-kpro-report/details','/bima-hybrid/')
AUTOMATIC_RETRY_SECONDS='15'

def register(app,store):
    def unavailable():
        if request.path.startswith('/api/'):
            response=jsonify(ok=False,error='Sumber order sedang diselaraskan. Muat ulang beberapa saat lagi.')
        else:
            response=app.make_response('Data order belum bisa dibaca. Halaman ini mencoba lagi sendiri.')
            response.headers['Refresh']=AUTOMATIC_RETRY_SECONDS
        response.status_code=503;response.headers['Retry-After']='5';response.headers['Cache-Control']='private, no-store';return response

    @app.before_request
    def hybrid_consistent_read():
        if not model.enabled() or request.method!='GET' or not request.path.startswith(PATHS):return None
        state=health(store);g.bima_hybrid_state=state
        g.bima_hybrid_live=request.path.startswith(LIVE_PATHS)
        if request.path=='/bima-kpro-report' or (request.path in {'/api/bima-kpro-report/details','/bima-kpro-report/details.xlsx'} and request.args.get('report_snapshot')):
            return None
        if state['status']=='UNAVAILABLE' or (state['status']=='PROCESSING' and not g.bima_hybrid_live):return unavailable()
        expected=request.args.get('source_generation')
        if expected and expected!=state.get('version'):
            return jsonify(ok=False,error='Versi data berubah. Muat ulang halaman sebelum membuka detail.'),409

    @app.after_request
    def hybrid_confirm_version(response):
        snapshot=getattr(g,'report_snapshot',None)
        if snapshot and response.status_code==200:
            response.headers['X-Report-Snapshot']=snapshot['token']
            response.headers['Cache-Control']='private, no-store'
            return response
        previous=getattr(g,'bima_hybrid_state',None)
        if previous and response.status_code==200 and previous.get('version'):
            if not g.bima_hybrid_live:
                current=health(store)
                if current.get('version')!=previous['version'] or current.get('status')=='PROCESSING':return unavailable()
            response.headers['X-BIMA-Source-Version']=previous['version'];response.headers['Cache-Control']='private, no-store'
        return response

    @app.get('/bima-hybrid/raw.xlsx')
    def bima_hybrid_raw_export():
        if not model.enabled():return jsonify(ok=False,error='Sumber gabungan belum diaktifkan.'),503
        rows=effective_rows(store,['WFM'])
        if rows is None:return jsonify(ok=False,error='Snapshot gabungan belum tersedia.'),503
        book=Workbook(write_only=True);sheet=book.create_sheet('BIMA')
        def cells(values):
            for value in values:
                cell=WriteOnlyCell(sheet,value=str(value or ''));cell.data_type='s';yield cell
        sheet.append(list(cells(model.HEADERS)))
        for row in rows:sheet.append(list(cells(row['raw_object'].get(h,'') for h in model.HEADERS)))
        output=BytesIO();book.save(output)
        return Response(output.getvalue(),mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename="BIMA-Hybrid.xlsx"','Cache-Control':'private, no-store'})
