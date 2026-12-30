(function ()
{
    'use strict';

    const root = document.getElementById('reDistribution');
    if (!root || root.dataset.ready)
    {
        return;
    }
    root.dataset.ready = '1';

    const stats = window.SAReTrendStats;
    const byId = (id) => document.getElementById(id);
    const startInput = byId('reTrendStart');
    const endInput = byId('reTrendEnd');
    const areaSelect = byId('reTrendSA');
    const stoSelect = byId('reTrendSTO');
    const statusText = byId('reTrendStatus');
    const results = byId('reTrendResults');
    const chartHost = byId('reTrendChart');
    const detailDialog = byId('reTrendDetailDialog');

    const SVG_NS = 'http://www.w3.org/2000/svg';
    const STORAGE_KEY = 'sa.orderTrend.v2';
    const SERVICE_AREAS = ['SA PALANGKARAYA', 'SA MUARA TEWEH'];
    const ORDER_TYPES = [
        ['INDIHOME', 'AO IndiHome'],
        ['INDIBIZ', 'Indibiz'],
        ['ORBIT', 'Orbit'],
        ['MO', 'MO'],
        ['MO VISIT', 'MO Visit'],
        ['PDA', 'PDA'],
        ['DISCONNECT', 'Disconnect'],
        ['LAINNYA', 'Enterprise dan lainnya'],
        ['PERLU VALIDASI', 'Perlu validasi']
    ];
    const VISIT_TYPE = 'MO VISIT';
    const TYPE_LABELS = Object.fromEntries(ORDER_TYPES);
    const HOURS = [
        ['morning', 'Pagi', '00.00–10.00', 'var(--re-hour-1)'],
        ['noon', 'Siang', '10.00–15.00', 'var(--re-hour-2)'],
        ['afternoon', 'Sore', '15.00–17.00', 'var(--re-hour-3)'],
        ['night', 'Malam', '17.00–24.00', 'var(--re-hour-4)']
    ];
    const VIEW_TITLES = { volume: 'RE dan PS', ratio: 'PS/RE', hours: 'Jam masuk RE', table: 'RE dan PS' };
    const GRANULARITY_TITLES = { day: 'per hari', week: 'per minggu', month: 'per bulan' };
    const PLOT = { top: 16, height: 232, axisWidth: 48, minStep: 34, stripRow: 20 };

    const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Jakarta', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
    const state = { preset: 'month', types: new Set(), sto: '', view: 'volume', granularity: '', rows: [], balances: [], observedAt: '', loadedRange: '' };
    let pendingSummary = null;
    let pendingDetails = null;
    let detailQuery = null;
    let renderedWidth = 0;

    const formatNumber = (value, digits = 0) => Number(value || 0).toLocaleString('id-ID', { maximumFractionDigits: digits });
    const formatPercent = (part, whole) => (whole ? formatNumber(part / whole * 100, 1) + '%' : '—');

    function element(tag, className, text)
    {
        const node = document.createElement(tag);
        if (className)
        {
            node.className = className;
        }
        if (text !== undefined)
        {
            node.textContent = text;
        }
        return node;
    }

    function shape(parent, tag, attributes, text)
    {
        const node = document.createElementNS(SVG_NS, tag);
        Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value));
        if (text !== undefined)
        {
            node.textContent = text;
        }
        parent.append(node);
        return node;
    }

    function linkButton(text, className, onClick)
    {
        const button = element('button', className, text);
        button.type = 'button';
        button.addEventListener('click', onClick);
        return button;
    }

    function restorePreferences()
    {
        let saved = {};
        try
        {
            saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}') || {};
        }
        catch (_)
        {
            saved = {};
        }
        const range = stats.presetRange(saved.preset, today);
        const customRangeIsValid = /^\d{4}-\d{2}-\d{2}$/.test(saved.start) && /^\d{4}-\d{2}-\d{2}$/.test(saved.end) && saved.start <= saved.end && saved.end <= today;
        state.preset = range ? saved.preset : (customRangeIsValid ? '' : 'month');
        const [start, end] = range || (customRangeIsValid ? [saved.start, saved.end] : stats.presetRange('month', today));
        startInput.max = endInput.max = today;
        startInput.value = start;
        endInput.value = end;
        areaSelect.value = SERVICE_AREAS.includes(saved.area) ? saved.area : '';
        state.sto = typeof saved.sto === 'string' ? saved.sto : '';
        state.types = new Set((Array.isArray(saved.types) ? saved.types : []).filter((type) => type in TYPE_LABELS));
        state.view = saved.view in VIEW_TITLES ? saved.view : 'volume';
    }

    function savePreferences()
    {
        try
        {
            localStorage.setItem(STORAGE_KEY, JSON.stringify({
                preset: state.preset, start: startInput.value, end: endInput.value, area: areaSelect.value,
                sto: stoSelect.value, types: [...state.types], view: state.view
            }));
        }
        catch (_)
        {
            return;
        }
    }

    function rowsInRegion(rows)
    {
        return rows.filter((row) => (!areaSelect.value || row.sa === areaSelect.value) && (!stoSelect.value || row.sto === stoSelect.value));
    }

    function belongsTo(row, type)
    {
        return type === VISIT_TYPE ? row.visit : row.flag === type;
    }

    function rowsOfChosenTypes(rows)
    {
        return state.types.size ? rows.filter((row) => [...state.types].some((type) => belongsTo(row, type))) : rows;
    }

    function chartedTypes()
    {
        const chosen = ORDER_TYPES.filter(([type]) => (state.types.size ? state.types.has(type) : type !== VISIT_TYPE));
        return state.types.has('MO') ? chosen.filter(([type]) => type !== VISIT_TYPE) : chosen;
    }

    function typeSelectionLabel()
    {
        return state.types.size ? ORDER_TYPES.filter(([type]) => state.types.has(type)).map(([, label]) => label).join(', ') : 'Semua jenis order';
    }

    function regionLabel(area, sto)
    {
        return (area || 'Branch Palangkaraya') + ', ' + (sto ? 'STO ' + sto : 'semua STO');
    }

    function refreshStoOptions(wanted)
    {
        const codes = [...new Set(state.rows.concat(state.balances).filter((row) => !areaSelect.value || row.sa === areaSelect.value).map((row) => row.sto))].sort();
        stoSelect.replaceChildren(new Option('Semua STO', ''), ...codes.map((code) => new Option(code, code)));
        stoSelect.value = codes.includes(wanted) ? wanted : '';
    }

    function markPressed(container, attribute, activeValue)
    {
        container.querySelectorAll('[' + attribute + ']').forEach((button) =>
        {
            button.setAttribute('aria-pressed', String(button.getAttribute(attribute) === activeValue));
        });
    }

    function renderTypeFilter(regionRows, regionBalances)
    {
        const host = byId('reTrendTypes');
        const focusedType = document.activeElement && host.contains(document.activeElement) ? document.activeElement.dataset.type : null;
        const totalsByType = new Map(ORDER_TYPES.map(([type]) => [type, stats.sum(regionRows.filter((row) => belongsTo(row, type)))]));
        const visits = stats.sumBalances(regionBalances.filter((row) => row.visit));
        const openVisits = visits.saldo + visits.other;
        const visibleTypes = ORDER_TYPES.filter(([type]) => totalsByType.get(type).re || totalsByType.get(type).ps || state.types.has(type) || (type === VISIT_TYPE && openVisits));
        const chips = [['', 'Semua', stats.sum(regionRows)]].concat(visibleTypes.map(([type, label]) => [type, label, totalsByType.get(type)]));
        host.replaceChildren(...chips.map(([type, label, totals]) =>
        {
            const chip = linkButton('', 're-chip', () => toggleType(type));
            chip.dataset.type = type;
            chip.setAttribute('aria-pressed', String(type ? state.types.has(type) : !state.types.size));
            chip.append(element('span', '', label), element('small', '', type === VISIT_TYPE ? formatNumber(openVisits) + ' belum PS' : formatNumber(totals.re) + ' RE'));
            return chip;
        }));
        if (focusedType !== null)
        {
            host.querySelector('[data-type="' + focusedType + '"]')?.focus();
        }
    }

    function toggleType(type)
    {
        if (!type)
        {
            state.types.clear();
        }
        else if (!state.types.delete(type))
        {
            state.types.add(type);
        }
        render();
    }

    function kpi(label, value, note, metric, className)
    {
        const tile = linkButton('', 're-kpi ' + (className || ''), () => openDetail({ metric, title: label }));
        tile.append(element('span', 're-kpi-label', label), element('strong', '', value), element('span', 're-kpi-note', note));
        return tile;
    }

    function balanceNote(balance)
    {
        if (endInput.value !== today)
        {
            return 'Posisi akhir ' + stats.shortDate(endInput.value);
        }
        return balance.other ? '+' + formatNumber(balance.other) + ' berstatus lain' : 'Semua berstatus STARTWORK';
    }

    function renderKpis(totals, days, balance)
    {
        const needed = stats.psNeeded(totals.ps, totals.re);
        const targetNote = !totals.re ? 'Belum ada RE pada filter ini' : needed ? 'Butuh ' + formatNumber(needed) + ' PS lagi menuju ' + stats.TARGET_PERCENT + '%' : 'Target ' + stats.TARGET_PERCENT + '% tercapai';
        const ratio = kpi('PS/RE', formatPercent(totals.ps, totals.re), targetNote, 'PS', 're-kpi-lead');
        ratio.querySelector('strong').classList.add(stats.ratioClass(totals.ps, totals.re));
        const track = element('span', 're-kpi-track');
        const fill = element('i');
        fill.style.width = (totals.re ? Math.min(100, totals.ps / totals.re * 100) : 0) + '%';
        const target = element('b');
        target.style.left = stats.TARGET_PERCENT + '%';
        track.append(fill, target);
        ratio.querySelector('strong').after(track);
        byId('reTrendCards').replaceChildren(
            ratio,
            kpi('RE', formatNumber(totals.re), formatNumber(totals.re / days, 1) + ' per hari', 'RE', 're-kpi-re'),
            kpi('PS', formatNumber(totals.ps), formatNumber(totals.ps / days, 1) + ' per hari', 'PS', 're-kpi-ps'),
            kpi('Sisa saldo', formatNumber(balance.saldo), balanceNote(balance), 'SALDO', 're-kpi-balance'),
            kpi('RE malam', formatNumber(totals.night), formatPercent(totals.night, totals.re) + ' dari RE', 'NIGHT'),
            kpi('Kendala WFM', formatNumber(totals.kendala), formatPercent(totals.kendala, totals.re) + ' dari RE', 'KENDALA')
        );
    }

    function columnPath(x, y, width, height)
    {
        const radius = Math.min(4, width / 2, height);
        return 'M' + x + ' ' + (y + height) + 'V' + (y + radius) + 'q0 ' + -radius + ' ' + radius + ' ' + -radius + 'h' + (width - 2 * radius) + 'q' + radius + ' 0 ' + radius + ' ' + radius + 'V' + (y + height) + 'Z';
    }

    function drawLine(svg, points, className)
    {
        let path = '';
        let penDown = false;
        points.forEach((point) =>
        {
            if (!point)
            {
                penDown = false;
                return;
            }
            path += (penDown ? 'L' : 'M') + point[0] + ' ' + point[1];
            penDown = true;
        });
        shape(svg, 'path', { d: path, class: 're-line-halo' });
        shape(svg, 'path', { d: path, class: className });
    }

    function tooltipFor(host)
    {
        const tooltip = element('div', 're-tooltip');
        tooltip.hidden = true;
        host.append(tooltip);
        return tooltip;
    }

    function tooltipLine(value, label, color)
    {
        const line = element('div', 're-tooltip-line');
        const key = element('i');
        key.style.background = color || 'transparent';
        line.append(key, element('strong', '', value), element('span', '', label));
        return line;
    }

    function fillTooltip(tooltip, bucket, view, typeBuckets)
    {
        const totals = bucket.totals;
        const includesToday = bucket.end === today;
        tooltip.replaceChildren(element('p', '', bucket.title + (includesToday ? ', belum penuh' : '')));
        if (view === 'hours')
        {
            HOURS.forEach(([key, label, , color]) => tooltip.append(tooltipLine(formatNumber(totals[key]), label, color)));
            tooltip.append(tooltipLine(formatNumber(totals.re), 'Total RE'));
            return;
        }
        tooltip.append(
            tooltipLine(formatNumber(totals.re), 'RE', 'var(--re-in)'),
            tooltipLine(formatNumber(totals.ps), 'PS', 'var(--re-done)'),
            tooltipLine(formatPercent(totals.ps, totals.re), 'PS/RE'),
            tooltipLine(formatNumber(totals.saldo), 'Sisa saldo')
        );
        const activeTypes = (typeBuckets || []).filter((entry) => entry.bucket.totals.re || entry.bucket.totals.ps);
        if (activeTypes.length > 1)
        {
            const table = element('table');
            const head = element('tr');
            ['Jenis', 'RE', 'PS', 'Sisa'].forEach((text) => head.append(element('th', '', text)));
            table.append(head);
            activeTypes.forEach(({ label, bucket: typeBucket }) =>
            {
                const row = element('tr');
                [label, formatNumber(typeBucket.totals.re), formatNumber(typeBucket.totals.ps), formatNumber(typeBucket.totals.saldo)].forEach((text) => row.append(element('td', '', text)));
                table.append(row);
            });
            tooltip.append(table);
        }
    }

    function placeTooltip(tooltip, host, x)
    {
        tooltip.hidden = false;
        const hostWidth = host.clientWidth;
        const width = tooltip.offsetWidth;
        const preferred = x + 16 + width <= hostWidth ? x + 16 : x - 16 - width;
        tooltip.style.left = Math.max(4, Math.min(preferred, hostWidth - width - 4)) + 'px';
    }

    function chartMaximum(buckets, view)
    {
        if (view === 'ratio')
        {
            return Math.max(100, ...buckets.map(({ totals }) => (totals.re ? totals.ps / totals.re * 100 : 0)));
        }
        return Math.max(1, ...buckets.map(({ totals }) => (view === 'hours' ? totals.re : Math.max(totals.re, totals.ps))));
    }

    function drawColumns(svg, buckets, geometry, view)
    {
        const { x, y, base, columnWidth } = geometry;
        buckets.forEach((bucket, index) =>
        {
            const left = x(index) - columnWidth / 2;
            const className = bucket.end === today ? ' is-running' : '';
            if (view === 'volume')
            {
                if (bucket.totals.re)
                {
                    shape(svg, 'path', { d: columnPath(left, y(bucket.totals.re), columnWidth, base - y(bucket.totals.re)), class: 're-column' + className });
                }
                return;
            }
            const filled = HOURS.filter(([key]) => bucket.totals[key]);
            let stacked = 0;
            filled.forEach(([key, , , color], position) =>
            {
                const bottom = y(stacked) - (position ? 2 : 0);
                stacked += bucket.totals[key];
                const height = Math.max(1, bottom - y(stacked));
                const attributes = { class: 're-hour' + className, style: 'fill:' + color };
                if (position === filled.length - 1)
                {
                    shape(svg, 'path', Object.assign(attributes, { d: columnPath(left, bottom - height, columnWidth, height) }));
                }
                else
                {
                    shape(svg, 'rect', Object.assign(attributes, { x: left, y: bottom - height, width: columnWidth, height }));
                }
            });
        });
    }

    function stripRows(view)
    {
        if (view === 'hours')
        {
            return [['RE', ({ totals }) => formatNumber(totals.re)], ['Malam', ({ totals }) => formatNumber(totals.night)]];
        }
        return [
            ['RE', ({ totals }) => formatNumber(totals.re)],
            ['PS', ({ totals }) => formatNumber(totals.ps)],
            ['PS/RE', ({ totals }) => (totals.re ? formatNumber(totals.ps / totals.re * 100) + '%' : '—')],
            ['Sisa', ({ totals }) => formatNumber(totals.saldo)]
        ];
    }

    function drawChart(buckets, typeSeries)
    {
        const view = state.view;
        const viewport = Math.max(260, chartHost.clientWidth - PLOT.axisWidth);
        const showStrip = buckets.length <= 31;
        const step = Math.max(viewport / buckets.length, showStrip ? PLOT.minStep : 8);
        const width = Math.max(viewport, step * buckets.length);
        const scale = stats.niceScale(chartMaximum(buckets, view));
        const base = PLOT.top + PLOT.height;
        const rows = showStrip ? stripRows(view) : [];
        const hasNotes = showStrip && buckets.some((bucket) => bucket.note);
        const stripTop = base + (hasNotes ? 50 : 34);
        const height = showStrip ? stripTop + rows.length * PLOT.stripRow : base + 30;
        const x = (index) => (index + 0.5) * step;
        const y = (value) => base - value / scale.maximum * PLOT.height;

        const axis = document.createElementNS(SVG_NS, 'svg');
        axis.setAttribute('class', 're-axis');
        axis.setAttribute('aria-hidden', 'true');
        axis.setAttribute('width', PLOT.axisWidth);
        axis.setAttribute('height', height);
        const plot = document.createElementNS(SVG_NS, 'svg');
        plot.setAttribute('class', 're-plot');
        plot.setAttribute('width', width);
        plot.setAttribute('height', height);
        plot.setAttribute('aria-hidden', 'true');

        scale.ticks.forEach((tick) =>
        {
            shape(axis, 'text', { x: PLOT.axisWidth - 10, y: y(tick) + 4, 'text-anchor': 'end' }, formatNumber(tick) + (view === 'ratio' ? '%' : ''));
            shape(plot, 'line', { x1: 0, x2: width, y1: y(tick), y2: y(tick), class: tick ? 're-grid' : 're-baseline' });
        });
        rows.forEach(([label], index) =>
        {
            shape(axis, 'text', { x: PLOT.axisWidth - 10, y: stripTop + index * PLOT.stripRow + 13, 'text-anchor': 'end', class: 're-strip-label' }, label);
        });

        const highlight = shape(plot, 'rect', { x: 0, y: PLOT.top - 8, width: step, height: height - PLOT.top + 8, rx: 6, class: 're-highlight', visibility: 'hidden' });
        const columnWidth = Math.max(2, Math.min(32, step * 0.62));
        if (view === 'ratio')
        {
            shape(plot, 'line', { x1: 0, x2: width, y1: y(stats.TARGET_PERCENT), y2: y(stats.TARGET_PERCENT), class: 're-target' });
            shape(plot, 'text', { x: 6, y: y(stats.TARGET_PERCENT) - 6, class: 're-target-label' }, 'Target ' + stats.TARGET_PERCENT + '%');
        }
        else
        {
            drawColumns(plot, buckets, { x, y, base, columnWidth }, view);
        }
        if (view !== 'hours')
        {
            const points = buckets.map(({ totals }, index) =>
            {
                if (view === 'ratio')
                {
                    return totals.re ? [x(index), y(totals.ps / totals.re * 100)] : null;
                }
                return [x(index), y(totals.ps)];
            });
            drawLine(plot, points, 're-line');
            points.filter(Boolean).forEach(([cx, cy]) =>
            {
                if (step >= 14 || buckets.length === 1)
                {
                    shape(plot, 'circle', { cx, cy, r: 4.5, class: 're-point' });
                }
            });
        }

        const labelEvery = Math.max(1, Math.ceil((showStrip ? 28 : 46) / step));
        buckets.forEach((bucket, index) =>
        {
            if (index % labelEvery === 0)
            {
                const isSunday = bucket.note === 'Min';
                const label = showStrip || bucket.note.length === 4 ? bucket.label : stats.shortDate(bucket.start);
                const labelX = showStrip ? x(index) : Math.max(22, Math.min(width - 22, x(index)));
                shape(plot, 'text', { x: labelX, y: base + 20, 'text-anchor': 'middle', class: 're-tick' + (isSunday ? ' is-sunday' : '') }, label);
                if (hasNotes)
                {
                    shape(plot, 'text', { x: x(index), y: base + 35, 'text-anchor': 'middle', class: 're-tick-note' + (isSunday ? ' is-sunday' : '') }, bucket.note);
                }
            }
            rows.forEach(([, read], rowIndex) =>
            {
                shape(plot, 'text', { x: x(index), y: stripTop + rowIndex * PLOT.stripRow + 13, 'text-anchor': 'middle', class: 're-strip-value' }, read(bucket));
            });
        });
        if (rows.length)
        {
            shape(axis, 'line', { x1: 0, x2: PLOT.axisWidth, y1: stripTop - 4, y2: stripTop - 4, class: 're-grid' });
            shape(plot, 'line', { x1: 0, x2: width, y1: stripTop - 4, y2: stripTop - 4, class: 're-grid' });
        }

        const scroller = element('div', 're-chart-scroll');
        scroller.tabIndex = 0;
        scroller.setAttribute('role', 'group');
        scroller.setAttribute('aria-label', VIEW_TITLES[view] + ' ' + GRANULARITY_TITLES[state.granularity] + '. Gunakan panah kiri dan kanan untuk membaca nilai, Enter untuk membuka daftar WO.');
        scroller.append(plot);
        const readout = element('p', 're-visually-hidden');
        readout.setAttribute('aria-live', 'polite');
        chartHost.replaceChildren(axis, scroller, readout);
        scroller.scrollLeft = scroller.scrollWidth;
        const tooltip = tooltipFor(chartHost);
        let activeIndex = -1;

        function activate(index)
        {
            activeIndex = Math.max(0, Math.min(buckets.length - 1, index));
            const bucket = buckets[activeIndex];
            highlight.setAttribute('x', activeIndex * step);
            highlight.setAttribute('visibility', 'visible');
            fillTooltip(tooltip, bucket, view, typeSeries.map((entry) => ({ label: entry.label, bucket: entry.buckets[activeIndex] })));
            placeTooltip(tooltip, chartHost, PLOT.axisWidth + x(activeIndex) - scroller.scrollLeft);
        }

        function deactivate()
        {
            activeIndex = -1;
            tooltip.hidden = true;
            highlight.setAttribute('visibility', 'hidden');
        }

        function openActive()
        {
            const bucket = buckets[activeIndex];
            if (bucket)
            {
                openDetail({ metric: view === 'volume' || view === 'ratio' ? 'PS' : 'RE', title: bucket.title, start: bucket.start, end: bucket.end });
            }
        }

        plot.addEventListener('pointermove', (event) => activate(Math.floor((event.clientX - plot.getBoundingClientRect().left) / step)));
        plot.addEventListener('pointerleave', deactivate);
        plot.addEventListener('click', openActive);
        scroller.addEventListener('blur', deactivate);
        scroller.addEventListener('keydown', (event) =>
        {
            const moves = { ArrowLeft: activeIndex < 0 ? buckets.length - 1 : activeIndex - 1, ArrowRight: activeIndex + 1, Home: 0, End: buckets.length - 1 };
            if (event.key in moves)
            {
                event.preventDefault();
                const target = Math.max(0, Math.min(buckets.length - 1, moves[event.key]));
                scroller.scrollLeft = x(target) - scroller.clientWidth / 2;
                activate(target);
                const { totals, title } = buckets[activeIndex];
                readout.textContent = title + ': RE ' + formatNumber(totals.re) + ', PS ' + formatNumber(totals.ps) + ', PS/RE ' + formatPercent(totals.ps, totals.re) + ', sisa saldo ' + formatNumber(totals.saldo);
            }
            else if (event.key === 'Enter')
            {
                openActive();
            }
            else if (event.key === 'Escape')
            {
                deactivate();
            }
        });
    }

    function renderLegend()
    {
        const entries = {
            volume: [['RE masuk', 'var(--re-in)', 're-key'], ['PS selesai', 'var(--re-done)', 're-key re-key-line']],
            ratio: [['PS/RE', 'var(--re-done)', 're-key re-key-line'], ['Target ' + stats.TARGET_PERCENT + '%', 'var(--muted)', 're-key re-key-target']],
            hours: HOURS.map(([, label, range, color]) => [label + ' ' + range, color, 're-key']),
            table: []
        }[state.view];
        const legend = byId('reTrendLegend');
        legend.hidden = !entries.length;
        legend.replaceChildren(...entries.map(([label, color, className]) =>
        {
            const entry = element('span', '', label);
            const key = element('i', className);
            key.style.setProperty('--re-key', color);
            entry.prepend(key);
            return entry;
        }));
    }

    function renderBucketTable(buckets)
    {
        const table = element('table', 're-table');
        const head = element('tr');
        ['Periode', 'RE', 'PS', 'PS/RE', 'Sisa saldo'].concat(HOURS.map(([, label]) => label), 'Kendala WFM').forEach((label) =>
        {
            const cell = element('th', '', label);
            cell.scope = 'col';
            head.append(cell);
        });
        const thead = element('thead');
        thead.append(head);
        const body = element('tbody');
        buckets.slice().reverse().forEach((bucket) =>
        {
            const { totals } = bucket;
            const row = element('tr');
            const title = element('th', '', bucket.title);
            title.scope = 'row';
            row.append(title);
            const cells = [['RE', totals.re], ['PS', totals.ps], ['', formatPercent(totals.ps, totals.re)], ['SALDO', totals.saldo], ['MORNING', totals.morning], ['NOON', totals.noon], ['AFTERNOON', totals.afternoon], ['NIGHT', totals.night], ['KENDALA', totals.kendala]];
            cells.forEach(([metric, value]) => row.append(metricCell(metric, value, { title: bucket.title, start: bucket.start, end: bucket.end }, totals)));
            body.append(row);
        });
        table.append(thead, body);
        byId('reTrendBuckets').replaceChildren(table);
    }

    function metricCell(metric, value, scope, totals)
    {
        const cell = element('td');
        if (!metric)
        {
            cell.textContent = value;
            if (totals)
            {
                cell.className = stats.ratioClass(totals.ps, totals.re);
            }
            return cell;
        }
        if (!value)
        {
            cell.append(element('span', 're-zero', '0'));
            return cell;
        }
        cell.append(linkButton(formatNumber(value), 're-metric-link', () => openDetail(Object.assign({ metric }, scope))));
        return cell;
    }

    function drawTypeChart(host, buckets, label)
    {
        const width = Math.max(180, host.clientWidth);
        const height = 96;
        const top = 14;
        const base = height - 18;
        const step = width / buckets.length;
        const maximum = Math.max(1, ...buckets.map(({ totals }) => Math.max(totals.re, totals.ps)));
        const x = (index) => (index + 0.5) * step;
        const y = (value) => base - value / maximum * (base - top);
        const svg = document.createElementNS(SVG_NS, 'svg');
        svg.setAttribute('width', width);
        svg.setAttribute('height', height);
        svg.setAttribute('role', 'img');
        svg.setAttribute('aria-label', 'Tren RE dan PS ' + label);
        shape(svg, 'line', { x1: 0, x2: width, y1: top, y2: top, class: 're-grid' });
        shape(svg, 'line', { x1: 0, x2: width, y1: base, y2: base, class: 're-baseline' });
        shape(svg, 'text', { x: 0, y: top - 4 }, formatNumber(maximum));
        const highlight = shape(svg, 'rect', { x: 0, y: top, width: step, height: base - top, class: 're-highlight', visibility: 'hidden' });
        drawColumns(svg, buckets, { x, y, base, columnWidth: Math.max(1.5, Math.min(18, step * 0.62)) }, 'volume');
        drawLine(svg, buckets.map(({ totals }, index) => [x(index), y(totals.ps)]), 're-line');
        if (buckets.length === 1)
        {
            shape(svg, 'circle', { cx: x(0), cy: y(buckets[0].totals.ps), r: 4.5, class: 're-point' });
        }
        shape(svg, 'text', { x: 0, y: height - 4 }, stats.shortDate(buckets[0].start));
        if (buckets.length > 1)
        {
            shape(svg, 'text', { x: width, y: height - 4, 'text-anchor': 'end' }, stats.shortDate(buckets[buckets.length - 1].end));
        }
        host.replaceChildren(svg);
        const tooltip = tooltipFor(host);
        svg.addEventListener('pointermove', (event) =>
        {
            const index = Math.max(0, Math.min(buckets.length - 1, Math.floor((event.clientX - svg.getBoundingClientRect().left) / step)));
            highlight.setAttribute('x', index * step);
            highlight.setAttribute('visibility', 'visible');
            fillTooltip(tooltip, buckets[index], 'volume');
            placeTooltip(tooltip, host, x(index));
        });
        svg.addEventListener('pointerleave', () =>
        {
            tooltip.hidden = true;
            highlight.setAttribute('visibility', 'hidden');
        });
    }

    function renderTypePanels(typeSeries, totalRe)
    {
        byId('reTrendTypeSection').hidden = typeSeries.length < 2;
        const panels = typeSeries.map((entry) =>
        {
            const panel = element('article', 're-type-panel');
            const heading = element('h5', '', entry.label);
            const ratio = element('strong', stats.ratioClass(entry.totals.ps, entry.totals.re), formatPercent(entry.totals.ps, entry.totals.re));
            const head = element('div', 're-type-head');
            head.append(heading, ratio);
            const facts = element('p', 're-type-facts');
            const scope = { title: entry.label, types: [entry.type] };
            facts.append(
                linkButton(formatNumber(entry.totals.re) + ' RE', 're-metric-link', () => openDetail(Object.assign({ metric: 'RE' }, scope))),
                linkButton(formatNumber(entry.totals.ps) + ' PS', 're-metric-link', () => openDetail(Object.assign({ metric: 'PS' }, scope))),
                linkButton(formatNumber(entry.balance.saldo) + ' sisa', 're-metric-link', () => openDetail(Object.assign({ metric: 'SALDO' }, scope))),
                element('span', '', formatPercent(entry.totals.re, totalRe) + ' dari RE')
            );
            const chart = element('div', 're-type-chart');
            panel.append(head, facts, chart);
            return { panel, chart, entry };
        });
        byId('reTrendTypePanels').replaceChildren(...panels.map(({ panel }) => panel));
        if (typeSeries.length > 1)
        {
            panels.forEach(({ chart, entry }) => drawTypeChart(chart, entry.buckets, entry.label));
        }
    }

    function renderStatistics(dailyTotals)
    {
        const summary = stats.daily(dailyTotals);
        const rows = [['re', 'RE', false], ['ps', 'PS', false], ['ratio', 'PS/RE', true]].map(([key, label, isRatio]) =>
        {
            const value = summary[key];
            const format = (number) => formatNumber(number, isRatio ? 1 : 2) + (isRatio ? '%' : '');
            const extraModes = value.modes.length > 3 ? ' dan ' + (value.modes.length - 3) + ' nilai lain' : '';
            const mode = value.modes.length ? value.modes.slice(0, 3).map(format).join(', ') + extraModes + ' (' + value.frequency + ' kali)' : 'Tidak ada yang berulang';
            const row = element('tr');
            const heading = element('th', '', label);
            heading.scope = 'row';
            row.append(heading, element('td', '', value.mean === null ? '—' : format(value.mean)), element('td', '', mode), element('td', '', String(value.count)));
            return row;
        });
        byId('reTrendStatistics').replaceChildren(...rows);
    }

    function renderNight(totals)
    {
        const facts = [
            ['RE malam', formatNumber(totals.night) + ' (' + formatPercent(totals.night, totals.re) + ')'],
            ['PS pada hari yang sama', formatNumber(totals.night_same)],
            ['Tidak PS pada hari itu', formatNumber(totals.night - totals.night_same)],
            ['PS/RE tanpa RE malam', formatPercent(totals.ps - totals.night_same, totals.re - totals.night)]
        ];
        byId('reTrendNight').replaceChildren(...facts.map(([label, value]) =>
        {
            const fact = element('div');
            fact.append(element('dt', '', label), element('dd', '', value));
            return fact;
        }));
    }

    function regionRow(label, rows, balances, className, area, sto)
    {
        const totals = stats.sum(rows);
        const row = element('tr', className);
        const heading = element('th', '', label);
        heading.scope = 'row';
        row.append(heading);
        const scope = { title: label, area, sto };
        [
            ['RE', totals.re], ['PS', totals.ps], ['', formatPercent(totals.ps, totals.re), totals], ['SALDO', stats.sumBalances(balances).saldo],
            ['MORNING', totals.morning], ['NOON', totals.noon], ['AFTERNOON', totals.afternoon], ['NIGHT', totals.night],
            ['', formatPercent(totals.night, totals.re)], ['NIGHT_NOT_SAME', totals.night - totals.night_same],
            ['KENDALA', totals.kendala], ['', formatPercent(totals.kendala, totals.re)]
        ].forEach(([metric, value, ratioTotals]) => row.append(metricCell(metric, value, scope, ratioTotals)));
        return row;
    }

    function renderRegions(rows, balances)
    {
        const area = areaSelect.value;
        const sto = stoSelect.value;
        const tableRows = area ? [] : [regionRow('Branch Palangkaraya', rows, balances, 'is-branch', '', sto)];
        SERVICE_AREAS.filter((name) => !area || name === area).forEach((name) =>
        {
            const areaRows = rows.filter((row) => row.sa === name);
            const areaBalances = balances.filter((row) => row.sa === name);
            if (!areaRows.length && !areaBalances.length && !area)
            {
                return;
            }
            tableRows.push(regionRow(name, areaRows, areaBalances, 'is-area', name, sto));
            [...new Set(areaRows.concat(areaBalances).map((row) => row.sto))].sort().forEach((code) =>
            {
                tableRows.push(regionRow(code, areaRows.filter((row) => row.sto === code), areaBalances.filter((row) => row.sto === code), 'is-sto', name, code));
            });
        });
        byId('reTrendTable').replaceChildren(...tableRows);
    }

    function insightTexts(rows, totals, typeSeries)
    {
        if (!totals.re)
        {
            return ['Tidak ada RE pada periode dan filter ini. PS yang tampil berasal dari order yang masuk sebelumnya.'];
        }
        const texts = [];
        const largest = typeSeries.slice().sort((a, b) => b.totals.re - a.totals.re)[0];
        const lowest = typeSeries.filter((entry) => entry.totals.re >= 10).sort((a, b) => a.totals.ps / a.totals.re - b.totals.ps / b.totals.re)[0];
        const needed = stats.psNeeded(totals.ps, totals.re);
        texts.push(needed ? 'Perlu ' + formatNumber(needed) + ' PS lagi untuk mencapai ' + stats.TARGET_PERCENT + '% bila RE tidak bertambah.' : 'Target ' + stats.TARGET_PERCENT + '% sudah tercapai pada filter ini.');
        if (typeSeries.length > 1)
        {
            texts.push('RE terbanyak dari ' + largest.label + ': ' + formatNumber(largest.totals.re) + ' order (' + formatPercent(largest.totals.re, totals.re) + ').');
            if (lowest)
            {
                texts.push('PS/RE terendah pada ' + lowest.label + ': ' + formatPercent(lowest.totals.ps, lowest.totals.re) + ' dari ' + formatNumber(lowest.totals.re) + ' RE. Pembanding minimal 10 RE.');
            }
        }
        if (totals.kendala)
        {
            texts.push(formatNumber(totals.kendala) + ' order masuk berakhir kendala (' + formatPercent(totals.kendala, totals.re) + '). Periksa penyebab dan tindak lanjutnya.');
        }
        const nightRegions = [...new Set(rows.map((row) => row.sto))].map((code) => ({ code, totals: stats.sum(rows.filter((row) => row.sto === code)) }))
            .filter((region) => region.totals.re >= 5 && region.totals.night).sort((a, b) => b.totals.night / b.totals.re - a.totals.night / a.totals.re);
        if (nightRegions.length)
        {
            const { code, totals: region } = nightRegions[0];
            texts.push('Porsi RE malam tertinggi di STO ' + code + ': ' + formatPercent(region.night, region.re) + ' (' + formatNumber(region.night) + ' order). Siapkan tim pagi berikutnya.');
        }
        if (totals.ps > totals.re)
        {
            texts.push('PS melebihi RE karena ada order dari periode sebelumnya yang selesai pada periode ini.');
        }
        return texts;
    }

    function syncGranularity(days)
    {
        const available = stats.availableGranularities(days);
        if (!available.includes(state.granularity))
        {
            state.granularity = stats.defaultGranularity(days);
        }
        const host = byId('reTrendGranularity');
        host.hidden = available.length < 2;
        host.querySelectorAll('button').forEach((button) => { button.hidden = !available.includes(button.dataset.reGranularity); });
        markPressed(host, 'data-re-granularity', state.granularity);
    }

    function renderCharts(rows, balances, totals)
    {
        const start = startInput.value;
        const end = endInput.value;
        const rollup = (source, balance) => stats.withBalances(stats.rollup(source, start, end, state.granularity), balance.saldo);
        const buckets = rollup(rows, stats.sumBalances(balances));
        const typeSeries = chartedTypes().map(([type, label]) => ({ type, label, rows: rows.filter((row) => belongsTo(row, type)), balance: stats.sumBalances(balances.filter((row) => belongsTo(row, type))) }))
            .filter((entry) => entry.rows.length || entry.balance.saldo)
            .map((entry) => Object.assign(entry, { totals: stats.sum(entry.rows), buckets: rollup(entry.rows, entry.balance) }));
        byId('reTrendChartTitle').textContent = VIEW_TITLES[state.view] + ' ' + GRANULARITY_TITLES[state.granularity];
        markPressed(byId('reTrendViews'), 'data-re-view', state.view);
        renderLegend();
        const showsTable = state.view === 'table';
        chartHost.hidden = showsTable;
        byId('reTrendBuckets').hidden = !showsTable;
        if (showsTable)
        {
            renderBucketTable(buckets);
        }
        else
        {
            drawChart(buckets, typeSeries);
        }
        renderTypePanels(typeSeries, totals.re);
        return typeSeries;
    }

    function render()
    {
        const regionRows = rowsInRegion(state.rows);
        const regionBalances = rowsInRegion(state.balances);
        const rows = rowsOfChosenTypes(regionRows);
        const balances = rowsOfChosenTypes(regionBalances);
        const totals = stats.sum(rows);
        const days = stats.dayCount(startInput.value, endInput.value);
        results.hidden = false;
        renderTypeFilter(regionRows, regionBalances);
        renderKpis(totals, days, stats.sumBalances(balances));
        syncGranularity(days);
        const typeSeries = renderCharts(rows, balances, totals);
        renderStatistics(stats.rollup(rows, startInput.value, endInput.value, 'day').map((bucket) => bucket.totals));
        renderNight(totals);
        renderRegions(rows, balances);
        byId('reTrendInsights').replaceChildren(...insightTexts(rows, totals, typeSeries).map((text) => element('li', '', text)));
        const observedAt = new Date(state.observedAt).toLocaleTimeString('id-ID', { timeZone: 'Asia/Jakarta', hour: '2-digit', minute: '2-digit' });
        statusText.textContent = stats.rangeLabel(startInput.value, endInput.value) + ' ' + endInput.value.slice(0, 4) + ', ' + regionLabel(areaSelect.value, stoSelect.value) + '. ' + typeSelectionLabel() + '. Data pukul ' + observedAt + ' WIB' + (endInput.value === today ? ', hari ini belum penuh.' : '.');
        renderedWidth = chartHost.clientWidth;
        savePreferences();
    }

    function requestMessage(request, fallback)
    {
        if (request.status === 401)
        {
            return 'Sesi berakhir. Muat ulang halaman lalu masuk kembali.';
        }
        return request.responseJSON?.error || fallback;
    }

    function load()
    {
        const start = startInput.value;
        const end = endInput.value;
        markPressed(byId('reTrendPresets'), 'data-re-preset', state.preset);
        pendingSummary?.abort();
        if (!start || !end || start > end || end > today || stats.dayCount(start, end) > 366)
        {
            statusText.textContent = 'Periksa tanggal. Tanggal awal tidak boleh melewati tanggal akhir, dan rentang paling lama 366 hari.';
            results.hidden = true;
            return;
        }
        if (state.loadedRange === start + '|' + end)
        {
            render();
            return;
        }
        statusText.textContent = 'Memuat data tren…';
        root.setAttribute('aria-busy', 'true');
        const request = jQuery.ajax({ url: '/ajax/order-trend/summary', method: 'POST', dataType: 'json', data: { start, end } });
        pendingSummary = request;
        request.done((payload) =>
        {
            const toObjects = (rows, columns) => rows.map((values) => Object.fromEntries(columns.map((column, index) => [column, values[index]])));
            state.rows = toObjects(payload.rows, payload.columns);
            state.balances = toObjects(payload.balances, payload.balance_columns);
            state.observedAt = payload.observed_at;
            state.loadedRange = start + '|' + end;
            refreshStoOptions(stoSelect.value || state.sto);
            render();
        }).fail((failure) =>
        {
            if (failure.statusText !== 'abort')
            {
                statusText.textContent = requestMessage(failure, 'Data tren gagal dimuat. Periksa koneksi lalu coba lagi.');
                results.hidden = true;
                state.loadedRange = '';
            }
        }).always(() =>
        {
            if (pendingSummary === request)
            {
                pendingSummary = null;
                root.removeAttribute('aria-busy');
            }
        });
    }

    function describeDetailScope()
    {
        const isBalance = detailQuery.metric === 'SALDO' || detailQuery.metric === 'OPEN';
        const typeNames = detailQuery.types.length ? detailQuery.types.map((type) => TYPE_LABELS[type]).join(', ') : 'Semua jenis order';
        const period = isBalance ? 'Posisi ' + stats.shortDate(detailQuery.end) : stats.rangeLabel(detailQuery.start, detailQuery.end);
        byId('reTrendDetailScope').textContent = period + ' ' + detailQuery.end.slice(0, 4) + ', ' + regionLabel(detailQuery.sa, detailQuery.sto) + '. ' + typeNames + '.';
    }

    function openDetail(scope)
    {
        detailQuery = {
            metric: scope.metric,
            sa: scope.area ?? areaSelect.value,
            sto: scope.sto ?? stoSelect.value,
            types: scope.types || [...state.types],
            start: scope.start || startInput.value,
            end: scope.end || endInput.value,
            q: '',
            page: 1
        };
        byId('reTrendDetailTitle').textContent = 'Rincian WO: ' + scope.title;
        describeDetailScope();
        byId('reTrendDetailMetric').value = scope.metric;
        byId('reTrendDetailSearch').value = '';
        if (!detailDialog.open)
        {
            detailDialog.showModal();
        }
        loadDetails();
    }

    function detailRow(order)
    {
        const row = element('tr');
        const identity = element('td');
        identity.append(element('strong', '', order.canonical_order_id), element('small', '', order.work_order_no || '—'));
        row.append(identity);
        [order.service_area + ' / ' + (order.sto || 'Belum mapping'), order.order_category, order.re_at, order.ps_at, order.final_status, order.technician, order.field_status].forEach((value) => row.append(element('td', '', value || '—')));
        const action = element('td', '', order.work_order_id ? undefined : '—');
        if (order.work_order_id)
        {
            const link = element('a', 'text-link', 'Buka detail');
            link.href = '/work-orders/' + encodeURIComponent(order.work_order_id);
            link.target = '_blank';
            link.rel = 'noopener';
            action.append(link);
        }
        row.append(action);
        return row;
    }

    function loadDetails()
    {
        const previous = byId('reTrendDetailPrevious');
        const next = byId('reTrendDetailNext');
        const detailStatus = byId('reTrendDetailStatus');
        pendingDetails?.abort();
        previous.disabled = next.disabled = true;
        detailStatus.textContent = 'Memuat daftar WO…';
        pendingDetails = jQuery.ajax({ url: '/ajax/order-trend/details', method: 'POST', dataType: 'json', traditional: true, data: detailQuery });
        pendingDetails.done((payload) =>
        {
            const pageCount = Math.max(1, Math.ceil(payload.total / payload.per_page));
            byId('reTrendDetailRows').replaceChildren(...payload.rows.map(detailRow));
            detailStatus.textContent = payload.total ? formatNumber(payload.total) + ' WO sesuai filter' : 'Tidak ada WO yang cocok. Ubah jenis rincian atau kata pencarian.';
            byId('reTrendDetailPage').textContent = 'Halaman ' + payload.page + ' dari ' + pageCount;
            previous.disabled = payload.page <= 1;
            next.disabled = payload.page >= pageCount;
        }).fail((failure) =>
        {
            if (failure.statusText !== 'abort')
            {
                byId('reTrendDetailRows').replaceChildren();
                detailStatus.textContent = requestMessage(failure, 'Daftar WO gagal dimuat. Periksa koneksi lalu coba lagi.');
            }
        });
    }

    function changeDetailPage(offset)
    {
        detailQuery.page += offset;
        loadDetails();
    }

    function bindControls()
    {
        byId('reTrendForm').addEventListener('submit', (event) => event.preventDefault());
        byId('reTrendPresets').addEventListener('click', (event) =>
        {
            const button = event.target.closest('[data-re-preset]');
            if (button)
            {
                state.preset = button.dataset.rePreset;
                [startInput.value, endInput.value] = stats.presetRange(state.preset, today);
                load();
            }
        });
        [startInput, endInput].forEach((input) => input.addEventListener('change', () =>
        {
            state.preset = '';
            load();
        }));
        areaSelect.addEventListener('change', () =>
        {
            refreshStoOptions('');
            load();
        });
        stoSelect.addEventListener('change', load);
        byId('reTrendViews').addEventListener('click', (event) =>
        {
            const button = event.target.closest('[data-re-view]');
            if (button)
            {
                state.view = button.dataset.reView;
                render();
            }
        });
        byId('reTrendGranularity').addEventListener('click', (event) =>
        {
            const button = event.target.closest('[data-re-granularity]');
            if (button)
            {
                state.granularity = button.dataset.reGranularity;
                render();
            }
        });
        byId('reTrendDetailClose').addEventListener('click', () => detailDialog.close());
        detailDialog.addEventListener('close', () => pendingDetails?.abort());
        byId('reTrendDetailForm').addEventListener('submit', (event) =>
        {
            event.preventDefault();
            Object.assign(detailQuery, { q: byId('reTrendDetailSearch').value, page: 1 });
            loadDetails();
        });
        byId('reTrendDetailMetric').addEventListener('change', (event) =>
        {
            Object.assign(detailQuery, { metric: event.target.value, page: 1 });
            describeDetailScope();
            loadDetails();
        });
        byId('reTrendDetailPrevious').addEventListener('click', () => changeDetailPage(-1));
        byId('reTrendDetailNext').addEventListener('click', () => changeDetailPage(1));
    }

    function watchVisibility()
    {
        const observer = new IntersectionObserver((entries) =>
        {
            if (entries.some((entry) => entry.isIntersecting))
            {
                observer.disconnect();
                load();
            }
        }, { rootMargin: '200px' });
        observer.observe(root);
        new ResizeObserver(() =>
        {
            if (!results.hidden && !chartHost.hidden && Math.abs(chartHost.clientWidth - renderedWidth) > 4)
            {
                window.requestAnimationFrame(render);
            }
        }).observe(root);
    }

    restorePreferences();
    bindControls();
    jQuery(watchVisibility);
})();
