"""Pure HMAC contract for draft n8n jobs; no live API is registered here."""
import hashlib,hmac,json,re,time

KINDS={'tactical.fetch','tsel.import','report.progress','exceptions.scan'}


def verify(body,headers,key,expected_kind,claim_nonce,now=None):
    """claim_nonce must atomically persist a nonce once before accepting any job."""
    now=now or time.time()
    if expected_kind not in KINDS or len(key)<32 or len(body)>4096:raise ValueError('AUTH_CONFIG_OR_BODY')
    stamp=headers.get('X-ONT-Timestamp','');nonce=headers.get('X-ONT-Nonce','');signature=headers.get('X-ONT-Signature','')
    if not stamp.isdigit() or abs(now-int(stamp))>120 or not re.fullmatch(r'[a-f0-9-]{36}',nonce):
        raise ValueError('AUTH_EXPIRED_OR_NONCE')
    message='\n'.join(('POST','/api/ont/jobs',stamp,nonce,hashlib.sha256(body).hexdigest()))
    expected=hmac.new(key.encode(),message.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected,signature):raise ValueError('AUTH_SIGNATURE')
    try:data=json.loads(body)
    except (ValueError,UnicodeError):raise ValueError('AUTH_BODY') from None
    if not isinstance(data,dict) or set(data)-{'kind','scope','request_id','file_id'} or data.get('kind')!=expected_kind:
        raise ValueError('AUTH_SCOPE')
    if data.get('scope') not in {'Branch','Palangkaraya','Muara Teweh'}:raise ValueError('AUTH_SCOPE')
    if not isinstance(data.get('request_id'),str) or not 1<=len(data['request_id'])<=100:raise ValueError('AUTH_REQUEST_ID')
    if expected_kind=='tsel.import' and not re.fullmatch(r'[A-Za-z0-9_-]{16,200}',data.get('file_id','')):
        raise ValueError('AUTH_PRIVATE_FILE_ID_REQUIRED')
    if not claim_nonce(nonce,int(stamp)):raise ValueError('AUTH_REPLAY')
    return data
