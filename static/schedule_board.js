(function ()
{
    'use strict';

    const byId = (id) => document.getElementById(id);
    const root = byId('scheduleBoard');
    const NAMES = { '': 'Belum diisi', M: 'Masuk', L: 'Libur', C: 'Cuti', A: 'Mangkir', I: 'Izin', S: 'Sakit' };
    const CODES = ['M', 'L', 'C', 'A', 'I', 'S'];
    const LEAVE = ['I', 'S'];
    const DAYS = ['Min', 'Sen', 'Sel', 'Rab', 'Kam', 'Jum', 'Sab'];
    const LOOK = 'LIHAT';
    const MAX_UNDO = 30;
    const MISMATCH_LIMIT = 6;
    const FILTERS = { sa: 'sbArea', sto: 'sbSto', real_job: 'sbJob', cari: 'sbSearch', cakupan: 'sbScope', status: 'sbStatus', banding: 'sbComparison', kegiatan: 'sbActivity', tanggal_banding: 'sbCompareDay' };
    const state = { month: root.dataset.month, page: 1, board: null, rows: new Map(), cells: new Map(), saved: new Map(), draft: new Map(), undo: [], brush: LOOK, stroke: null, active: null, showAllMismatch: false, mismatches: [] };
    let pendingBoard = null;
    let searchTimer = null;

    const pad = (value) => String(value).padStart(2, '0');
    const isoDay = (day) => state.month + '-' + pad(day);
    const keyOf = (id, iso) => id + '|' + iso;
    const splitKey = (key) => ({ id: Number(key.split('|')[0]), iso: key.split('|')[1] });
    const asDate = (iso) => new Date(iso + 'T00:00:00');
    const formatDate = (iso, options) => new Intl.DateTimeFormat('id-ID', options).format(asDate(iso));
    const shortDate = (iso) => formatDate(iso, { day: 'numeric', month: 'short' });
    const longDate = (iso) => formatDate(iso, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
    const number = (value) => Number(value).toLocaleString('id-ID');
    const nameOf = (id) => state.rows.get(id)?.nama || 'Teknisi di luar saringan';

    function element(tag, className, ...children)
    {
        const node = document.createElement(tag);
        if (className)
        {
            node.className = className;
        }
        node.append(...children.filter((child) => child !== null && child !== undefined));
        return node;
    }

    function badge(status)
    {
        return element('i', 's-' + status, status || '–');
    }

    function showMessage(text, isError = false)
    {
        byId('sbMessage').textContent = text;
        byId('sbMessage').classList.toggle('is-error', isError);
    }

    function failureText(failure)
    {
        return failure.responseJSON?.error || 'Server belum menjawab. Periksa koneksi lalu coba lagi.';
    }

    function savedStatus(key)
    {
        return state.saved.has(key) ? state.saved.get(key) : state.draft.get(key)?.base ?? '';
    }

    function ownStatus(key)
    {
        return state.draft.has(key) ? state.draft.get(key).status : savedStatus(key);
    }

    function replacementKeys()
    {
        const keys = new Map();
        state.draft.forEach((entry, key) =>
        {
            if (entry.replacement)
            {
                keys.set(keyOf(splitKey(key).id, entry.replacement), key);
            }
        });
        return keys;
    }

    function daysOffAfter(id, iso)
    {
        const row = state.rows.get(id);
        if (!row)
        {
            return null;
        }
        const inMonth = Array.from({ length: state.board.jumlah_hari }, (_, index) => isoDay(index + 1)).filter((day) => day > iso && ownStatus(keyOf(id, day)) === 'L');
        return inMonth.concat(row.libur_berikut);
    }

    function assignReplacements()
    {
        const taken = new Set();
        const waiting = [];
        state.draft.forEach((entry, key) =>
        {
            if (!LEAVE.includes(entry.status))
            {
                return;
            }
            const { id, iso } = splitKey(key);
            const options = daysOffAfter(id, iso);
            if (entry.replacement && (options === null || options.includes(entry.replacement)) && !taken.has(keyOf(id, entry.replacement)))
            {
                taken.add(keyOf(id, entry.replacement));
                return;
            }
            waiting.push([key, entry, id, options || []]);
        });
        waiting.forEach(([key, entry, id, options]) =>
        {
            const replacement = options.find((day) => !taken.has(keyOf(id, day))) || null;
            if (replacement)
            {
                taken.add(keyOf(id, replacement));
            }
            state.draft.set(key, { ...entry, replacement });
        });
    }

    function verdict(status, actual, iso)
    {
        if (iso > state.board.hari_ini || !status)
        {
            return '';
        }
        if (!actual)
        {
            return 'kuning';
        }
        const restingWithoutAttendance = status === 'L' && actual === 'A';
        return status === actual || restingWithoutAttendance ? 'hijau' : 'merah';
    }

    function storageKey()
    {
        return 'gita-jadwal-draf-' + state.month;
    }

    function rememberDraft()
    {
        try
        {
            if (!state.draft.size)
            {
                window.sessionStorage.removeItem(storageKey());
                return;
            }
            window.sessionStorage.setItem(storageKey(), JSON.stringify({ alasan: byId('sbReason').value, draf: Array.from(state.draft) }));
        }
        catch (_)
        {
            return;
        }
    }

    function restoreDraft()
    {
        state.draft = new Map();
        state.undo = [];
        byId('sbReason').value = '';
        try
        {
            const stored = JSON.parse(window.sessionStorage.getItem(storageKey()) || 'null');
            if (stored)
            {
                state.draft = new Map(stored.draf);
                byId('sbReason').value = stored.alasan;
            }
        }
        catch (_)
        {
            state.draft = new Map();
        }
    }

    function reconcileDraft()
    {
        let moved = 0;
        state.draft.forEach((entry, key) =>
        {
            if (!state.saved.has(key) || state.saved.get(key) === entry.base)
            {
                return;
            }
            const current = state.saved.get(key);
            if (current === entry.status)
            {
                state.draft.delete(key);
                return;
            }
            moved += 1;
            state.draft.set(key, { ...entry, base: current });
        });
        return moved;
    }

    function pushUndo()
    {
        state.undo.push(new Map(state.draft));
        if (state.undo.length > MAX_UNDO)
        {
            state.undo.shift();
        }
    }

    function setStatus(key, status)
    {
        if (state.draft.get(key)?.status === status)
        {
            return;
        }
        const base = savedStatus(key);
        if (status === base)
        {
            state.draft.delete(key);
        }
        else
        {
            state.draft.set(key, { status, base, replacement: null });
        }
    }

    function commitDraft()
    {
        assignReplacements();
        const onlyNew = Array.from(state.draft.values()).every((entry) => !entry.base);
        if (state.draft.size && onlyNew && !byId('sbReason').value)
        {
            byId('sbReason').value = 'Pengisian jadwal';
        }
        rememberDraft();
        refresh();
    }

    function paint(keys, status, keepUndo = false)
    {
        if (!keepUndo)
        {
            pushUndo();
        }
        keys.forEach((key) => setStatus(key, status));
        commitDraft();
    }

    function undo()
    {
        if (!state.undo.length)
        {
            return;
        }
        state.draft = state.undo.pop();
        rememberDraft();
        refresh();
    }

    function cellLabel(cell)
    {
        const status = cell.status;
        const notes = { hijau: 'lurus dengan Tactical', merah: 'tidak lurus, Tactical ' + NAMES[cell.actual].toLowerCase(), kuning: 'belum ada absen di Tactical' };
        return [nameOf(cell.id), longDate(cell.iso), NAMES[status], notes[cell.verdict], state.draft.has(cell.key) || cell.swap ? 'draf' : ''].filter(Boolean).join(', ');
    }

    function drawCell(cell, swaps)
    {
        const isSwap = swaps.has(cell.key);
        const status = isSwap ? 'M' : ownStatus(cell.key);
        const isDraft = isSwap || state.draft.has(cell.key);
        const result = verdict(status, cell.actual, cell.iso);
        const signature = status + result + isDraft;
        cell.status = status;
        cell.verdict = result;
        cell.swap = isSwap;
        if (cell.signature === signature)
        {
            return;
        }
        cell.signature = signature;
        cell.node.className = 'sb-cell s-' + status + (result ? ' v-' + result : '') + (isDraft ? ' is-draft' : '');
        cell.node.replaceChildren(status);
        if (result === 'merah')
        {
            cell.node.append(element('sup', '', cell.actual));
        }
    }

    function refresh()
    {
        const swaps = replacementKeys();
        const perDay = Array.from({ length: state.board.jumlah_hari }, () => ({}));
        const perPerson = new Map();
        const verdicts = { hijau: 0, merah: 0, kuning: 0 };
        state.mismatches = [];
        state.cells.forEach((cell) =>
        {
            drawCell(cell, swaps);
            perDay[cell.day - 1][cell.status] = (perDay[cell.day - 1][cell.status] || 0) + 1;
            const totals = perPerson.get(cell.id) || {};
            totals[cell.status] = (totals[cell.status] || 0) + 1;
            perPerson.set(cell.id, totals);
            if (cell.verdict)
            {
                verdicts[cell.verdict] += 1;
            }
            if (cell.verdict === 'merah')
            {
                state.mismatches.push(cell);
            }
        });
        byId('sbMatch').textContent = number(verdicts.hijau);
        byId('sbMismatch').textContent = number(verdicts.merah);
        byId('sbWaiting').textContent = number(verdicts.kuning);
        drawCoverage(perDay);
        drawTotals(perDay, perPerson);
        drawMismatches();
        drawDraft();
    }

    function drawCoverage(perDay)
    {
        const minimum = Number(byId('sbMinimum').value) || 0;
        const highest = Math.max(1, ...perDay.map((day) => day.M || 0));
        document.querySelectorAll('.sb-cover td:not(.sb-total)').forEach((cell, index) =>
        {
            const working = perDay[index].M || 0;
            const bar = element('i', '');
            bar.style.setProperty('--level', working / highest);
            cell.className = minimum && working < minimum ? 'is-low' : '';
            cell.replaceChildren(String(working), bar);
        });
        document.querySelector('.sb-cover small').textContent = minimum ? 'Minimal ' + minimum + ' per hari' : 'Jumlah per hari';
    }

    function drawTotals(perDay, perPerson)
    {
        const codes = [...CODES, ''];
        state.rows.forEach((row) => row.totals.forEach((cell, index) => { cell.textContent = perPerson.get(row.id)?.[codes[index]] || 0; }));
        const percent = (value) => (value === null ? '–' : number(value) + '%');
        const lines = [
            ...codes.map((code) => [NAMES[code], perDay.map((day) => day[code] || 0)]),
            ['Hadir di Tactical', state.board.harian.map((day) => (day.hadir === null ? '–' : day.hadir))],
            ['Hadir dari semua teknisi', state.board.harian.map((day) => percent(day.persen_teknisi))],
            ['Hadir dari jadwal masuk', state.board.harian.map((day) => percent(day.persen_jadwal))],
            ['Hadir kegiatan', state.board.harian.map((day) => percent(day.persen_kegiatan))]
        ];
        byId('sbGrid').tFoot.replaceChildren(...lines.map(([label, values]) => element('tr', '', element('th', '', label), ...values.map((value) => element('td', '', String(value))), ...codes.map(() => element('td', 'sb-total')))));
    }

    function drawMismatches()
    {
        const items = state.mismatches.sort((first, second) => second.iso.localeCompare(first.iso) || first.id - second.id);
        const visible = state.showAllMismatch ? items : items.slice(0, MISMATCH_LIMIT);
        byId('sbMismatchNote').textContent = items.length ? 'Pilih satu untuk menuju tanggalnya.' : 'Semua jadwal yang sudah diabsen lurus dengan Tactical.';
        byId('sbMismatchList').replaceChildren(...visible.map((cell) =>
        {
            const button = element('button', 'sb-item', element('b', '', nameOf(cell.id) + ', ' + shortDate(cell.iso)), element('span', '', 'Jadwal ' + NAMES[cell.status].toLowerCase() + ', Tactical ' + NAMES[cell.actual].toLowerCase()));
            button.type = 'button';
            button.addEventListener('click', () => focusCell(cell));
            return element('li', '', button);
        }));
        const more = byId('sbMismatchMore');
        more.hidden = items.length <= MISMATCH_LIMIT;
        more.textContent = state.showAllMismatch ? 'Tampilkan lebih sedikit' : 'Tampilkan semua (' + number(items.length) + ')';
    }

    function drawSwaps()
    {
        const leaves = Array.from(state.draft).filter(([, entry]) => LEAVE.includes(entry.status));
        byId('sbSwaps').hidden = !leaves.length;
        byId('sbSwaps').replaceChildren(...leaves.map(([key, entry]) =>
        {
            const { id, iso } = splitKey(key);
            const taken = replacementKeys();
            const options = (daysOffAfter(id, iso) || [entry.replacement]).filter((day) => day && (day === entry.replacement || !taken.has(keyOf(id, day))));
            const select = element('select', '');
            select.append(...(options.length ? options.map((day) => new Option(longDate(day), day, false, day === entry.replacement)) : [new Option('Belum ada hari libur setelahnya', '')]));
            select.disabled = !options.length;
            select.addEventListener('change', () =>
            {
                pushUndo();
                state.draft.set(key, { ...entry, replacement: select.value });
                commitDraft();
            });
            return element('label', entry.replacement ? '' : 'is-missing', element('span', '', nameOf(id) + ', ' + shortDate(iso) + ' ' + NAMES[entry.status].toLowerCase() + ', masuk pengganti'), select);
        }));
    }

    function drawDraft()
    {
        const people = new Set(Array.from(state.draft.keys(), (key) => splitKey(key).id));
        const dates = new Set([...state.draft.keys(), ...replacementKeys().keys()]);
        byId('sbDraft').hidden = !state.draft.size;
        byId('sbDraftCount').textContent = 'Draf: ' + number(dates.size) + ' tanggal untuk ' + number(people.size) + ' teknisi';
        byId('sbUndo').disabled = !state.undo.length;
        drawSwaps();
    }

    function focusCell(cell)
    {
        activatePerson(cell.id);
        state.active?.node.setAttribute('tabindex', '-1');
        state.active = cell;
        cell.node.setAttribute('tabindex', '0');
        cell.node.setAttribute('aria-label', cellLabel(cell));
        cell.node.focus({ preventScroll: true });
        cell.node.scrollIntoView({ block: 'nearest', inline: 'center' });
    }

    function activatePerson(id)
    {
        state.rows.forEach((row) => row.node.classList.toggle('is-active', row.id === id));
        byId('sbPersonSelect').value = String(id);
    }

    function stepPerson(offset)
    {
        const select = byId('sbPersonSelect');
        const next = Math.min(Math.max(select.selectedIndex + offset, 0), select.options.length - 1);
        activatePerson(Number(select.options[next].value));
    }

    function buildHead()
    {
        const days = Array.from({ length: state.board.jumlah_hari }, (_, index) =>
        {
            const iso = isoDay(index + 1);
            const weekday = asDate(iso).getDay();
            const button = element('button', 'sb-day' + (weekday === 0 ? ' is-sunday' : '') + (iso === state.board.hari_ini ? ' is-today' : ''), element('small', '', DAYS[weekday]), String(index + 1));
            button.type = 'button';
            button.setAttribute('aria-label', 'Lihat kehadiran ' + longDate(iso));
            button.addEventListener('click', () => openDay(iso));
            const cell = element('th', '', button);
            cell.scope = 'col';
            return cell;
        });
        const totals = [...CODES, ''].map((code) =>
        {
            const cell = element('th', 'sb-total', code || 'Kosong');
            cell.title = NAMES[code];
            return cell;
        });
        const count = element('th', '', number(state.board.tersaring) + ' teknisi', element('small', '', 'dari ' + number(state.board.aktif) + ' aktif'));
        const cover = element('tr', 'sb-cover', element('th', '', 'Teknisi masuk', element('small', '')), ...days.map(() => element('td', '')), ...totals.map(() => element('td', 'sb-total')));
        byId('sbGrid').tHead.replaceChildren(element('tr', '', count, ...days, ...totals), cover);
    }

    function buildRow(row)
    {
        const node = byId('sbRowTemplate').content.firstElementChild.cloneNode(true);
        const button = node.querySelector('button');
        const reference = state.board.hari_ini.startsWith(state.month) ? state.board.hari_ini : isoDay(1);
        row.node = node;
        row.nama = row.nama || 'Tanpa nama';
        button.textContent = row.nama;
        Object.assign(button.dataset, { id: row.id, name: row.nama, reference, schedule: row.jadwal[Number(reference.slice(-2)) - 1].replace('-', '') });
        node.querySelector('small').textContent = 'STO ' + row.sto + ', NIK ' + (row.nik || 'belum diisi');
        node.style.setProperty('--first-column', (asDate(isoDay(1)).getDay() + 6) % 7 + 1);
        for (let day = 1; day <= state.board.jumlah_hari; day += 1)
        {
            const iso = isoDay(day);
            const key = keyOf(row.id, iso);
            const cell = { key, id: row.id, iso, day, actual: row.aktual[day - 1].replace('-', ''), node: element('td', '') };
            cell.node.dataset.key = key;
            cell.node.dataset.day = day;
            cell.node.setAttribute('role', 'gridcell');
            cell.node.setAttribute('tabindex', '-1');
            state.saved.set(key, row.jadwal[day - 1].replace('-', ''));
            state.cells.set(key, cell);
            node.append(cell.node);
        }
        row.totals = [...CODES, ''].map(() => element('td', 'sb-total'));
        node.append(...row.totals);
        state.rows.set(row.id, row);
        return node;
    }

    function fillOptions(select, values, allLabel)
    {
        const chosen = select.value;
        select.replaceChildren(new Option(allLabel, 'ALL'), ...values.map((value) => new Option(value, value)));
        select.value = values.includes(chosen) ? chosen : 'ALL';
    }

    function fillDayOptions()
    {
        const options = () => Array.from({ length: state.board.jumlah_hari }, (_, index) => new Option(shortDate(isoDay(index + 1)), index + 1));
        const today = state.board.hari_ini.startsWith(state.month) ? Number(state.board.hari_ini.slice(-2)) : 1;
        [['sbFrom', today], ['sbUntil', state.board.jumlah_hari], ['sbCompareDay', Math.min(Number(byId('sbCompareDay').value) || today, state.board.jumlah_hari)]].forEach(([id, value]) =>
        {
            if (byId(id).dataset.month !== state.month)
            {
                byId(id).dataset.month = state.month;
                byId(id).replaceChildren(...options());
                byId(id).value = String(value);
            }
        });
    }

    function drawHistory()
    {
        const rows = state.board.riwayat.map((change) => element('tr', '',
            element('td', '', change.nama), element('td', '', shortDate(change.tanggal)), element('td', '', change.lama + ' → ' + change.baru),
            element('td', '', change.pengganti ? shortDate(change.pengganti) : '–'), element('td', '', change.alasan),
            element('td', '', change.oleh, element('br', ''), element('small', '', moment(change.waktu)))));
        byId('sbHistory').replaceChildren(...(rows.length ? rows : [emptyRow(6, 'Belum ada perubahan bulan ini.')]));
    }

    function emptyRow(columns, text)
    {
        const cell = element('td', '', text);
        cell.colSpan = columns;
        return element('tr', '', cell);
    }

    function moment(value)
    {
        return new Intl.DateTimeFormat('id-ID', { weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' }).format(new Date(value));
    }

    function drawPages()
    {
        const pages = state.board.halaman_total;
        byId('sbPages').hidden = pages <= 1;
        byId('sbPage').textContent = 'Halaman ' + state.board.halaman + ' dari ' + pages;
        byId('sbPagePrevious').disabled = state.page <= 1;
        byId('sbPageNext').disabled = state.page >= pages;
    }

    function drawBoard(board)
    {
        state.board = board;
        state.rows = new Map();
        state.cells = new Map();
        state.saved = new Map();
        state.active = null;
        fillOptions(byId('sbArea'), board.pilihan.sa, 'Semua SA');
        fillOptions(byId('sbSto'), board.pilihan.sto, 'Semua STO');
        fillOptions(byId('sbJob'), board.pilihan.real_job, 'Semua Real Job');
        fillDayOptions();
        buildHead();
        byId('sbGrid').tBodies[0].replaceChildren(...board.teknisi.map(buildRow));
        byId('sbPersonSelect').replaceChildren(...board.teknisi.map((row) => new Option(row.nama, row.id)));
        byId('sbDownloaded').textContent = board.diunduh ? 'Tactical terakhir diunduh ' + moment(board.diunduh) : 'Tactical bulan ini belum diunduh';
        byId('sbBody').hidden = false;
        if (board.teknisi.length)
        {
            activatePerson(board.teknisi[0].id);
            state.active = state.cells.values().next().value;
            state.active.node.setAttribute('tabindex', '0');
        }
        const moved = reconcileDraft();
        assignReplacements();
        rememberDraft();
        refresh();
        drawHistory();
        drawPages();
        drawPatternTargets();
        const empty = board.teknisi.every((row) => !row.jadwal.replaceAll('-', ''));
        if (empty)
        {
            byId('sbPattern').open = true;
        }
        showMessage(moved ? moved + ' tanggal di draf sudah diubah pengguna lain. Periksa isinya sebelum menerbitkan.'
            : !board.teknisi.length ? 'Tidak ada teknisi yang cocok dengan saringan.'
                : empty ? 'Jadwal bulan ini masih kosong. Mulai dari Isi bergilir, lalu perbaiki dengan kuas.' : '', moved > 0);
    }

    function filterValues()
    {
        const values = Object.fromEntries(Object.entries(FILTERS).map(([name, id]) => [name, byId(id).value.trim()]));
        return { ...values, tanggal_banding: values.tanggal_banding || 1, halaman: state.page };
    }

    function rememberAddress()
    {
        const values = filterValues();
        const address = new URLSearchParams({ month: state.month });
        ['sa', 'sto', 'real_job'].filter((name) => values[name] !== 'ALL').forEach((name) => address.set(name, values[name]));
        window.history.replaceState(null, '', window.location.pathname + '?' + address);
    }

    function loadBoard()
    {
        pendingBoard?.abort();
        root.setAttribute('aria-busy', 'true');
        byId('sbMonth').textContent = formatDate(isoDay(1), { month: 'long', year: 'numeric' });
        showMessage('Memuat jadwal…');
        rememberAddress();
        const request = jQuery.ajax({ url: '/ajax/jadwal/bulan', method: 'POST', dataType: 'json', data: { bulan: state.month, ...filterValues() } });
        pendingBoard = request;
        request.done(drawBoard).fail((failure, reason) =>
        {
            if (reason !== 'abort')
            {
                showMessage(failureText(failure), true);
            }
        }).always(() =>
        {
            if (pendingBoard === request)
            {
                root.setAttribute('aria-busy', 'false');
            }
        });
        return request;
    }

    function saveFile(content, name)
    {
        const address = URL.createObjectURL(content);
        const link = element('a');
        link.href = address;
        link.download = name;
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(address), 60000);
    }

    function downloadFailure(status)
    {
        return status === 429 ? 'Batas 30 unduhan per jam tercapai. Coba lagi nanti.'
            : status === 400 || status === 401 ? 'Halaman ini sudah terlalu lama terbuka. Muat ulang, lalu unduh lagi.'
                : 'Excel belum dapat dibuat. Periksa koneksi lalu coba lagi.';
    }

    function downloadWorkbook()
    {
        const button = byId('sbDownload');
        const month = state.month;
        const unpublished = state.draft.size;
        button.disabled = true;
        showMessage('Menyiapkan Excel…');
        jQuery.ajax({ url: '/ajax/jadwal/unduh', method: 'POST', data: { bulan: month, ...filterValues() }, xhrFields: { responseType: 'blob' } })
            .done((content) =>
            {
                saveFile(content, 'Jadwal-Teknisi-' + month + '.xlsx');
                showMessage('Excel sudah diunduh.' + (unpublished ? ' ' + unpublished + ' perubahan di draf belum ikut karena belum diterbitkan.' : ''));
            })
            .fail((failure) => showMessage(downloadFailure(failure.status), true))
            .always(() => { button.disabled = false; });
    }

    function reloadFromFirstPage()
    {
        state.page = 1;
        loadBoard();
    }

    function changeMonth(offset)
    {
        const [year, month] = state.month.split('-').map(Number);
        const next = new Date(year, month - 1 + offset, 1);
        state.month = next.getFullYear() + '-' + pad(next.getMonth() + 1);
        state.showAllMismatch = false;
        restoreDraft();
        reloadFromFirstPage();
    }

    function patternValues()
    {
        const limit = (id, highest) => Math.min(Math.max(Math.trunc(Number(byId(id).value)) || 1, 1), highest);
        return { work: limit('sbWork', 14), off: limit('sbOff', 7), from: Number(byId('sbFrom').value), until: Number(byId('sbUntil').value) };
    }

    function patternTargets()
    {
        const rows = Array.from(state.rows.values());
        return byId('sbTarget').value === 'RUTIN' ? rows.filter((row) => row.rutin) : rows;
    }

    function drawPatternTargets()
    {
        const rows = Array.from(state.rows.values());
        const routine = rows.filter((row) => row.rutin).length;
        const select = byId('sbTarget');
        const chosen = select.value;
        select.replaceChildren(...(routine ? [new Option('Yang dijadwalkan bulan lalu (' + routine + ')', 'RUTIN')] : []), new Option('Semua yang tampil (' + rows.length + ')', 'TAMPIL'));
        select.value = chosen && (chosen !== 'RUTIN' || routine) ? chosen : select.options[0].value;
        drawPattern();
    }

    function drawPattern()
    {
        const { work, off } = patternValues();
        byId('sbRhythm').replaceChildren(...Array.from({ length: work + off }, (_, index) => badge(index < work ? 'M' : 'L')));
        byId('sbFill').textContent = 'Isi ' + patternTargets().length + ' teknisi';
        byId('sbFill').disabled = !patternTargets().length;
    }

    function lastDayOff(row, from)
    {
        for (let day = from - 1; day >= 1; day -= 1)
        {
            if (ownStatus(keyOf(row.id, isoDay(day))) === 'L')
            {
                return isoDay(day);
            }
        }
        return row.libur_terakhir;
    }

    function spreadDaysOff(rows, cycle, from)
    {
        const overall = new Array(cycle).fill(0);
        const perSto = new Map();
        const ordered = rows.map((row) => ({ row, last: lastDayOff(row, from) })).sort((first, second) => first.last.localeCompare(second.last) || first.row.id - second.row.id);
        return ordered.map(({ row }) =>
        {
            const sto = row.sto.split(/[/,;]/)[0].trim();
            const own = perSto.get(sto) || new Array(cycle).fill(0);
            let offset = 0;
            for (let candidate = 1; candidate < cycle; candidate += 1)
            {
                if (own[candidate] < own[offset] || (own[candidate] === own[offset] && overall[candidate] < overall[offset]))
                {
                    offset = candidate;
                }
            }
            own[offset] += 1;
            overall[offset] += 1;
            perSto.set(sto, own);
            return { row, offset };
        });
    }

    function fillPattern()
    {
        const { work, off, from, until } = patternValues();
        if (from > until)
        {
            SADialog.alert('Tanggal awal harus sebelum tanggal akhir.', 'warning');
            return;
        }
        const replaceable = byId('sbOverwrite').checked ? ['', 'M', 'L'] : [''];
        const cycle = work + off;
        const before = state.draft.size;
        pushUndo();
        spreadDaysOff(patternTargets(), cycle, from).forEach(({ row, offset }) =>
        {
            for (let day = from; day <= until; day += 1)
            {
                const key = keyOf(row.id, isoDay(day));
                if (replaceable.includes(ownStatus(key)))
                {
                    setStatus(key, (day - from - offset + cycle) % cycle < off ? 'L' : 'M');
                }
            }
        });
        commitDraft();
        showMessage(state.draft.size === before ? 'Tidak ada tanggal kosong yang perlu diisi.' : 'Pola masuk ke draf. Periksa liburnya, perbaiki dengan kuas, lalu terbitkan.');
    }

    function chooseBrush(button)
    {
        state.brush = button.dataset.brush;
        byId('sbBrushes').querySelectorAll('button').forEach((option) =>
        {
            option.setAttribute('aria-checked', String(option === button));
            option.tabIndex = option === button ? 0 : -1;
        });
        root.classList.toggle('is-painting', state.brush !== LOOK);
        byId('sbHint').textContent = state.brush === LOOK ? 'Klik tanggal untuk rincian, atau pilih kuas untuk mengisi.' : 'Klik atau sapukan ke tanggal.';
    }

    function cellAt(target)
    {
        return state.cells.get(target?.closest?.('#sbGrid td[data-key]')?.dataset.key);
    }

    function strokeOver(cell)
    {
        if (cell && !state.stroke.keys.has(cell.key))
        {
            state.stroke.keys.add(cell.key);
            paint([cell.key], state.brush, true);
        }
    }

    function startStroke(event)
    {
        const cell = cellAt(event.target);
        if (!cell || event.button !== 0 || state.brush === LOOK)
        {
            return;
        }
        pushUndo();
        state.stroke = { keys: new Set(), first: cell, pointer: event.pointerId };
        if (event.pointerType !== 'touch')
        {
            event.preventDefault();
            strokeOver(cell);
        }
    }

    function continueStroke(event)
    {
        if (!state.stroke || event.pointerId !== state.stroke.pointer)
        {
            return;
        }
        const cell = cellAt(document.elementFromPoint(event.clientX, event.clientY));
        if (cell && cell !== state.stroke.first)
        {
            strokeOver(state.stroke.first);
            strokeOver(cell);
        }
    }

    function endStroke(event)
    {
        if (!state.stroke || event.pointerId !== state.stroke.pointer)
        {
            return;
        }
        if (event.type === 'pointerup')
        {
            strokeOver(state.stroke.first);
        }
        if (!state.stroke.keys.size)
        {
            state.undo.pop();
        }
        const last = state.cells.get(Array.from(state.stroke.keys).pop());
        state.stroke = null;
        if (last && event.pointerType !== 'touch')
        {
            focusCell(last);
        }
        drawDraft();
    }

    function moveFocus(cell, dayOffset, rowOffset)
    {
        const ids = Array.from(state.rows.keys());
        const id = ids[ids.indexOf(cell.id) + rowOffset];
        const next = id === undefined ? null : state.cells.get(keyOf(id, isoDay(cell.day + dayOffset)));
        if (next)
        {
            focusCell(next);
        }
    }

    function handleGridKey(event)
    {
        const cell = cellAt(event.target);
        if (!cell || event.ctrlKey || event.metaKey || event.altKey)
        {
            return;
        }
        const moves = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
        const typed = event.key.toUpperCase();
        if (moves[event.key])
        {
            moveFocus(cell, ...moves[event.key]);
        }
        else if (CODES.includes(typed) || event.key === 'Delete' || event.key === 'Backspace')
        {
            paint([cell.key], CODES.includes(typed) ? typed : '');
            moveFocus(cell, 1, 0);
        }
        else if (event.key === 'Enter' || event.key === ' ')
        {
            if (state.brush === LOOK)
            {
                openCell(cell);
            }
            else
            {
                paint([cell.key], state.brush);
            }
        }
        else
        {
            return;
        }
        event.preventDefault();
    }

    function openCell(cell)
    {
        byId('sbCellTitle').textContent = nameOf(cell.id) + ', ' + longDate(cell.iso);
        byId('sbCellStatus').replaceChildren(...[...CODES, ''].map((status) =>
        {
            const button = element('button', 'sb-button', status ? badge(status) : null, status ? NAMES[status] : 'Hapus');
            button.type = 'button';
            button.setAttribute('aria-pressed', String(status === cell.status));
            button.addEventListener('click', () =>
            {
                paint([cell.key], status);
                byId('sbCellDialog').close();
                focusCell(cell);
            });
            return button;
        }));
        byId('sbCellFacts').replaceChildren(element('dt', '', 'Memuat rincian…'));
        byId('sbCellDialog').showModal();
        jQuery.ajax({ url: '/ajax/jadwal/hari', method: 'POST', dataType: 'json', data: { ...filterValues(), tanggal: cell.iso, teknisi: cell.id } })
            .done((data) => drawFacts(data))
            .fail((failure) => byId('sbCellFacts').replaceChildren(element('dt', '', failureText(failure))));
    }

    function drawFacts(data)
    {
        const row = data.baris[0];
        if (!row)
        {
            byId('sbCellFacts').replaceChildren(element('dt', '', 'Rincian tidak ditemukan. Muat ulang halaman.'));
            return;
        }
        const facts = [
            ['Jadwal tersimpan', NAMES[row.jadwal]],
            ['Tactical', (row.aktual ? NAMES[row.aktual] : row.absen) + (row.jam !== '—' ? ', ' + row.jam : '') + (row.terlambat ? ' (terlambat)' : '')],
            [data.kegiatan, row.kegiatan],
            ['Evidence', evidenceText(row)],
            ['SPPD', row.sppd === '—' ? 'Tidak ada' : row.sppd],
            ['Alasan kegiatan', row.alasan],
            ['Catatan jadwal', row.catatan]
        ];
        byId('sbCellFacts').replaceChildren(...facts.filter(([, value]) => value).flatMap(([label, value]) => [element('dt', '', label), element('dd', '', value)]));
    }

    function evidenceText(row)
    {
        return row.evidence + (row.evidence_jam ? ', ' + row.evidence_jam : '') + (row.evidence_telat ? ' (terlambat ' + row.evidence_telat + ' menit)' : '');
    }

    function openDay(iso)
    {
        const order = { MISMATCH: 0, UNVERIFIED: 1, MATCH: 2, UNSCHEDULED: 3, FUTURE: 4 };
        byId('sbDayTitle').textContent = longDate(iso);
        byId('sbDayNote').textContent = 'Memuat kehadiran…';
        byId('sbDayRows').replaceChildren();
        byId('sbDayDialog').showModal();
        jQuery.ajax({ url: '/ajax/jadwal/hari', method: 'POST', dataType: 'json', data: { ...filterValues(), tanggal: iso } }).done((data) =>
        {
            byId('sbDayNote').textContent = data.kegiatan + '. Yang tidak lurus tampil lebih dulu. Draf belum ikut dihitung.';
            byId('sbDayRows').replaceChildren(...data.baris.sort((first, second) => order[first.banding] - order[second.banding]).map((row) => element('tr', '',
                element('td', '', row.nama), element('td', '', row.sto), element('td', '', badge(row.jadwal)), element('td', '', row.aktual ? badge(row.aktual) : row.absen),
                element('td', '', row.jam, row.terlambat ? element('small', '', ' terlambat') : null), element('td', '', row.kegiatan), element('td', '', evidenceText(row)))));
        }).fail((failure) => { byId('sbDayNote').textContent = failureText(failure); });
    }

    async function publish()
    {
        const reason = byId('sbReason').value.trim();
        const entries = Array.from(state.draft);
        if (!reason)
        {
            byId('sbReason').focus();
            return;
        }
        if (entries.some(([, entry]) => LEAVE.includes(entry.status) && !entry.replacement))
        {
            SADialog.alert('Izin dan sakit perlu hari masuk pengganti. Tandai satu hari libur setelah tanggal itu, lalu terbitkan lagi.', 'warning');
            return;
        }
        const people = new Set(entries.map(([key]) => splitKey(key).id)).size;
        const past = entries.filter(([key]) => splitKey(key).iso < state.board.hari_ini).length;
        const dates = new Set([...state.draft.keys(), ...replacementKeys().keys()]).size;
        const question = number(dates) + ' tanggal untuk ' + number(people) + ' teknisi akan disimpan. Setiap teknisi yang Telegram-nya terhubung menerima satu pesan.' + (past ? ' Perhatian: ' + number(past) + ' tanggal sudah lewat.' : '');
        if (!await SADialog.confirm(question, { title: 'Terbitkan jadwal?', icon: 'question', confirmButtonText: 'Terbitkan jadwal', focusCancel: false }))
        {
            return;
        }
        byId('sbPublish').disabled = true;
        const changes = entries.map(([key, entry]) => [splitKey(key).id, splitKey(key).iso, entry.status, entry.base, entry.replacement]);
        jQuery.ajax({ url: '/ajax/jadwal/terbit', method: 'POST', dataType: 'json', data: { alasan: reason, perubahan: JSON.stringify(changes) } }).done((result) =>
        {
            state.draft = new Map();
            state.undo = [];
            byId('sbReason').value = '';
            rememberDraft();
            loadBoard().done(() => showMessage('Jadwal diterbitkan: ' + number(result.tanggal) + ' tanggal untuk ' + number(result.teknisi) + ' teknisi. ' + number(result.pesan) + ' pesan teknisi masuk antrean.'));
        }).fail((failure) =>
        {
            SADialog.alert(failureText(failure), 'error');
            if (failure.status === 409)
            {
                loadBoard();
            }
        }).always(() => { byId('sbPublish').disabled = false; });
    }

    function minimumKey()
    {
        return 'gita-jadwal-minimal-' + byId('sbSto').value;
    }

    function restoreMinimum()
    {
        try
        {
            byId('sbMinimum').value = window.localStorage.getItem(minimumKey()) || '';
        }
        catch (_)
        {
            byId('sbMinimum').value = '';
        }
    }

    function applyAddressFilters()
    {
        const address = new URLSearchParams(window.location.search);
        [['sa', 'sbArea'], ['sto', 'sbSto'], ['real_job', 'sbJob']].forEach(([name, id]) =>
        {
            const value = address.get(name);
            if (value && value !== 'ALL')
            {
                byId(id).append(new Option(value, value, true, true));
            }
        });
        byId('sbSearch').value = (address.get('search') || '').slice(0, 60);
    }

    function connectEvents()
    {
        byId('sbPrevious').addEventListener('click', () => changeMonth(-1));
        byId('sbNext').addEventListener('click', () => changeMonth(1));
        ['sbScope', 'sbArea', 'sbSto', 'sbJob', 'sbStatus', 'sbComparison', 'sbActivity', 'sbCompareDay'].forEach((id) => byId(id).addEventListener('change', () =>
        {
            restoreMinimum();
            reloadFromFirstPage();
        }));
        byId('sbSearch').addEventListener('input', () =>
        {
            window.clearTimeout(searchTimer);
            searchTimer = window.setTimeout(reloadFromFirstPage, 350);
        });
        byId('sbPagePrevious').addEventListener('click', () => { state.page -= 1; loadBoard(); });
        byId('sbPageNext').addEventListener('click', () => { state.page += 1; loadBoard(); });
        byId('sbPersonPrevious').addEventListener('click', () => stepPerson(-1));
        byId('sbPersonNext').addEventListener('click', () => stepPerson(1));
        byId('sbPersonSelect').addEventListener('change', (event) => activatePerson(Number(event.target.value)));
        ['sbWork', 'sbOff', 'sbTarget'].forEach((id) => byId(id).addEventListener('input', drawPattern));
        byId('sbPatternForm').addEventListener('submit', (event) => { event.preventDefault(); fillPattern(); });
        byId('sbBrushes').addEventListener('click', (event) => event.target.closest('button') && chooseBrush(event.target.closest('button')));
        byId('sbBrushes').addEventListener('keydown', (event) =>
        {
            const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[event.key];
            const options = Array.from(byId('sbBrushes').children);
            if (step)
            {
                event.preventDefault();
                const next = options[(options.indexOf(document.activeElement) + step + options.length) % options.length];
                chooseBrush(next);
                next.focus();
            }
        });
        const body = byId('sbGrid').tBodies[0];
        body.addEventListener('pointerdown', startStroke);
        document.addEventListener('pointermove', continueStroke);
        document.addEventListener('pointerup', endStroke);
        document.addEventListener('pointercancel', endStroke);
        body.addEventListener('keydown', handleGridKey);
        body.addEventListener('click', (event) => state.brush === LOOK && cellAt(event.target) && openCell(cellAt(event.target)));
        body.addEventListener('mouseover', (event) =>
        {
            const cell = cellAt(event.target);
            if (cell)
            {
                cell.node.title = cellLabel(cell);
            }
        });
        document.addEventListener('keydown', (event) =>
        {
            if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z' && !event.target.closest('input, textarea, select, dialog'))
            {
                event.preventDefault();
                undo();
            }
        });
        byId('sbMinimum').addEventListener('input', () =>
        {
            window.localStorage.setItem(minimumKey(), byId('sbMinimum').value);
            refresh();
        });
        byId('sbDownload').addEventListener('click', downloadWorkbook);
        byId('sbRecap').addEventListener('click', () =>
        {
            const shown = byId('sbGrid').classList.toggle('has-recap');
            byId('sbGrid').tFoot.hidden = !shown;
            byId('sbRecap').setAttribute('aria-pressed', String(shown));
            byId('sbRecap').textContent = shown ? 'Sembunyikan rekap' : 'Tampilkan rekap';
        });
        byId('sbMismatchMore').addEventListener('click', () => { state.showAllMismatch = !state.showAllMismatch; drawMismatches(); });
        byId('sbUndo').addEventListener('click', undo);
        byId('sbReason').addEventListener('input', rememberDraft);
        byId('sbDiscard').addEventListener('click', async () =>
        {
            if (await SADialog.confirm('Semua perubahan yang belum diterbitkan akan dibuang.', { title: 'Buang draf?', confirmButtonText: 'Buang draf' }))
            {
                pushUndo();
                state.draft = new Map();
                byId('sbReason').value = '';
                rememberDraft();
                refresh();
            }
        });
        byId('sbDraft').addEventListener('submit', (event) => { event.preventDefault(); publish(); });
        root.querySelectorAll('dialog [data-close]').forEach((button) => button.addEventListener('click', () => button.closest('dialog').close()));
    }

    window.SAReportUI = { canRefresh: () => !state.draft.size };
    applyAddressFilters();
    connectEvents();
    restoreDraft();
    restoreMinimum();
    chooseBrush(byId('sbBrushes').firstElementChild);
    loadBoard();
})();
