(function ()
{
    'use strict';

    const LAST_FILTER_KEY = 'sa.dispatch.lastUrl';
    const SEARCH_DELAY = 350;
    const FIRST_CHECK_DELAY = 5000;
    const CHECK_DELAY = 30000;
    const SETTLING_DELAY = 10000;
    const FAILURE_DELAY = 60000;
    const STO_BY_AREA = {
        'SA PALANGKARAYA': ['PLK', 'PYM', 'KKN', 'KRI', 'KSO'],
        'SA MUARA TEWEH': ['AMP', 'BNT', 'PPS', 'MTW', 'KKP', 'PRC', 'TML']
    };
    const page = document.getElementById('orderPage');
    const form = document.getElementById('orderFilterForm');

    function remember(action)
    {
        try
        {
            return action(window.localStorage);
        }
        catch (error)
        {
            return null;
        }
    }

    function reopenLastFilter()
    {
        const params = new URLSearchParams(location.search);
        if (params.has('reset'))
        {
            remember((storage) => storage.removeItem(LAST_FILTER_KEY));
            return false;
        }
        const last = remember((storage) => storage.getItem(LAST_FILTER_KEY));
        if (!location.search && last)
        {
            const target = new URL(last, location.origin);
            if (target.origin === location.origin && target.pathname === location.pathname && target.search)
            {
                location.replace(target.href);
                return true;
            }
        }
        const kept = ['date', 'tampil', 'page', 'limit'];
        kept.forEach((name) => params.delete(name));
        const query = params.toString();
        remember((storage) => query ? storage.setItem(LAST_FILTER_KEY, location.pathname + '?' + query) : storage.removeItem(LAST_FILTER_KEY));
        return false;
    }

    function request(path, data, automatic)
    {
        return jQuery.ajax({
            url: '/ajax/work-orders/' + path + location.search,
            method: 'POST',
            data: Object.assign({ loaded_at: page.dataset.loadedAt, version: automatic ? '' : page.dataset.version }, data),
            headers: automatic ? { 'X-Automatic-Refresh': '1' } : {},
            dataType: 'json'
        });
    }

    function setText(element, text)
    {
        if (element.textContent !== text)
        {
            element.textContent = text;
        }
    }

    function showPageFigures(figures)
    {
        const groups = form.elements.dispatch_group;
        const chosenGroup = groups.value;
        page.dataset.version = figures.version;
        setText(document.getElementById('orderUpdated'), figures.updated);
        Object.entries(figures.counts).forEach(function ([kind, count])
        {
            document.querySelectorAll('[data-list="' + kind + '"] b').forEach((badge) => setText(badge, String(count)));
        });
        setText(document.querySelector('[data-panel="idle"] b'), figures.idle === null ? '?' : String(figures.idle));
        document.getElementById('freeList').innerHTML = figures.free_html;
        groups.innerHTML = figures.groups_html;
        groups.value = chosenGroup;
    }

    function replaceKeepingFocus(container, html)
    {
        const active = container.contains(document.activeElement) ? document.activeElement : null;
        const caret = active && active.type === 'search' ? active.selectionStart : null;
        const key = ['id', 'data-id', 'data-technician', 'data-expand', 'href'].find((name) => active && active.hasAttribute(name));
        const value = key ? active.getAttribute(key) : '';
        container.innerHTML = html;
        return function ()
        {
            const match = Array.from(container.querySelectorAll('[' + (key || 'id') + ']')).find((element) => key && element.getAttribute(key) === value);
            if (match)
            {
                match.focus({ preventScroll: true });
                if (caret !== null)
                {
                    match.setSelectionRange(caret, caret);
                }
            }
        };
    }

    function failureText(response)
    {
        return (response.responseJSON && response.responseJSON.error) || 'Data belum bisa dimuat. Periksa koneksi lalu coba lagi.';
    }

    function createList(options)
    {
        const state = { start: 0, total: 0, kind: 'all', technician: '', search: '' };
        const steps = options.root.querySelectorAll('[data-page-step]');
        const length = Number(page.dataset.length);
        let latest = 0;

        function showRange()
        {
            const last = Math.min(state.start + length, state.total);
            options.range.textContent = state.total ? (state.start + 1) + '–' + last + ' dari ' + state.total + ' order' : '0 order';
            steps[0].disabled = state.start === 0;
            steps[1].disabled = last >= state.total;
        }

        function load(changes, automatic)
        {
            const next = Object.assign({}, state, { start: 0 }, changes);
            const ticket = latest += 1;
            options.rows.setAttribute('aria-busy', 'true');
            return request('rows', { kind: next.kind, technician: next.technician, search: next.search, start: next.start }, automatic)
                .done(function (result)
                {
                    if (ticket !== latest)
                    {
                        return;
                    }
                    Object.assign(state, next, { total: result.total });
                    replaceKeepingFocus(options.rows, result.html)();
                    options.message('');
                    showRange();
                    if (options.loaded)
                    {
                        options.loaded(result.page);
                    }
                })
                .fail(function (response)
                {
                    if (ticket === latest && !automatic)
                    {
                        options.message(failureText(response));
                    }
                })
                .always(function ()
                {
                    if (ticket === latest)
                    {
                        options.rows.removeAttribute('aria-busy');
                    }
                });
        }

        steps.forEach((button) => button.addEventListener('click', function ()
        {
            load({ start: Math.max(0, state.start + Number(button.dataset.pageStep) * length) }).done(() => options.focus.focus());
        }));

        function reload()
        {
            return load({ start: state.start }, true).then(function (result)
            {
                const lastPage = Math.max(0, Math.ceil(result.total / length) - 1) * length;
                return result.start > lastPage ? load({ start: lastPage }, true) : result;
            });
        }

        return { load: load, reload: reload, begin: (values) => { Object.assign(state, values); showRange(); } };
    }

    function setupOrderList()
    {
        const listArea = document.getElementById('orderList');
        const panelArea = document.getElementById('orderPanel');
        const title = document.getElementById('listTitle');
        const message = document.getElementById('listMessage');
        const switches = document.querySelectorAll('[data-list], [data-panel]');
        let panelTicket = 0;
        let openedPanel = '';

        function showMessage(text)
        {
            message.textContent = text;
            message.hidden = !text;
        }

        function mark(selected)
        {
            switches.forEach((button) => button.setAttribute('aria-pressed', String(button === selected)));
            title.textContent = selected ? selected.firstChild.textContent.trim() : 'Daftar order';
        }

        const list = createList({
            root: listArea, rows: document.getElementById('orderRows'), range: document.getElementById('orderRange'), focus: title, message: showMessage, loaded: showPageFigures
        });
        list.begin({ kind: page.dataset.kind, total: Number(page.dataset.total) });
        mark(document.querySelector('[data-list="' + page.dataset.kind + '"]'));

        function openList(button)
        {
            panelTicket += 1;
            openedPanel = '';
            mark(button);
            panelArea.hidden = true;
            listArea.hidden = false;
            document.getElementById('orderLayout').classList.remove('is-wide');
            const url = new URL(location.href);
            url.searchParams.set('tampil', button.dataset.list);
            history.replaceState(null, '', url);
            list.load({ kind: button.dataset.list });
        }

        function openPanel(button)
        {
            const name = button.dataset.panel;
            const ticket = panelTicket += 1;
            openedPanel = name;
            mark(document.querySelector('.gp-tabs [data-panel="' + name + '"], .gp-chips [data-panel="' + name + '"]'));
            document.getElementById('orderLayout').classList.add('is-wide');
            listArea.hidden = true;
            panelArea.hidden = false;
            panelArea.innerHTML = '<p class="gp-note">Memuat…</p>';
            showMessage('');
            request(name, {})
                .done(function (result)
                {
                    if (ticket === panelTicket)
                    {
                        panelArea.innerHTML = result.html;
                        showPageFigures(result.page);
                        title.focus();
                    }
                })
                .fail(function (response)
                {
                    if (ticket === panelTicket)
                    {
                        panelArea.replaceChildren();
                        showMessage(failureText(response));
                    }
                });
        }

        function setExpanded(toggle, open)
        {
            toggle.setAttribute('aria-expanded', String(open));
            panelArea.querySelectorAll('[data-group="' + toggle.dataset.expand + '"]').forEach((row) => { row.hidden = !open; });
        }

        function reloadPanel()
        {
            const ticket = panelTicket;
            return request(openedPanel, {}, true).done(function (result)
            {
                if (ticket !== panelTicket)
                {
                    return;
                }
                const fields = Array.from(panelArea.querySelectorAll('input, select'), (field) => [field.id, field.value]);
                const expanded = Array.from(panelArea.querySelectorAll('[aria-expanded="true"][data-expand]'), (toggle) => toggle.dataset.expand);
                const restoreFocus = replaceKeepingFocus(panelArea, result.html);
                fields.forEach(([id, value]) => { document.getElementById(id).value = value; });
                panelArea.querySelectorAll('[data-expand]').forEach((toggle) => setExpanded(toggle, expanded.includes(toggle.dataset.expand)));
                filterTechnicians();
                restoreFocus();
                showPageFigures(result.page);
            });
        }

        function isBeingRead()
        {
            return Boolean(document.querySelector('dialog[open]') || panelArea.querySelector('details[open]'));
        }

        setupLiveUpdates({ reload: () => openedPanel ? reloadPanel() : list.reload(), isBeingRead: isBeingRead });
        switches.forEach((button) => button.addEventListener('click', () => button.dataset.list ? openList(button) : openPanel(button)));
        panelArea.addEventListener('input', filterTechnicians);
        panelArea.addEventListener('change', filterTechnicians);
        panelArea.addEventListener('click', function (event)
        {
            const toggle = event.target.closest('[data-expand]');
            if (!toggle)
            {
                return;
            }
            setExpanded(toggle, toggle.getAttribute('aria-expanded') !== 'true');
        });
    }

    function setupLiveUpdates(view)
    {
        const freshness = document.getElementById('orderFreshness');
        let timer = null;
        let checking = false;

        function plan(delay)
        {
            window.clearTimeout(timer);
            if (!document.hidden)
            {
                timer = window.setTimeout(check, delay);
            }
        }

        function report(text, delay)
        {
            checking = false;
            setText(freshness, text);
            plan(delay);
        }

        function reportFailure(response)
        {
            if (response.status === 401)
            {
                checking = true;
                setText(freshness, failureText(response));
                return;
            }
            report('Pembaruan tertunda, dicoba lagi otomatis', FAILURE_DELAY);
        }

        function check()
        {
            if (checking)
            {
                return;
            }
            checking = true;
            request('version', {}, true).done(function (result)
            {
                if (result.refreshing)
                {
                    report('Data baru sedang dihitung', SETTLING_DELAY);
                }
                else if (result.version === page.dataset.version)
                {
                    report('Diperbarui otomatis', CHECK_DELAY);
                }
                else if (view.isBeingRead())
                {
                    report('Data baru tampil setelah jendela atau rincian ditutup', SETTLING_DELAY);
                }
                else
                {
                    view.reload().then(() => report('Diperbarui otomatis', CHECK_DELAY), reportFailure);
                }
            }).fail(reportFailure);
        }

        document.addEventListener('visibilitychange', () => document.hidden ? window.clearTimeout(timer) : check());
        plan(FIRST_CHECK_DELAY);
    }

    function filterTechnicians()
    {
        const search = document.getElementById('technicianSearch');
        const schedule = document.getElementById('technicianSchedule');
        if (!search || !schedule)
        {
            return;
        }
        const needle = search.value.trim().toLowerCase();
        document.querySelectorAll('[data-technician-row]').forEach(function (row)
        {
            const matches = row.dataset.search.toLowerCase().includes(needle) && (!schedule.value || row.dataset.schedule === schedule.value);
            row.hidden = !matches;
        });
    }

    function setupTechnicianDialog()
    {
        const dialog = document.getElementById('technicianDialog');
        const title = document.getElementById('technicianDialogTitle');
        const search = document.getElementById('technicianOrderSearch');
        const kind = document.getElementById('technicianOrderKind');
        const rows = document.getElementById('technicianRows');
        const range = document.getElementById('technicianRange');
        const list = createList({ root: dialog, rows: rows, range: range, focus: search, message: (text) => { if (text) { range.textContent = text; } } });
        let waiting = null;
        document.addEventListener('click', function (event)
        {
            const button = event.target.closest('[data-technician]');
            if (!button)
            {
                return;
            }
            title.textContent = 'Order ' + button.dataset.name;
            search.value = '';
            kind.value = button.dataset.kind;
            rows.replaceChildren();
            range.textContent = 'Memuat…';
            dialog.showModal();
            list.load({ technician: button.dataset.technician, kind: button.dataset.kind, search: '' });
        });
        kind.addEventListener('change', () => list.load({ kind: kind.value }));
        search.addEventListener('input', function ()
        {
            window.clearTimeout(waiting);
            waiting = window.setTimeout(() => list.load({ search: search.value.trim() }), SEARCH_DELAY);
        });
        document.getElementById('technicianDialogClose').addEventListener('click', () => dialog.close());
    }

    function setupFilters()
    {
        const area = form.elements.service_area;
        const sto = form.elements.sto2;
        const allowed = STO_BY_AREA[area.value];
        Array.from(sto.options).forEach(function (option)
        {
            option.disabled = Boolean(allowed && option.value && !allowed.includes(option.value));
        });
        area.addEventListener('change', function ()
        {
            sto.value = '';
            form.requestSubmit();
        });
        [sto, form.elements.dispatch_group].forEach((control) => control.addEventListener('change', () => form.requestSubmit()));
        form.addEventListener('formdata', function (event)
        {
            Array.from(event.formData.entries()).forEach(([name, value]) => { if (!value) { event.formData.delete(name); } });
            if (!Array.from(event.formData.keys()).some((name) => name !== 'date'))
            {
                event.formData.set('reset', '1');
            }
        });
    }

    const technicians = JSON.parse(document.getElementById('technicianChoices').textContent);

    function plain(value)
    {
        return String(value || '').toLowerCase().replace(/[^a-z0-9]/g, '');
    }

    function lettersInOrder(needle, text)
    {
        let position = -1;
        return Array.from(needle).every((letter) => (position = text.indexOf(letter, position + 1)) >= 0);
    }

    function technicianLabel(technician)
    {
        return [technician.full_name || '-', technician.nik, technician.sto && 'STO ' + technician.sto].filter(Boolean).join(' · ');
    }

    function createTechnicianPicker(prefix, emptyLabel)
    {
        const input = document.getElementById(prefix + 'Search');
        const chosen = document.getElementById(prefix);
        const results = document.getElementById(prefix + 'Results');
        const picker = input.closest('.tech-picker');

        function choose(technician)
        {
            chosen.value = technician ? String(technician.id) : '';
            input.value = technician ? technicianLabel(technician) : '';
            results.hidden = true;
            if (window.SAAssignAttendance)
            {
                window.SAAssignAttendance.selection(chosen);
            }
        }

        function addResult(text, detail, technician)
        {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'tech-result';
            button.textContent = text;
            if (technician)
            {
                button.dataset.technicianId = String(technician.id);
                const small = document.createElement('small');
                small.textContent = detail;
                button.append(small);
            }
            button.addEventListener('click', () => choose(technician));
            results.append(button);
        }

        function render()
        {
            const needle = plain(input.value);
            results.replaceChildren();
            if (emptyLabel && !needle)
            {
                addResult(emptyLabel, '', null);
            }
            technicians
                .filter(function (technician)
                {
                    const text = plain((technician.full_name || '') + (technician.nik || ''));
                    return text.includes(needle) || lettersInOrder(needle, text);
                })
                .slice(0, 12)
                .forEach((technician) => addResult(technician.full_name || '-', 'NIK ' + (technician.nik || '-') + (technician.sto ? ' · STO ' + technician.sto : ''), technician));
            results.hidden = !results.childElementCount;
        }

        results.addEventListener('pointerdown', (event) => event.preventDefault());
        picker.addEventListener('focusout', function (event)
        {
            if (!picker.contains(event.relatedTarget))
            {
                results.hidden = true;
            }
        });
        input.addEventListener('input', function ()
        {
            chosen.value = '';
            render();
        });
        input.addEventListener('focus', render);
        return { set: (id) => choose(technicians.find((technician) => String(technician.id) === String(id)) || null) };
    }

    function setupAssignment()
    {
        const dialog = document.getElementById('assignDialog');
        const assignForm = document.getElementById('assignForm');
        const statusForm = document.getElementById('assignStatusForm');
        const notify = document.getElementById('assignNotify');
        const mainPicker = createTechnicianPicker('assignMain', '');
        const partnerPicker = createTechnicianPicker('assignPartner', 'Sendiri');

        function describeNotification()
        {
            document.getElementById('notifyLabel').textContent = notify.checked ? 'Kirim ke Telegram teknisi' : 'Simpan tanpa pesan';
            document.getElementById('notifyHint').textContent = notify.checked ? 'Teknisi menerima order dan tombol progres.' : 'Teknisi tidak menerima pesan Telegram.';
            document.getElementById('assignSubmit').textContent = notify.checked ? 'Simpan & kirim Telegram' : 'Simpan tanpa Telegram';
        }

        document.addEventListener('click', function (event)
        {
            const button = event.target.closest('.assign-trigger');
            if (!button)
            {
                return;
            }
            const order = button.dataset;
            const returnTo = location.pathname + location.search;
            assignForm.action = '/work-orders/' + order.id + '/assign';
            statusForm.action = '/work-orders/' + order.id + '/update';
            document.getElementById('assignReturnTo').value = returnTo;
            document.getElementById('assignStatusReturnTo').value = returnTo;
            statusForm.hidden = !order.main;
            document.getElementById('assignOrder').textContent = order.order;
            document.getElementById('assignCustomer').textContent = order.customer;
            document.getElementById('assignLocation').textContent = order.location;
            document.getElementById('assignSto').textContent = order.sto;
            document.getElementById('assignManja').textContent = order.manja;
            document.getElementById('assignPriority').value = order.priority;
            mainPicker.set(order.main);
            partnerPicker.set(order.partner);
            window.OrderLocationMap.show(document.getElementById('assignMap'), order.coordinates, order.mapUrl);
            dialog.showModal();
        });
        assignForm.addEventListener('submit', function (event)
        {
            if (!document.getElementById('assignMain').value)
            {
                event.preventDefault();
                document.getElementById('assignMainSearch').focus();
            }
        });
        statusForm.querySelectorAll('[data-assign-status]').forEach((button) => button.addEventListener('click', function ()
        {
            document.getElementById('assignStatusCode').value = button.dataset.assignStatus;
        }));
        ['assignClose', 'assignCancel'].forEach((id) => document.getElementById(id).addEventListener('click', () => dialog.close()));
        notify.addEventListener('change', describeNotification);
        describeNotification();
    }

    if (!reopenLastFilter())
    {
        setupFilters();
        setupOrderList();
        setupTechnicianDialog();
        createTechnicianPicker('filterTechnician', 'Semua teknisi').set(form.elements.technician_id.value);
        setupAssignment();
    }
})();
