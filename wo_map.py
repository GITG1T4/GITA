"""Authenticated WO map, manually maintained origins and on-demand road routes.

No device geolocation is requested or collected. Customer coordinates are sent
to FOSSGIS only when an authenticated operator explicitly requests a route.
"""
import hashlib
import json
import math
import secrets
from datetime import date, datetime
from zoneinfo import ZoneInfo

import requests
from flask import jsonify, render_template, request, session
from psycopg import sql

TZ = ZoneInfo('Asia/Jakarta')
STOS = {'PLK', 'PYM', 'KRI', 'KSO', 'KKN', 'AMP', 'BNT', 'PPS', 'MTW', 'KKP', 'PRC', 'TML'}
ROUTER = 'https://routing.openstreetmap.de/routed-car/route/v1/driving/'


def point(lat, lon):
    if isinstance(lat, bool) or isinstance(lon, bool):
        raise ValueError('Koordinat harus berupa angka.')
    a, b = float(lat), float(lon)
    if not math.isfinite(a) or not math.isfinite(b) or not (-11.5 <= a <= 6.5 and 94 <= b <= 142):
        raise ValueError('Koordinat harus berada di Indonesia. Periksa urutan latitude dan longitude.')
    return round(a, 6), round(b, 6)


def coordinates(store, raw):
    # Reuse the exact KPRO installation/retag fields used by the WO detail page.
    a, b = store._work_order_coordinates(raw or {})
    try:
        return point(a, b)
    except (ValueError, TypeError):
        return None


def migrate(store):
    """Explicit deployment migration, never executed by a web request."""
    schema = sql.Identifier(store._schema_name())
    with store._connect() as conn, conn.cursor() as cur:
        for statement in [
            '''CREATE TABLE IF NOT EXISTS {}.wo_map_origins (
                origin_key text PRIMARY KEY, latitude double precision NOT NULL,
                longitude double precision NOT NULL, revision integer NOT NULL DEFAULT 1,
                updated_by text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now())''',
            '''CREATE TABLE IF NOT EXISTS {}.wo_map_origin_audit (
                id bigserial PRIMARY KEY, origin_key text NOT NULL, before_value jsonb,
                after_value jsonb NOT NULL, actor text NOT NULL, created_at timestamptz NOT NULL DEFAULT now())''',
            '''CREATE TABLE IF NOT EXISTS {}.wo_map_route_cache (
                cache_key text PRIMARY KEY, payload jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now())''',
            '''CREATE TABLE IF NOT EXISTS {}.wo_map_route_gate (
                id integer PRIMARY KEY CHECK(id=1), requested_at timestamptz NOT NULL)''',
        ]:
            cur.execute(sql.SQL(statement).format(schema))


def rows(cur):
    return [dict(zip([d.name for d in cur.description], r)) for r in cur.fetchall()]


def catalog(store):
    # Return only dispatch-relevant identity, never Telegram IDs or master raw payload.
    techs = []
    for t in store.fetch_active_technicians():
        if t.get('archived_at'):
            continue
        techs.append({k: t.get(k) for k in ('id', 'nik', 'full_name', 'sto', 'service_area')})
    origins = [{'key': 'tech:' + str(t['id']), 'label': 'Basecamp ' + t['full_name'],
                'kind': 'basecamp', 'technician_id': t['id'], 'sto': t.get('sto')} for t in techs]
    origins += [{'key': 'sto:' + s, 'label': 'STO ' + s, 'kind': 'sto', 'sto': s} for s in sorted(STOS)]
    with store._connect() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL('SELECT origin_key,latitude,longitude,revision,updated_at FROM {}.wo_map_origins').format(sql.Identifier(store._schema_name())))
        saved = {r['origin_key']: r for r in rows(cur)}
    for o in origins:
        o.update(saved.get(o['key'], {}))
        o.setdefault('revision', 0)
    from technician_location import locations
    live=locations(store)
    origins += [r for r in live if r['fresh']]
    return techs, origins


