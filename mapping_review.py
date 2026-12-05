"""Verified identity, scope and optimistic revisions for master mapping review."""
from dataclasses import dataclass
import hashlib,json,re,uuid

STOS={'SA PALANGKARAYA':{'KKN','KRI','KSO','PLK','PYM'},'SA MUARA TEWEH':{'KKP','PPS'}}
FIELDS={'sto','job_id_real'}

class Conflict(ValueError):pass


def area(value):
    key=re.sub(r'[^A-Z]','',str(value or '').upper())
    return {'PALANGKARAYA':'SA PALANGKARAYA','SAPALANGKARAYA':'SA PALANGKARAYA','MUARATEWEH':'SA MUARA TEWEH','SAMUARATEWEH':'SA MUARA TEWEH'}.get(key,'')


def stos(value):
    return set(filter(None,re.split(r'[,;/|\s]+',str(value or '').strip().upper())))


@dataclass(frozen=True)
class Actor:
    uid:str
    role:str
    service_area:str=''
    allowed_stos:frozenset=frozenset()


def resolve_actor(uid,api,store):
    if str(uid)==str(api.get_primary_owner_chat_id()):return Actor(str(uid),'HSA')
    matches=[r for r in store.get_technician_by_telegram_identity(str(uid),'') if r.get('active') and not r.get('archived_at')]
    if len(matches)!=1:raise PermissionError('Identitas harus terhubung ke satu master aktif.')
    person=matches[0];role=str(person.get('job_id_real') or '').strip().upper()
    if role=='HSA':return Actor(str(uid),'HSA')
    sa=area(person.get('service_area'));scope=stos(person.get('sto'))
    if role!='KORLAP' or not sa or not scope or not scope <= STOS[sa]:
        raise PermissionError('Role atau cakupan Korlap belum terverifikasi di master.')
    return Actor(str(uid),'KORLAP',sa,frozenset(scope))


def revision(tech):
    data={k:str(tech.get(k) or '') for k in ['id','service_area','sto','job_id_real','active','archived_at','updated_at']}
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def authorize(actor,tech,field=None,value=None):
    if not tech or not tech.get('active') or tech.get('archived_at'):raise PermissionError('Master tidak aktif atau tidak ditemukan.')
    if str(tech.get('job_id_real') or '').strip().upper() in {'HSA','KORLAP','ADMIN','OWNER','OWNER_UTAMA'}:raise PermissionError('Akun pengelola tidak diubah melalui mapping teknisi.')
    if actor.role=='HSA':return
    current=stos(tech.get('sto'));sa=area(tech.get('service_area'))
    if actor.role!='KORLAP' or sa!=actor.service_area or not current or not current<=actor.allowed_stos:
        raise PermissionError('Teknisi berada di luar cakupan Korlap; mapping kosong memerlukan HSA.')
    if field=='sto' and not stos(value)<=actor.allowed_stos:raise PermissionError('STO tujuan berada di luar cakupan Korlap.')


def token(value):
    try:return str(uuid.UUID(str(value)))
    except (ValueError,TypeError,AttributeError):raise ValueError('ID pengiriman tidak valid.')


def proposal(data,actor,tech):
    field=str(data.get('field') or '')
    if field not in FIELDS:raise ValueError('Hanya STO dan Real Job yang dapat diusulkan.')
    value=' '.join(str(data.get('value') or '').strip().upper().split())
    if field=='sto':
        desired=stos(value);sa=area(tech.get('service_area'))
        if not sa or not desired or not desired<=STOS[sa]:raise ValueError('STO harus sesuai Service Area master yang terverifikasi.')
        value='/'.join(sorted(desired))
    elif not re.fullmatch(r'TEKNISI_[A-Z0-9_]{2,60}',value) or value in {'TIDAK DIKETAHUI','BELUM MAPPING'}:
        raise ValueError('Real Job wajib berupa label TEKNISI_ yang terverifikasi; role pengelola tidak dapat diusulkan.')
    reason=str(data.get('reason') or '').strip();evidence=str(data.get('evidence') or '').strip()
    if not 5<=len(reason)<=1000 or not 5<=len(evidence)<=2000:raise ValueError('Alasan dan sumber pembanding wajib diisi (minimal 5 karakter).')
    authorize(actor,tech,field,value)
    if (field=='sto' and stos(value)==stos(tech.get(field))) or value==str(tech.get(field) or ''):raise ValueError('Usulan sama dengan nilai master.')
    if data.get('revision')!=revision(tech):raise Conflict('Master berubah. Periksa ulang sebelum mengusulkan.')
    return dict(field=field,value=value,reason=reason,evidence=evidence,request_id=token(data.get('request_id')))
