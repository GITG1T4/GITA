(function ()
{
    'use strict';

    const byId = (id) => document.getElementById(id);
    const root = byId('technicianProgress');
    const DAY_NAMES = ['Min', 'Sen', 'Sel', 'Rab', 'Kam', 'Jum', 'Sab'];
    const HEAT_LIMIT = 8;
    const LIST_NAME = 'List Replace AI BOT';
    const CATEGORIES = { req_mati: 'Ada tiket & sudah Request Mati', belum: 'Ada tiket, belum Request Mati', total: 'Total ada tiket' };
    const SVG_NS = 'http://www.w3.org/2000/svg';
    const state = { data: null, cabinet: '', person: '', category: 'req_mati' };
    let pendingSummary = null;
    let pendingCarried = null;

    const number = (value) => Number(value || 0).toLocaleString('id-ID');
    const dayOf = (value) => new Date(value + 'T00:00:00');

    function element(tag, className, ...children)
    {
        const node = document.createElement(tag);
        if (className)
        {
            node.className = className;
        }
        node.append(...children.filter((child) => child !== null && child !== undefined).map((child) => (child instanceof Node ? child : String(child))));
        return node;
    }

    function shape(tag, attributes, text)
    {
        const node = document.createElementNS(SVG_NS, tag);
        Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value));
        if (text !== undefined)
        {
            node.textContent = text;
        }
        return node;
    }

    function clock(value)
    {
        return value ? new Intl.DateTimeFormat('id-ID', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' }).format(new Date(value)) : 'belum ada';
    }

    function failureText(failure, fallback)
    {
        return failure.responseJSON?.error || fallback;
    }

    function renderKpis()
    {
        const totals = state.data.ringkas;
        const requests = state.data.request_mati;
        const average = (totals.closed_periode / state.data.hari.length).toLocaleString('id-ID', { maximumFractionDigits: 1 });
        const tickets = state.data.tiket;
        const notes = {
            req_mati: 'Tiket masih open dan kolom L sudah Request Mati',
            belum: 'Tiket masih open, kolom L belum Request Mati',
            total: number(tickets.external) + ' punya External Ticket ID, ' + number(tickets.incident) + ' punya Incident'
        };
        const cards = [
            ['Request Mati sudah dibawa', requests.dibawa, 'Oleh ' + number(requests.teknisi) + ' teknisi'],
            ['Closed hari ini', totals.closed_hari_ini, 'Kemarin ' + number(totals.closed_kemarin)],
            ['Order dibawa (Tactical)', totals.dibawa, 'Oleh ' + number(totals.teknisi_membawa) + ' teknisi, ' + number(totals.dibawa_bertiket) + ' bertiket'],
            ['Closed ' + state.data.hari.length + ' hari', totals.closed_periode, 'Rata-rata ' + average + ' per hari']
        ];
        const draw = ([label, value, note]) => element('div', '', element('span', '', label), element('strong', '', number(value)), element('small', '', note));
        byId('tpTickets').replaceChildren(...Object.keys(CATEGORIES).map((name) => draw([CATEGORIES[name], tickets[name], notes[name]])));
        byId('tpKpis').replaceChildren(...cards.map(draw));
    }

    function renderTrend()
    {
        const days = state.data.tren;
        const host = byId('tpTrend');
        const step = Math.max(days.length > 14 ? 21 : 34, Math.floor((host.clientWidth - 48) / days.length));
        const width = 48 + days.length * step;
        const totals = days.map((day) => day.teknisi + day.lain);
        const interval = Math.max(1, Math.ceil(Math.max(...totals, 4) / 4 / 5) * 5);
        const top = interval * Math.ceil(Math.max(...totals, 1) / interval);
        const y = (value) => 226 - value / top * 190;
        const canvas = shape('svg', { viewBox: '0 0 ' + width + ' 272', width, height: 272, 'aria-hidden': 'true' });
        for (let value = 0; value <= top; value += interval)
        {
            canvas.append(shape('line', { x1: 36, x2: width, y1: y(value), y2: y(value), class: value ? 'tp-gridline' : 'tp-axis' }), shape('text', { x: 28, y: y(value) + 4, 'text-anchor': 'end', class: 'tp-tick' }, value));
        }
        days.forEach((day, index) =>
        {
            const left = 44 + index * step;
            const bar = step * 0.64;
            const middle = left + bar / 2;
            const moment = dayOf(day.tanggal);
            const group = shape('g', {});
            group.append(shape('title', {}, moment.toLocaleDateString('id-ID', { weekday: 'long', day: 'numeric', month: 'long' }) + ': ' + totals[index] + ' closed (' + day.teknisi + ' teknisi, ' + day.lain + ' ACS atau tanpa keterangan)'));
            group.append(shape('rect', { x: left - step * 0.18, y: 20, width: step, height: 206, fill: 'transparent' }));
            if (day.teknisi)
            {
                group.append(shape('rect', { x: left, y: y(day.teknisi), width: bar, height: 226 - y(day.teknisi), class: 'tp-manual' }));
            }
            if (day.lain)
            {
                group.append(shape('rect', { x: left, y: y(totals[index]), width: bar, height: Math.max(1, y(day.teknisi) - y(totals[index]) - 2), class: 'tp-auto' }));
            }
            group.append(shape('text', { x: middle, y: y(totals[index]) - 7, 'text-anchor': 'middle', class: 'tp-value' }, totals[index]));
            group.append(shape('text', { x: middle, y: 245, 'text-anchor': 'middle', class: 'tp-day' }, moment.getDate()));
            if (step >= 28)
            {
                group.append(shape('text', { x: middle, y: 262, 'text-anchor': 'middle', class: 'tp-tick' }, DAY_NAMES[moment.getDay()]));
            }
            canvas.append(group);
        });
        host.setAttribute('aria-label', 'Closed per hari: ' + days.map((day, index) => dayOf(day.tanggal).getDate() + ' ' + totals[index]).join(', '));
        host.replaceChildren(canvas);
        host.scrollLeft = host.scrollWidth;
    }

    function renderRequests()
    {
        const requests = state.data.request_mati;
        const parts = [
            ['Ada tiket open, belum dibawa', requests.siap, 'tp-ready'],
            ['Dibawa teknisi', requests.dibawa, 'tp-carried'],
            ['Tidak ada tiket open', requests.tanpa_tiket, 'tp-waiting'],
            ['Kendala', requests.kendala, 'tp-issue'],
            ['Selesai, menunggu Sheet diubah', requests.selesai, 'tp-done'],
            ['Tidak ada di Tactical', requests.tidak_ditemukan, 'tp-missing']
        ].filter(([, value], index) => value || index < 3);
        const bar = element('div', 'tp-segments');
        bar.setAttribute('aria-hidden', 'true');
        parts.filter(([, value]) => value).forEach(([, value, style]) =>
        {
            const part = element('span', style);
            part.style.flexGrow = value;
            bar.append(part);
        });
        const list = element('dl', 'tp-breakdown', ...parts.map(([label, value, style]) => element('div', '', element('dt', '', element('i', style), label), element('dd', '', number(value)))));
        byId('tpRequestNote').textContent = number(requests.total) + ' order di kolom L, dibaca ' + clock(state.data.waktu_sheet);
        byId('tpRequest').replaceChildren(bar, list, element('p', 'tp-hint', 'Saat Tactical close atau complete, kolom L diubah dari Request Mati menjadi Done Replace.'));
    }

    function adviceText(group)
    {
        const advice = group.saran;
        if (group.order.every((order) => order.teknisi || order.dibawa))
        {
            return 'Semua order di sini sudah ada teknisinya';
        }
        return advice ? 'Saran: ' + advice.nama + ', membawa ' + advice.jumlah + ' order di ' + advice.lokasi + ' ini (total ' + advice.dibawa + ')' : 'Belum ada teknisi yang membawa order di lokasi ini';
    }

    const view = () => state.data.rekomendasi[state.category];

    function renderOrders()
    {
        const rows = [];
        const chosen = view().odc.filter((cabinet) => !state.cabinet || cabinet.odc === state.cabinet);
        chosen.flatMap((cabinet) => cabinet.odp.map((group) => [cabinet, group])).forEach(([cabinet, group]) =>
        {
            const heading = element('th', '', element('div', 'tp-group-label', element('span', '', group.odp), element('small', '', adviceText(group))));
            heading.colSpan = 7;
            heading.scope = 'colgroup';
            rows.push(element('tr', group.jumlah > 1 ? 'tp-group tp-shared' : 'tp-group', heading));
            group.order.forEach((order) =>
            {
                const flags = element('td', '');
                if (group.jumlah > 1)
                {
                    flags.append(element('span', 'tp-tag tp-tag-odp', 'ODP sama ' + group.jumlah + ' order'), ' ');
                }
                if (cabinet.jumlah > 1)
                {
                    flags.append(element('span', 'tp-tag tp-tag-odc', 'ODC sama ' + cabinet.jumlah + ' order'));
                }
                rows.push(element('tr', '', element('td', 'tp-number', order.internet, state.category === 'total' && order.req_mati ? element('span', 'tp-tag tp-tag-request tp-tag-row', 'Request Mati') : null),
                    element('td', 'tp-number', order.external || '-'), element('td', 'tp-number', order.incident || '-'),
                    element('td', '', order.teknisi || 'Belum ditentukan', element('small', '', 'Tactical: ' + order.tactical)), flags, element('td', '', order.sto), element('td', '', order.hvc || '-')));
            });
        });
        byId('tpOrders').replaceChildren(...rows);
        byId('tpCabinets').querySelectorAll('button').forEach((button) => button.setAttribute('aria-pressed', String(button.value === state.cabinet)));
        byId('tpOrders').closest('.tp-scroll').classList.toggle('tp-tall', !state.cabinet);
        byId('tpOrders').closest('.tp-scroll').scrollTop = 0;
    }

    function renderRecommendations()
    {
        const chosen = view();
        const cabinets = chosen.odc;
        const shared = chosen.odp_sama;
        if (!cabinets.some((cabinet) => cabinet.odc === state.cabinet))
        {
            state.cabinet = '';
        }
        const choices = cabinets.length ? [['', 'Semua ODC', chosen.jumlah], ...cabinets.map((cabinet) => [cabinet.odc, cabinet.odc, cabinet.jumlah])] : [];
        byId('tpCopy').disabled = !cabinets.length;
        byId('tpRecommendNote').textContent = cabinets.length ? number(chosen.jumlah) + ' order di ' + cabinets.length + ' ODC. ' + number(shared.order) + ' order berbagi ODP di ' + number(shared.titik) + ' titik. ' + number(chosen.berteknisi) + ' sudah punya teknisi di ' + LIST_NAME + '.' : 'Tidak ada order di kategori ini. Daftar tiket hanya memuat Service Area yang ada di file unduhan.';
        byId('tpCategories').replaceChildren(...Object.keys(CATEGORIES).map((name) =>
        {
            const button = element('button', '', element('span', '', CATEGORIES[name]), element('b', '', number(state.data.tiket[name])));
            button.type = 'button';
            button.setAttribute('aria-pressed', String(name === state.category));
            button.addEventListener('click', () =>
            {
                state.category = name;
                state.cabinet = '';
                renderRecommendations();
                byId('tpCategories').querySelector('[aria-pressed="true"]').focus();
            });
            return button;
        }));
        byId('tpCabinets').replaceChildren(...choices.map(([value, label, count]) =>
        {
            const button = element('button', '', element('span', '', label), element('b', '', number(count)));
            button.type = 'button';
            button.value = value;
            button.addEventListener('click', () =>
            {
                state.cabinet = value;
                renderOrders();
            });
            return button;
        }));
        renderOrders();
    }

    const personKey = (person) => person.nik || person.nama;

    function loadCell(value, heaviest, style)
    {
        const load = element('span', 'tp-load ' + style);
        load.style.width = value / heaviest * 26 + 'px';
        return element('td', 'tp-loadcell', load, number(value));
    }

    function renderTechnicians()
    {
        const words = byId('tpSearch').value.trim().toLowerCase();
        const people = state.data.teknisi.filter((person) => person.nama.toLowerCase().includes(words));
        const active = state.data.teknisi.filter((person) => person.total).length;
        const heaviest = Math.max(1, ...state.data.teknisi.map((person) => Math.max(person.dibawa, person.daftar || 0)));
        const listed = state.data.daftar;
        byId('tpTechnicianNote').textContent = number(active) + ' teknisi punya closed, ' + number(state.data.ringkas.teknisi_membawa) + ' sedang membawa order. Dihitung dari NIK pada order, termasuk yang ditutup ACS.';
        byId('tpListNote').textContent = listed ? LIST_NAME + ': ' + number(listed.total) + ' order belum tutup. Di Tactical ' + number(listed.belum) + ' belum dibawa, ' + number(listed.beda) + ' dibawa teknisi lain, ' + number(listed.sama) + ' dibawa teknisi yang sama.' : '';
        byId('tpHeatHead').replaceChildren(element('tr', '', element('th', '', 'Teknisi'), ...state.data.hari.map((day) => element('th', '', dayOf(day).getDate())), element('th', '', 'Total'), element('th', '', 'Tactical'), element('th', 'tp-listhead', LIST_NAME)));
        byId('tpHeat').replaceChildren(...people.map((person) =>
        {
            const button = element('button', 'tp-name', person.nama);
            button.type = 'button';
            button.setAttribute('aria-pressed', String(personKey(person) === state.person));
            button.addEventListener('click', () => selectTechnician(person));
            const row = element('tr', personKey(person) === state.person ? 'tp-selected' : '', element('th', '', button), ...person.harian.map((value) =>
            {
                const box = element('span', 'tp-cell', value);
                box.style.setProperty('--level', Math.min(value, HEAT_LIMIT) / HEAT_LIMIT * 62 + '%');
                box.classList.toggle('tp-zero', !value);
                return element('td', '', box);
            }), element('td', 'tp-total', number(person.total)), loadCell(person.dibawa, heaviest, ''), loadCell(person.daftar || 0, heaviest, 'tp-load-list'));
            row.querySelector('th').scope = 'row';
            return row;
        }));
        if (!people.length)
        {
            const empty = element('td', '', 'Tidak ada teknisi yang cocok.');
            empty.colSpan = state.data.hari.length + 4;
            byId('tpHeat').replaceChildren(element('tr', '', empty));
        }
    }

    function selectTechnician(person)
    {
        state.person = personKey(person);
        renderTechnicians();
        byId('tpHeat').querySelector('[aria-pressed="true"]')?.focus({ preventScroll: true });
        byId('tpCarriedTitle').textContent = 'Order: ' + person.nama;
        byId('tpCarriedNote').textContent = 'Memuat order…';
        byId('tpCarried').replaceChildren();
        pendingCarried?.abort();
        pendingCarried = jQuery.ajax({ url: '/ajax/progres-teknisi/dibawa', method: 'POST', dataType: 'json', data: { nik: person.nik, nama: person.nama, ...scope() } });
        pendingCarried.done((payload) =>
        {
            const requests = payload.baris.filter((row) => row.request_mati).length;
            const shown = payload.baris.length < payload.total ? '. Ditampilkan ' + number(payload.baris.length) + ' pertama' : '';
            byId('tpCarriedNote').textContent = payload.total ? number(payload.total) + ' order (Tactical ' + number(person.dibawa) + ', ' + LIST_NAME + ' ' + number(person.daftar) + '), ' + number(requests) + ' Request Mati' + shown : 'Tidak ada order di Tactical maupun ' + LIST_NAME + '.';
            byId('tpCarried').replaceChildren(...payload.baris.map((row) => element('tr', '',
                element('td', '', element('span', 'tp-number', row.internet), element('small', '', [row.external, row.incident].filter(Boolean).join(' · ') || 'Tanpa tiket')),
                element('td', '', row.sto, element('small', '', row.odp || 'ODP tidak ada di Sheet')),
                element('td', '', row.aktivitas ? dayOf(row.aktivitas.slice(0, 10)).toLocaleDateString('id-ID', { day: 'numeric', month: 'short' }) : 'Belum ada',
                    row.sumber ? element('small', '', row.sumber === 'Tactical' || row.sumber === 'Keduanya' ? row.tactical : 'Tactical: ' + row.tactical) : null,
                    row.sumber && row.sumber !== 'Tactical' ? element('span', 'tp-tag tp-tag-list', row.sumber === 'Keduanya' ? 'Sama di list' : LIST_NAME) : null,
                    row.request_mati ? element('span', 'tp-tag tp-tag-request', 'Request Mati') : null,
                    row.odp_sama > 1 ? element('span', 'tp-tag tp-tag-odp', 'ODP sama ' + row.odp_sama) : null))));
        }).fail((failure) =>
        {
            if (failure.statusText !== 'abort')
            {
                byId('tpCarriedNote').textContent = failureText(failure, 'Order gagal dimuat. Klik nama teknisi untuk mencoba lagi.');
            }
        });
    }

    const scope = () => ({ sa: byId('tpArea').value, sto: byId('tpSto').value });

    function clearTechnician()
    {
        pendingCarried?.abort();
        state.person = '';
        byId('tpCarriedTitle').textContent = 'Order per teknisi';
        byId('tpCarriedNote').textContent = 'Pilih nama teknisi untuk melihat ordernya';
        byId('tpCarried').replaceChildren();
    }

    function copyText()
    {
        return view().odc.map((cabinet) => [cabinet.odc + ' (' + cabinet.jumlah + ' order)', ...cabinet.odp.flatMap((group) => [
            group.odp + (group.jumlah > 1 ? ' [ODP sama ' + group.jumlah + ']' : '') + (group.saran ? ' | saran ' + group.saran.nama : ''),
            ...group.order.map((order) => '- ' + [order.internet, order.external, order.incident, order.teknisi || order.dibawa].filter(Boolean).join(' | '))])].join('\n')).join('\n\n');
    }

    function load()
    {
        pendingSummary?.abort();
        clearTechnician();
        root.setAttribute('aria-busy', 'true');
        const request = jQuery.ajax({ url: '/ajax/progres-teknisi/ringkas', method: 'POST', dataType: 'json', data: { hari: byId('tpDays').value, ...scope() } });
        pendingSummary = request;
        request.done((payload) =>
        {
            if (!payload.tiket)
            {
                byId('tpStatus').textContent = 'Versi baru sudah terpasang, tinggal menunggu restart sa-web.';
                return;
            }
            state.data = payload;
            const chosen = byId('tpSto').value;
            byId('tpSto').replaceChildren(new Option('Semua STO', ''), ...payload.sto.map((sto) => new Option(sto, sto, false, sto === chosen)));
            byId('tpStatus').textContent = 'Data Tactical ' + clock(payload.waktu) + ' WIB. Tiket open ' + (payload.waktu_tiket ? clock(payload.waktu_tiket) + ' WIB' : 'belum dikirim') + (payload.tiket.di_luar ? '. ' + number(payload.tiket.di_luar) + ' tiket tidak ada di Tactical' : '');
            byId('tpBody').hidden = false;
            renderKpis();
            renderTrend();
            renderRequests();
            renderRecommendations();
            renderTechnicians();
        }).fail((failure) =>
        {
            if (failure.statusText !== 'abort')
            {
                byId('tpStatus').textContent = failureText(failure, 'Data gagal dimuat. Periksa koneksi lalu muat ulang.');
                byId('tpBody').hidden = true;
            }
        }).always(() =>
        {
            if (pendingSummary === request)
            {
                root.removeAttribute('aria-busy');
            }
        });
    }

    let measuredWidth = 0;
    new ResizeObserver(() =>
    {
        const width = byId('tpTrend').clientWidth;
        if (state.data && width && width !== measuredWidth)
        {
            measuredWidth = width;
            renderTrend();
        }
    }).observe(byId('tpTrend'));

    byId('tpArea').addEventListener('change', () =>
    {
        byId('tpSto').value = '';
        state.cabinet = '';
        load();
    });
    byId('tpSto').addEventListener('change', load);
    byId('tpDays').addEventListener('change', load);
    byId('tpSearch').addEventListener('input', () => state.data && renderTechnicians());
    byId('tpCopy').addEventListener('click', (event) =>
    {
        const button = event.currentTarget;
        const finish = (label) =>
        {
            button.textContent = label;
            window.setTimeout(() => { button.textContent = 'Salin daftar order'; }, 2500);
        };
        navigator.clipboard.writeText(copyText()).then(() => finish('Daftar tersalin'), () => finish('Gagal menyalin'));
    });
    load();
}());
