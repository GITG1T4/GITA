"""Deterministic UI contracts. No IO, inferred mapping, or compliance penalties."""
from math import ceil


def positive_int(value, default=25, maximum=100):
    try:
        return min(max(1, int(value)), maximum)
    except (ValueError, TypeError):
        return default


def paginate(rows, page=None, per_page=None):
    size = positive_int(per_page)
    pages = max(1, ceil(len(rows) / size))
    current = min(positive_int(page, 1, 100000), pages)
    return rows[(current-1)*size:current*size], {
        'page':current, 'per_page':size, 'pages':pages, 'total':len(rows),
        'has_previous':current>1, 'has_next':current<pages}


def activity_state(target, scheduled, actual, evidence, checkin):
    if target.weekday() == 6:
        return False, 'Tidak wajib kegiatan'
    if scheduled in {'L','I','S','C'}:
        return False, 'Tidak wajib kegiatan'
    if scheduled != 'M':
        return None, 'Jadwal belum terverifikasi'
    # Do not silently exempt a planned M when Tactical conflicts: require review.
    if str(actual).upper() in {'LIBUR','IZIN','SAKIT','CUTI'}:
        return None, 'Perbedaan roster/status: perlu verifikasi'
    validation = str(evidence.get('validation_status') or 'NOT_SUBMITTED').upper()
    if validation == 'VALID':
        return True, 'Hadir · evidence valid'
    if validation == 'REJECTED':
        return True, 'Evidence ditolak'
    if checkin.get('absence_reason') or evidence.get('absence_reason'):
        return True, 'Tidak hadir · alasan tercatat'
    if validation not in {'NOT_SUBMITTED',''}:
        return True, 'Menunggu validasi evidence'
    if checkin.get('checked_in_at'):
        return True, 'Hadir · belum mengirim evidence'
    return True, 'Belum melaporkan kegiatan'
