"""Shared presentation rules for dispatch web and Telegram; no network side effects."""
from html import escape

CATEGORIES = ("INDIHOME", "INDIBIZ", "ORBIT", "MO", "PDA", "PERLU VALIDASI")

METRICS = ("saldo", "unassigned", "assigned", "accepted", "otw", "on_site", "in_progress", "kendala", "done_ahr", "ps")


def unique_orders(rows):
    result = {}
    for row in rows:
        identity = row.get("canonical_order_id") or row.get("order_key") or row.get("id")
        if identity is None:
            raise ValueError("Order tanpa identitas")
        result.setdefault(str(identity), row)
    return list(result.values())


def summarize_dispatch(active, completed):
    """Same population for category cards, STO totals and technician PS totals."""
    completed = unique_orders(completed)
    completed_ids = {str(r.get("canonical_order_id") or r.get("order_key") or r.get("id")) for r in completed}
    active = [r for r in unique_orders(active) if str(r.get("canonical_order_id") or r.get("order_key") or r.get("id")) not in completed_ids]
    cards = {category: dict(category=category, **dict.fromkeys(METRICS, 0)) for category in CATEGORIES}
    detail = {}
    technicians = {}
    status_keys = {'ASSIGNED':'assigned','ACCEPTED':'accepted','OTW':'otw','ON_SITE':'on_site',
                   'PROGRESS':'in_progress','AHR_DONE':'done_ahr','BLOCKED':'kendala','QUEUE':'kendala','REJECTED':'kendala'}
    for is_completed, rows in ((False, active), (True, completed)):
        for row in rows:
            category = classify_order(row)
            sa = str(row.get('service_area') or 'BELUM TERDETEKSI')
            if sa.upper().replace(' ', '') in {'SAMUARATEWEH', 'SAMUARATAWEH'}:
                sa = 'SA MUARA TEWEH'
            row['service_area'] = sa
            sto = row.get('sto2') or row.get('sto') or 'BELUM TERDETEKSI'
            bucket = detail.setdefault((sa, sto, category), dict(service_area=sa, sto=sto,
                order_prefix=category, order_category=category, **dict.fromkeys(METRICS, 0)))
            metric = 'ps' if is_completed else status_keys.get(str(row.get('assignment_status') or '').upper(), 'unassigned')
            for target in (cards[category], bucket):
                target[metric] += 1
                if not is_completed:
                    target['saldo'] += 1
            if is_completed:
                nik = str(row.get('canonical_technician_nik') or '')
                tech = technicians.setdefault((sa, nik), dict(service_area=sa, technician_nik=nik,
                    technician_name=row.get('canonical_technician_name') or 'TEKNISI BELUM TERIDENTIFIKASI', ps=0))
                tech['ps'] += 1
    sto_totals = {}
    for row in detail.values():
        total = sto_totals.setdefault((row['service_area'], row['sto']), dict(service_area=row['service_area'], sto=row['sto'], **dict.fromkeys(METRICS, 0)))
        for key in METRICS:
            total[key] += row[key]
    summary = dict(total_orders=len(active), unassigned=sum(c['unassigned'] for c in cards.values()),
        ahr_done=sum(c['done_ahr'] for c in cards.values()), needs_followup=sum(c['kendala'] for c in cards.values()), ps_today=len(completed))
    return dict(active=active, completed=completed, cards=list(cards.values()), summary=summary,
                sto=list(sto_totals.values()), categories=list(detail.values()), technicians=list(technicians.values()))


def classify_order(row):
    product = str(row.get("product") or "").strip().upper()
    prefix = str(row.get("order_prefix") or "").strip().upper()
    # Only explicit source product labels qualify; prefix SC alone is not proof.
    if product in {"INDIBIZ", "ORBIT"}:
        return product
    if prefix in {"MO", "PDA"}:
        return prefix
    if prefix == "AO" and product == "INDIHOME":
        return "INDIHOME"
    return "PERLU VALIDASI"


def build_dispatch_report(rows, *, report_time, events_by_order=None):
    """Render a supplied complete snapshot. Caller owns scope and pagination.

    Events must contain recorded `at` and `status` labels in display order.
    No synthetic transitions or elapsed times are inferred from final status.
    """
    events_by_order = events_by_order or {}
    groups = {}
    seen = set()
    for row in rows:
        identity = row.get("canonical_order_id") or row.get("order_key") or row.get("id")
        if identity is None:
            raise ValueError("Order tanpa identitas tidak boleh masuk laporan")
        identity = str(identity)
        if identity in seen:
            continue
        seen.add(identity)
        status = str(row.get("assignment_status") or "UNASSIGNED").upper()
        unassigned = status == "UNASSIGNED" or not row.get("main_technician_nik")
        key = None if unassigned else str(row["main_technician_nik"])
        groups.setdefault(key, []).append((identity, row))
    lines = ["POSISI PEKERJAAN", str(report_time), ""]
    for nik in sorted(groups, key=lambda value: (value is None, value or "")):
        items = groups[nik]
        name = items[0][1].get("main_technician_name") or "NAMA BELUM TERSEDIA"
        lines += [f"{name} · NIK {nik}" if nik else "BELUM ASSIGN / TEKNISI BELUM TERIDENTIFIKASI"]
        for identity, row in items:
            if nik:
                lines.append(f"Telegram utama: {row.get('main_technician_username') or 'Belum terdaftar'}")
                lines.append(f"Partner: {row.get('partner_technician_name') or 'Solo'}")
                if row.get('partner_technician_name'):
                    lines.append(f"Telegram partner: {row.get('partner_technician_username') or 'Belum terdaftar'}")
            lines += [str(row.get("order_code") or identity),
                      f"{classify_order(row)} · Jenis: {row.get('order_prefix') or '-'} · STO: {row.get('sto2') or row.get('sto') or '-'}",
                      f"Status: {row.get('assignment_status') or 'UNASSIGNED'}"]
            events = events_by_order.get(identity, [])
            recorded = [f"{event['at']} {event['status']}" for event in events if event.get('at') and event.get('status')]
            lines.append(" → ".join(recorded) if recorded else "Riwayat progres belum tersedia")
            lines.append("")
    lines.append(f"Total order unik: {len(seen)}")
    return "<pre>" + escape("\n".join(lines)) + "</pre>"