def snapshot(store, target, mode='active'):
    if mode not in {'active', 'ps'}:
        raise ValueError('Status tidak valid.')
    from popup_assignment import assignment_join
    schema = store._schema_name()
    condition = sql.SQL("co.final_status IN ('STARTWORK','WAPPR') AND (co.re_at IS NULL OR co.re_at::date<=%s)") if mode == 'active' else sql.SQL("co.final_status='COMPWORK' AND co.ps_at::date=%s")
    query = sql.SQL('''WITH selected AS (
        SELECT * FROM {s}.reporting_canonical_orders co WHERE {condition}
        AND (co.service_area IN ('SA PALANGKARAYA','SA MUARA TEWEH')
          OR upper(replace(co.service_area,' ',''))='SAMUARATAWEH')
        ORDER BY co.re_at DESC NULLS LAST,co.canonical_order_id LIMIT 2001)
        SELECT co.canonical_order_id,co.work_order_no,co.sto,co.service_area,
               co.final_status,co.schedule_at,co.refreshed_at,
               web_team.web_work_order_id AS id,web_team.web_technician AS technician,
               web_team.web_technician_niks AS technician_niks,
               web_team.web_field_status AS field_status,w.kpro_raw
        FROM selected co {team}
        LEFT JOIN {s}.work_orders w ON w.id=web_team.web_work_order_id
    ''').format(s=sql.Identifier(schema), condition=condition,
                team=assignment_join(schema, sql.SQL('co.canonical_order_id'), sql.SQL('co.work_order_no')))
    with store._connect() as conn, conn.cursor() as cur:
        cur.execute('SET LOCAL statement_timeout = 12000')
        cur.execute(query, (target,))
        data = rows(cur)
    truncated = len(data) > 2000
    data = data[:2000]
    for r in data:
        r['coordinates'] = coordinates(store, r.pop('kpro_raw', None))
        r['technician'] = r['technician'] or 'Belum di-assign'
        r['technician_niks'] = r['technician_niks'] or []
        r['field_status'] = r['field_status'] or 'UNASSIGNED'
    techs, origins = catalog(store)
    return dict(orders=data, technicians=techs, origins=origins, truncated=truncated,
                mapped=sum(bool(r['coordinates']) for r in data), total=len(data),
                date=target.isoformat(), mode=mode, timezone='Asia/Jakarta',
                note='WO aktif memakai status terkini, lintas tanggal RE sampai tanggal pilihan. PS memakai tanggal PS pilihan.')


class RouteBusy(Exception):
    pass


def road_route(store, origin, destination, fetch=requests.get):
    start, end = point(*origin), point(*destination)
    key = hashlib.sha256(json.dumps(['fossgis-car-v1', start, end]).encode()).hexdigest()
    s = sql.Identifier(store._schema_name())
    with store._connect() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL("SELECT payload FROM {}.wo_map_route_cache WHERE cache_key=%s AND created_at>now()-interval '7 days'").format(s), (key,))
        cached = cur.fetchone()
        if cached:
            return dict(cached[0], cached=True)
        # Transaction-scoped cross-worker lock and persistent cooldown. No mass routing.
        cur.execute('SELECT pg_try_advisory_xact_lock(726441102)')
        if not cur.fetchone()[0]:
            raise RouteBusy('Layanan rute sedang dipakai. Coba lagi beberapa detik.')
        cur.execute(sql.SQL("SELECT requested_at>clock_timestamp()-interval '2 seconds' FROM {}.wo_map_route_gate WHERE id=1").format(s))
        recent = cur.fetchone()
        if recent and recent[0]:
            raise RouteBusy('Tunggu dua detik sebelum menghitung rute berikutnya.')
        cur.execute(sql.SQL('INSERT INTO {}.wo_map_route_gate VALUES(1,clock_timestamp()) ON CONFLICT(id) DO UPDATE SET requested_at=excluded.requested_at').format(s))
        # Persist the rate gate even if the external request fails. Keep the
        # transaction lock until the bounded network request has finished.
        error = None
        try:
            url = ROUTER + f'{start[1]},{start[0]};{end[1]},{end[0]}'
            response = fetch(url, params={'overview': 'simplified', 'geometries': 'geojson', 'steps': 'false', 'radiuses': '1000;1000'},
                             headers={'User-Agent': 'SA-Palangkaraya-WOMap/1.0 (https://sa-palangkaraya.telkomakses-borneo.id)'}, timeout=(4, 12))
            response.raise_for_status()
            body = response.json()
            if body.get('code') != 'Ok' or not body.get('routes'):
                raise ValueError('Tidak ditemukan rute jalan. Periksa koordinat dan akses jalan.')
            route = body['routes'][0]
            distance, duration = float(route['distance']), float(route['duration'])
            geometry = route['geometry']
            if not math.isfinite(distance + duration) or distance < 0 or duration < 0 or geometry.get('type') != 'LineString':
                raise ValueError('Jawaban layanan rute tidak valid.')
            result = dict(distance_m=distance, duration_s=duration, geometry=geometry,
                          source='OSRM / FOSSGIS · OpenStreetMap', traffic=False,
                          calculated_at=datetime.now(TZ).isoformat(), cached=False)
            cur.execute(sql.SQL('INSERT INTO {}.wo_map_route_cache(cache_key,payload) VALUES(%s,%s::jsonb) ON CONFLICT(cache_key) DO UPDATE SET payload=excluded.payload,created_at=now()').format(s), (key, json.dumps(result)))
            # Bounded cleanup, not a growing request log.
            cur.execute(sql.SQL("DELETE FROM {}.wo_map_route_cache WHERE cache_key IN (SELECT cache_key FROM {}.wo_map_route_cache WHERE created_at<now()-interval '7 days' LIMIT 50)").format(s,s))
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            error = exc
    if error:
        raise ValueError('Rute jalan belum tersedia. Periksa titik atau coba lagi; jarak tidak diganti dengan garis lurus.') from error
    return result


