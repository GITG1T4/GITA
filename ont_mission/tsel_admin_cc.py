from collections import Counter
from pathlib import Path

from openpyxl import load_workbook

from .tsel import InvalidWorkbook, normalized, number, timestamp, validate_archive

SOURCE = {0: 'nd', 12: 'msisdn_recommendation', 13: 'latlong', 22: 'fa_address',
          31: 'nama_agent', 33: 'Tiket Dsc', 34: 'Tiket Insera', 35: 'Status'}
CALLS = {
    'rna': ('Not Contacted', '', 'RNA', 'Belum Berhasil Dihubungi', 'CALL ULANG'),
    'notcontactedtidaksetuju': ('Not Contacted', 'Tidak Setuju', '', 'Tidak Berminat', 'UPDATE KENDALA'),
    'tidakbisadihubungi': ('Not Contacted', '', 'Tidak Bisa Dihubungi', 'Belum Berhasil Dihubungi', 'CALL ULANG'),
    'notcontacted': ('Not Contacted', '', '', 'Belum Berhasil Dihubungi', 'CALL ULANG'),
    'setuju': ('Contacted', 'Setuju', '', 'Berminat', 'KONFIRMASI JADWAL'),
    'tidaksetuju': ('Contacted', 'Tidak Setuju', '', 'Tidak Berminat', 'JANGAN DISPATCH'),
}


def cell_text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


CONFLICT = object()
FOLLOW = {0: 'No. Internet', 12: 'MSISDN', 13: 'Lat / Long', 31: 'Nama Agent',
          33: 'No. Tiket DSC', 34: 'No. Tiket Insera', 23: 'Alasan',
          9: 'Hasil Call', 10: 'Note Not Contacted', 11: 'Hasil Caring'}


def source_rows(sheets, counts):
    match = None
    for sheet in sheets:
        for line, header in enumerate(sheet.iter_rows(max_row=30, values_only=True), 1):
            names = [normalized(v) for v in header]
            for schema in (FOLLOW, SOURCE):
                if not all(normalized(title) in names for title in schema.values()):
                    continue
                if match:
                    raise InvalidWorkbook('ADMIN_CC_AMBIGUOUS_HEADERS')
                fields = dict(schema)
                if schema is FOLLOW and 'updatedat' in names:
                    fields[17] = 'Updated At'
                if schema is SOURCE and 'alasan' in names:
                    fields[23] = 'Alasan'
                cols = {}
                for target, title in fields.items():
                    if names.count(normalized(title)) != 1:
                        raise InvalidWorkbook('ADMIN_CC_DUPLICATE_HEADER')
                    cols[target] = names.index(normalized(title))
                # The original 36-column export has free text in X.
                if schema is SOURCE and 23 not in cols and all(i == j for i, j in cols.items()):
                    cols[23] = 23
                match = sheet, line, cols, schema
                break
            if match and match[0] is sheet:
                break
    if not match:
        raise InvalidWorkbook('ADMIN_CC_HEADERS_MISMATCH')
    sheet, line, cols, schema = match
    for row in sheet.iter_rows(min_row=line + 1, values_only=True):
        mapped = [''] * 36
        for target, source in cols.items():
            value = row[source] if source < len(row) else None
            if isinstance(value, str) and value.lstrip().startswith('='):
                raise InvalidWorkbook('FORMULA_IN_SOURCE')
            mapped[target] = value
        if schema is SOURCE:
            yield mapped
            continue
        call, note, decision = (normalized(cell_text(mapped[i])) for i in (9, 10, 11))
        if (call, note, decision) == ('contacted', 'nomortidakdapatdihubungi', ''):
            # Contradictory source. Keep the key for duplicate checks, skip all writes.
            counts['conflicting_call_skipped'] += 1
            mapped[35] = CONFLICT
            yield mapped
            continue
        if (call,note,decision)==('notcontacted','rnaringnotanswer',''): mapped[35]='RNA'
        elif call == 'notcontacted' and decision == 'tidaksetuju': mapped[35] = 'Not Contacted Tidak Setuju'
        elif call == 'notcontacted' and note in {'tidakbisadihubungi','nomortidakdapatdihubungi'} and not decision: mapped[35]='Tidak Bisa Dihubungi'
        elif (call,note,decision)==('notcontacted','',''): mapped[35]='Not Contacted'
        elif call=='contacted' and not note and decision in ('setuju','tidaksetuju'): mapped[35]=decision
        elif call or note or decision: raise InvalidWorkbook('ADMIN_CC_CALL_STATUS_UNKNOWN')
        yield mapped


