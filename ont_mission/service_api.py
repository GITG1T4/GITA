"""Signed n8n metadata intake, OFF unless explicitly installed; no job execution here."""
from flask import Blueprint,abort,jsonify,request
from .service_auth import verify,KINDS


def blueprint(queue,keys,enabled=False):
    bp=Blueprint('ont_service_queue',__name__)

    @bp.post('/api/ont/jobs')
    def submit():
        if not enabled:abort(404)
        if not request.is_secure:abort(403)
        if request.mimetype!='application/json' or not request.content_length or request.content_length>4096:abort(400)
        body=request.get_data(cache=False)
        # Kind is untrusted until signature+scope validation succeeds.
        import json
        try:
            kind=json.loads(body).get('kind')
            if kind not in KINDS or kind not in keys:raise ValueError('AUTH_SCOPE')
            data=verify(body,request.headers,keys[kind],kind,lambda n,s:queue.claim_nonce(n,s,kind))
            result=queue.enqueue(kind,data['request_id'],data['scope'],0,{k:v for k,v in data.items() if k=='file_id'})
        except (ValueError,TypeError,AttributeError):
            return jsonify(ok=False,error='QUEUE_REQUEST_REJECTED'),403
        except Exception:
            return jsonify(ok=False,error='QUEUE_UNAVAILABLE'),503
        response=jsonify(ok=True,**result);response.status_code=202;response.headers['Cache-Control']='no-store'
        return response
    return bp
