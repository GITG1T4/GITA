"""Authenticated context and status actions for the compact report assignment dialog."""
from flask import jsonify,request,session
import secrets


def register(app,store,actor,log_action):
    from assignment_attendance import register as register_attendance
    register_attendance(app,store)
    @app.get('/api/bima-kpro-report/<int:work_order_id>/assignment-context')
    def popup_assignment_context(work_order_id):
        order=store.get_work_order_detail(work_order_id)
        if not order:return jsonify(ok=False,error='Order tidak ditemukan.'),404
        team=order.get('active_assignment') or {}
        session.setdefault('release_assignment_csrf',secrets.token_urlsafe(32))
        terminal={'PS','COMPWORK','COMPLETE','COMPLETED','DONE','CANCELLED','CANCLWORK'}
        def date_text(value):return value.isoformat() if hasattr(value,'isoformat') else str(value or '')
        response=jsonify(ok=True,order={
            'id':work_order_id,'order':order.get('order_code') or order.get('sc_order') or order.get('wonum'),
            'sto':order.get('sto2'),'customer':order.get('customer_name'),
            'location':order.get('area') or order.get('customer_address'),
            'manja':date_text(order.get('booking_date') or order.get('tgl_manja')),
            'coordinates':order.get('coordinates'),
        },assignment={k:team.get(k) for k in ['id','main_technician_id','partner_technician_id','priority','note','status']},
          target_date=date_text(team.get('target_date')),
          release_csrf=session['release_assignment_csrf'],
          can_release=bool(team.get('id')) and str(team.get('status') or '').upper() not in terminal
            and str(order.get('kpro_status') or '').upper() not in terminal)
        response.headers['Cache-Control']='private, no-store'
        return response

    @app.post('/api/bima-kpro-report/<int:work_order_id>/field-update')
    def popup_assignment_field_update(work_order_id):
        order=store.get_work_order_detail(work_order_id)
        if not order:return jsonify(ok=False,error='Order tidak ditemukan.'),404
        team=order.get('active_assignment') or {}
        if not team:return jsonify(ok=False,error='Order belum memiliki assignment aktif.'),409
        expected=request.form.get('assignment_id','')
        if not expected.isdigit() or int(expected)!=int(team['id']):
            return jsonify(ok=False,error='Assignment berubah. Tutup dan buka kembali form.'),409
        status=request.form.get('status_code','').strip().upper()
        if status not in {'PROGRESS','BLOCKED','AHR_DONE'}:
            return jsonify(ok=False,error='Status lapangan tidak valid.'),400
        try:
            store.insert_work_order_update(int(team['id']),status_code=status,note=request.form.get('note',''),
                raw_payload={'source':'web_admin','actor':actor()})
        except (ValueError,RuntimeError) as exc:return jsonify(ok=False,error=str(exc)),409
        log_action('WORK_ORDER_ADMIN_UPDATE','SUCCESS',f'work_order_id={work_order_id}; assignment_id={team["id"]}; status={status}')
        return jsonify(ok=True,status=status)