def follow_up_rows(sheet):
    return source_rows([sheet], Counter())


def plan_admin_cc(path, current, tactical):
    validate_archive(path)
    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    counts = Counter()
    changes = []
    index = {}
    for row_number, row in enumerate(current, 6):
        if not row or not row[0]:
            continue
        key = number(row[0])
        if key in index:
            raise ValueError('DUPLICATE_SNAPSHOT_KEY')
        index[key] = (row_number, [*row, *([''] * (26 - len(row)))])
    seen = set()
    try:
        for row in source_rows(book.worksheets, counts):
            if not any(v not in (None, '') for v in row):
                continue
            try:
                key = number(row[0])
            except InvalidWorkbook:
                counts['invalid_nd'] += 1
                continue
            if key in seen:
                raise InvalidWorkbook('DUPLICATE_ADMIN_CC_KEY')
            seen.add(key)
            if key not in index or key not in tactical:
                counts['unmatched'] += 1
                continue
            counts['matched'] += 1
            if row[35] is CONFLICT:
                continue
            if any(isinstance(row[col], str) and row[col].lstrip().startswith('=') for col in SOURCE):
                raise InvalidWorkbook('FORMULA_IN_SOURCE')
            row_no, old = index[key]
            if old[16] and (not row[17] or timestamp(row[17]) < timestamp(old[16])):
                counts['protected_newer_or_undated'] += 1
                continue
            desired = {}
            for old_col, source_col in ((5, 12), (7, 22), (9, 13), (15, 23), (19, 34), (20, 33)):
                value = cell_text(row[source_col])
                if value and not cell_text(old[old_col - 1]):
                    desired[old_col] = value
            raw = cell_text(row[35])
            if raw:
                if normalized(raw) not in CALLS:
                    raise InvalidWorkbook('ADMIN_CC_CALL_STATUS_UNKNOWN')
                call, decision, note, result, action = CALLS[normalized(raw)]
                counts['calling_rows'] += 1
                if old[22] and old[22] != result:
                    counts['protected_existing_result'] += 1
                elif not old[22]:
                    status = tactical[key]
                    action = {'close': 'WO TELAH SELESAI', 'complete': 'WO TELAH SELESAI',
                              'kendala': 'TINDAK LANJUT KENDALA'}.get(status, action)
                    if ((old[11] and old[11] != call) or (old[12] and old[12] != decision)
                            or (old[13] and old[13] != note)
                            or (old[23] and old[23] not in ('BELUM DICALL', action))):
                        counts['protected_existing_result'] += 1
                        continue
                    desired.update({12: call, 23: result, 24: action})
                    if decision:
                        desired[13] = decision
                    if note and not old[13]:
                        desired[14] = note
                    agent = cell_text(row[31])
                    if agent and not old[15]:
                        desired[16] = agent
                    if row[17]:
                        timestamp(row[17])
                        desired[17] = cell_text(row[17])
                    counts[result] += 1
            if desired:
                desired[26] = Path(path).name
                for col, new in desired.items():
                    previous = old[col - 1]
                    if isinstance(previous, str) and previous.startswith('='):
                        raise InvalidWorkbook('SNAPSHOT_CELL_HAS_FORMULA')
                    if previous != new:
                        changes.append((row_no, col, previous, new))
    finally:
        book.close()
    return changes, dict(counts)
