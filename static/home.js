(function ()
{
    'use strict';

    const TARGET = 85;
    const DAY_MS = 86400000;
    const CHART = { height: 200, side: 28, top: 34, bottom: 150 };
    const AREAS = [['SA PALANGKARAYA', 'Palangkaraya'], ['SA MUARA TEWEH', 'Muara Teweh']];
    const page = document.getElementById('homePage');
    const selectedDate = page.dataset.date;

    function element(tag, text, className)
    {
        const node = document.createElement(tag);
        if (text !== undefined)
        {
            node.textContent = text;
        }
        if (className)
        {
            node.className = className;
        }
        return node;
    }

    function shape(tag, attributes, text)
    {
        const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
        Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value));
        if (text !== undefined)
        {
            node.textContent = text;
        }
        return node;
    }

    function post(path, data)
    {
        return jQuery.ajax({ url: path, method: 'POST', data: data, dataType: 'json' });
    }

    function percent(totals)
    {
        return totals.re ? totals.ps / totals.re * 100 : null;
    }

    function percentText(totals)
    {
        const value = percent(totals);
        return value === null ? 'N/A' : value.toLocaleString('id-ID', { maximumFractionDigits: 1 }) + '%';
    }

    function missingPs(totals)
    {
        return Math.max(0, Math.ceil(totals.re * TARGET / 100 - totals.ps));
    }

    function rateTag(totals)
    {
        const value = percent(totals);
        return element('span', percentText(totals), 'gp-tag ' + (value === null ? 'none' : value >= TARGET ? 'good' : 'late'));
    }

    function showOrders(result)
    {
        document.querySelectorAll('[data-task]').forEach(function (item)
        {
            item.querySelector('b').textContent = result.counts[item.dataset.task];
        });
        const due = document.querySelector('[data-task="due"]');
        due.classList.toggle('is-urgent', result.counts.due > 0);
        if (result.counts.due)
        {
            due.querySelector('a').className = 'primary-btn';
        }
        if (result.overdue && result.overdue.days > 0)
        {
            due.querySelector('small').textContent = 'Paling lama lewat ' + result.overdue.days + ' hari' + (result.overdue.sto ? ', STO ' + result.overdue.sto : '');
        }
        document.getElementById('orderFreshness').textContent = 'Data order pukul ' + result.updated;
    }

    function showOrdersUnavailable()
    {
        document.querySelectorAll('[data-task] b').forEach((number) => { number.textContent = '?'; });
        document.getElementById('orderFreshness').textContent = 'Data order belum bisa dimuat';
    }

    function dayBefore(date, distance)
    {
        return new Date(Date.parse(date + 'T00:00:00Z') - distance * DAY_MS).toISOString().slice(0, 10);
    }

    function totalOf(rows)
    {
        return rows.reduce((totals, row) => ({
            re: totals.re + row.morning + row.noon + row.afternoon + row.night,
            ps: totals.ps + row.ps
        }), { re: 0, ps: 0 });
    }

    function showToday(totals)
    {
        const area = document.getElementById('rateToday');
        const value = percent(totals);
        const heading = element('p', undefined, 'gp-rate');
        heading.append(element('strong', percentText(totals)));
        const figures = element('dl', undefined, 'gp-figures');
        [[totals.re, 'order masuk (RE)'], [totals.ps, 'selesai (PS)'], [missingPs(totals), 'PS lagi ke target']].forEach(function ([number, label])
        {
            const figure = element('div');
            figure.append(element('dt', label), element('dd', number.toLocaleString('id-ID')));
            figures.append(figure);
        });
        if (value === null)
        {
            heading.append(element('span', 'Belum ada order masuk', 'gp-tag none'));
            area.replaceChildren(heading, figures);
            return;
        }
        heading.append(element('span', value >= TARGET ? 'Target tercapai' : 'Di bawah target', 'gp-tag ' + (value >= TARGET ? 'good' : 'late')));
        const progress = element('div', undefined, 'gp-progress' + (value >= TARGET ? '' : ' is-low'));
        const fill = element('i');
        const mark = element('span');
        const label = element('em', 'target ' + TARGET + '%');
        fill.style.width = Math.min(100, value) + '%';
        mark.style.left = TARGET + '%';
        label.style.left = TARGET + '%';
        progress.append(fill, mark, label);
        area.replaceChildren(heading, progress, figures);
    }

    function showWeek(days)
    {
        const measured = days.filter((day) => percent(day) !== null);
        const area = document.getElementById('rateWeek');
        if (!measured.length)
        {
            area.replaceChildren(element('p', 'Belum ada order masuk pada tujuh hari ini.', 'gp-note'));
            return;
        }
        const width = Math.max(280, area.clientWidth);
        const highest = Math.max(100, ...measured.map(percent));
        const lowest = Math.max(0, Math.min(TARGET, ...measured.map(percent)) - 10);
        const vertical = (value) => CHART.bottom - (value - lowest) / (highest - lowest) * (CHART.bottom - CHART.top);
        const horizontal = (index) => CHART.side + index * (width - CHART.side * 2) / (days.length - 1);
        const summary = days.map((day) => day.label + ' ' + percentText(day)).join(', ');
        const chart = shape('svg', { viewBox: '0 0 ' + width + ' ' + CHART.height, width: width, height: CHART.height, class: 'gp-chart', role: 'img', 'aria-label': 'Capaian PS/RE: ' + summary + '. Target ' + TARGET + '%.' });
        chart.append(shape('line', { x1: 0, x2: width, y1: vertical(TARGET), y2: vertical(TARGET) }));
        let segment = [];
        const drawSegment = function ()
        {
            if (segment.length > 1)
            {
                chart.append(shape('polyline', { points: segment.join(' ') }));
            }
            segment = [];
        };
        days.forEach(function (day, index)
        {
            const value = percent(day);
            if (value === null)
            {
                drawSegment();
                return;
            }
            segment.push(horizontal(index) + ',' + vertical(value));
        });
        drawSegment();
        days.forEach(function (day, index)
        {
            const value = percent(day);
            chart.append(shape('text', { x: horizontal(index), y: CHART.height - 10 }, day.label));
            if (value === null)
            {
                chart.append(shape('text', { x: horizontal(index), y: CHART.bottom }, 'N/A'));
                return;
            }
            const reached = value >= TARGET;
            chart.append(
                shape('circle', { cx: horizontal(index), cy: vertical(value), r: 5, class: reached ? '' : 'is-low' }),
                shape('text', { x: horizontal(index), y: vertical(value) + (reached ? -14 : 24), class: 'gp-chart-value' }, Math.round(value) + '%')
            );
        });
        area.replaceChildren(chart, element('p', 'Garis putus-putus adalah target ' + TARGET + '%.', 'gp-note'));
    }

    function showAreas(rows)
    {
        const body = document.getElementById('rateAreas');
        body.replaceChildren(...AREAS.map(function ([code, name])
        {
            const totals = totalOf(rows.filter((row) => row.sa === code));
            const line = element('tr');
            [['Wilayah', name], ['RE', totals.re], ['PS', totals.ps]].forEach(function ([label, value])
            {
                const cell = element('td', value);
                cell.dataset.label = label;
                line.append(cell);
            });
            const rate = element('td');
            rate.dataset.label = 'Capaian';
            rate.append(rateTag(totals));
            if (missingPs(totals))
            {
                rate.append(element('small', 'kurang ' + missingPs(totals) + ' PS'));
            }
            line.append(rate);
            return line;
        }));
    }

    function showRates(result)
    {
        const rows = result.rows.map((values) => Object.fromEntries(result.columns.map((name, index) => [name, values[index]])));
        const dayName = new Intl.DateTimeFormat('id-ID', { weekday: 'short', timeZone: 'UTC' });
        const days = [6, 5, 4, 3, 2, 1, 0].map(function (distance)
        {
            const date = dayBefore(selectedDate, distance);
            return Object.assign({ label: dayName.format(new Date(date + 'T00:00:00Z')) }, totalOf(rows.filter((row) => row.day === date)));
        });
        showToday(days[days.length - 1]);
        showWeek(days);
        window.addEventListener('resize', () => showWeek(days));
        showAreas(rows.filter((row) => row.day === selectedDate));
    }

    function showRatesUnavailable()
    {
        ['rateToday', 'rateWeek'].forEach((id) => document.getElementById(id).replaceChildren(element('p', 'Data capaian belum bisa dimuat. Coba lagi sebentar.', 'gp-note')));
        const cell = element('td', 'Belum bisa dimuat');
        cell.colSpan = 4;
        const line = element('tr', undefined, 'gp-empty');
        line.append(cell);
        document.getElementById('rateAreas').replaceChildren(line);
    }

    post('/ajax/work-orders/summary?date=' + encodeURIComponent(selectedDate), {}).done(showOrders).fail(showOrdersUnavailable);
    post('/ajax/order-trend/summary', { start: dayBefore(selectedDate, 6), end: selectedDate }).done(showRates).fail(showRatesUnavailable);
})();