def register(app, store, context_builder, date_parser, admin_username):
    def authenticated():
        if session.get('web_authenticated') is not True:
            raise PermissionError('Silakan login web SA.')

    def guard(fn):
        try:
            authenticated()
            return jsonify(ok=True, **fn())
        except PermissionError as exc:
            return jsonify(ok=False, error=str(exc)), 403
        except RouteBusy as exc:
            return jsonify(ok=False, error=str(exc)), 429
        except (ValueError, TypeError) as exc:
            return jsonify(ok=False, error=str(exc)), 400
        except Exception:
            app.logger.exception('WO map request failed')
            return jsonify(ok=False, error='Data peta belum tersedia. Coba kembali.'), 503

    def payload():
        if request.mimetype != 'application/json' or (request.content_length or 0) > 4096:
            raise ValueError('Permintaan tidak valid.')
        token = session.get('wo_map_csrf')
        if not token or not secrets.compare_digest(token, request.headers.get('X-CSRF-Token', '')):
            raise PermissionError('Sesi berubah. Muat ulang halaman peta.')
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('Permintaan tidak valid.')
        return data

    @app.get('/peta-wo')
    def wo_map_page():
        authenticated()
        session.setdefault('wo_map_csrf', secrets.token_urlsafe(32))
        return render_template('wo_map.html', **context_builder(date_parser(request.args.get('date'))),
                               map_csrf=session['wo_map_csrf'], map_can_edit=session.get('web_username') == admin_username)

    @app.get('/api/wo-map')
    def wo_map_data():
        def read():
            target = date.fromisoformat(request.args.get('date') or datetime.now(TZ).date().isoformat())
            if target > datetime.now(TZ).date():
                raise ValueError('Tanggal tidak boleh melewati hari ini.')
            return snapshot(store, target, request.args.get('mode', 'active'))
        return guard(read)

    @app.post('/api/wo-map/origin')
    def wo_map_origin_save():
        def save():
            data = payload()
            if not admin_username or session.get('web_username') != admin_username:
                raise PermissionError('Hanya admin web SA yang dapat mengubah koordinat basecamp/STO.')
            _, origins = catalog(store)
            key = str(data.get('key') or '')
            if key not in {o['key'] for o in origins if o['kind'] in {'basecamp','sto'}}:
                raise ValueError('Teknisi/STO tidak aktif atau tidak ditemukan.')
            lat, lon = point(data.get('latitude'), data.get('longitude'))
            revision = data.get('revision')
            if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
                raise ValueError('Versi titik tidak valid.')
            s = sql.Identifier(store._schema_name())
            with store._connect() as conn, conn.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('wo-map:' + key,))
                cur.execute(sql.SQL('SELECT latitude,longitude,revision FROM {}.wo_map_origins WHERE origin_key=%s FOR UPDATE').format(s), (key,))
                old = cur.fetchone()
                if (old[2] if old else 0) != revision:
                    raise ValueError('Koordinat sudah diubah operator lain. Muat ulang sebelum menyimpan.')
                cur.execute(sql.SQL('INSERT INTO {}.wo_map_origins(origin_key,latitude,longitude,updated_by) VALUES(%s,%s,%s,%s) ON CONFLICT(origin_key) DO UPDATE SET latitude=excluded.latitude,longitude=excluded.longitude,revision=wo_map_origins.revision+1,updated_by=excluded.updated_by,updated_at=now() RETURNING revision').format(s), (key, lat, lon, session['web_username']))
                new_revision = cur.fetchone()[0]
                cur.execute(sql.SQL('INSERT INTO {}.wo_map_origin_audit(origin_key,before_value,after_value,actor) VALUES(%s,%s::jsonb,%s::jsonb,%s)').format(s), (key, json.dumps(old), json.dumps([lat,lon,new_revision]), session['web_username']))
            return dict(revision=new_revision)
        return guard(save)

    @app.post('/api/wo-map/route')
    def wo_map_route():
        def route():
            data = payload()
            ident = data.get('work_order_id')
            if isinstance(ident, bool) or not isinstance(ident, int) or ident <= 0:
                raise ValueError('Pilih WO yang valid.')
            _, origins = catalog(store)
            origin = next((o for o in origins if o['key'] == data.get('origin_key')), None)
            if not origin or origin.get('latitude') is None:
                raise ValueError('Koordinat basecamp/STO belum diisi.')
            order = store.get_work_order_detail(ident)
            if not order:
                raise ValueError('WO tidak ditemukan.')
            if origin.get('kind') == 'live':
                team=order.get('active_assignment') or {}
                if origin['technician_id'] not in {team.get('main_technician_id'),team.get('partner_technician_id')}:
                    raise ValueError('Lokasi live hanya digunakan untuk WO yang di-assign kepada teknisi tersebut.')
            dest = coordinates(store, order.get('kpro_raw'))
            if not dest:
                raise ValueError('WO belum memiliki koordinat yang valid.')
            return dict(route=road_route(store, (origin['latitude'], origin['longitude']), dest))
        return guard(route)

    @app.get('/api/wo-map/live')
    def wo_map_live_locations():
        from technician_location import locations
        return guard(lambda:dict(locations=locations(store)))

    @app.after_request
    def wo_map_private(response):
        if request.path.startswith(('/peta-wo', '/api/wo-map')):
            response.headers['Cache-Control'] = 'private, no-store'
            response.headers['X-Robots-Tag'] = 'noindex, nofollow'
        return response
