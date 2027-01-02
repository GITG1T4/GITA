(function ()
{
    'use strict';

    const SKIP_ATTRIBUTE = 'data-native';
    const MAX_PAGE_LENGTH = 100;
    const ROWS_FOR_FULL_TABLE_TOOLS = 10;
    const ALT_DATE_FORMAT = 'd M Y';
    const syncingDateInputs = new WeakSet();

    const TABLE_LANGUAGE = {
        search: '',
        searchPlaceholder: 'Cari di tabel',
        lengthMenu: 'Tampilkan _MENU_ baris',
        info: 'Menampilkan _START_–_END_ dari _TOTAL_ data',
        infoEmpty: 'Tidak ada data',
        infoFiltered: '(disaring dari _MAX_ data)',
        zeroRecords: 'Data tidak ditemukan',
        emptyTable: 'Belum ada data',
        processing: 'Memuat data…',
        paginate: { first: '«', previous: '‹', next: '›', last: '»' },
        aria: { orderable: 'Urutkan kolom ini', orderableReverse: 'Balik urutan kolom ini' }
    };

    function isSkipped(element)
    {
        return element.closest('[' + SKIP_ATTRIBUTE + '], .swal2-container, .flatpickr-calendar, .select2-container, .dt-length') !== null;
    }

    function dialogParentOf(element)
    {
        return element.closest('dialog');
    }

    function csrfToken()
    {
        const tokenMeta = document.querySelector('meta[name="csrf-token"]');
        return tokenMeta ? tokenMeta.content : '';
    }

    function attachCsrfToAjax()
    {
        jQuery.ajaxSetup({
            beforeSend: function (request, settings)
            {
                if (!/^(GET|HEAD|OPTIONS)$/i.test(settings.type || 'GET'))
                {
                    request.setRequestHeader('X-CSRF-Token', csrfToken());
                }
            }
        });
    }

    function refreshSelectDisplay(select)
    {
        if (select.classList.contains('select2-hidden-accessible'))
        {
            const emptyOption = emptyOptionOf(select);
            const shownPlaceholder = jQuery(select).data('select2').selection.placeholder;
            if (emptyOption && shownPlaceholder)
            {
                shownPlaceholder.text = emptyOption.textContent.trim() || 'Pilih';
            }
            jQuery(select).trigger('change.select2');
        }
    }

    function refreshDateDisplay(input)
    {
        const picker = input._flatpickr;
        if (!picker || syncingDateInputs.has(input))
        {
            return;
        }
        syncingDateInputs.add(input);
        picker.setDate(input.value || null, false, 'Y-m-d');
        syncingDateInputs.delete(input);
    }

    function keepEnhancedControlsInSync()
    {
        const selectValue = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
        const selectIndex = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'selectedIndex');
        const inputValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
        Object.defineProperty(HTMLSelectElement.prototype, 'value', {
            configurable: true,
            get: selectValue.get,
            set: function (value)
            {
                selectValue.set.call(this, value);
                refreshSelectDisplay(this);
            }
        });
        Object.defineProperty(HTMLSelectElement.prototype, 'selectedIndex', {
            configurable: true,
            get: selectIndex.get,
            set: function (value)
            {
                selectIndex.set.call(this, value);
                refreshSelectDisplay(this);
            }
        });
        Object.defineProperty(HTMLInputElement.prototype, 'value', {
            configurable: true,
            get: inputValue.get,
            set: function (value)
            {
                inputValue.set.call(this, value);
                refreshDateDisplay(this);
            }
        });
        document.addEventListener('reset', function (event)
        {
            const form = event.target;
            window.setTimeout(function ()
            {
                form.querySelectorAll('select').forEach(refreshSelectDisplay);
                form.querySelectorAll('input').forEach(refreshDateDisplay);
            });
        }, true);
    }

    function emptyOptionOf(select)
    {
        return Array.from(select.options).find((option) => option.value === '');
    }

    function enhanceSelect(select)
    {
        if (select.dataset.gxReady || select.size > 1 || isSkipped(select))
        {
            return;
        }
        select.dataset.gxReady = '1';
        const emptyOption = emptyOptionOf(select);
        const dialog = dialogParentOf(select);
        jQuery(select).select2({
            language: 'id',
            width: 'resolve',
            minimumResultsForSearch: 0,
            allowClear: Boolean(emptyOption) && !select.multiple,
            placeholder: emptyOption ? (emptyOption.textContent.trim() || 'Pilih') : undefined,
            dropdownParent: dialog ? jQuery(dialog) : jQuery(document.body)
        });
        jQuery(select).on('select2:select select2:unselect select2:clear', function ()
        {
            select.dispatchEvent(new Event('input', { bubbles: true }));
            select.dispatchEvent(new Event('change', { bubbles: true }));
        });
        new MutationObserver(function ()
        {
            refreshSelectDisplay(select);
        }).observe(select, { childList: true, subtree: true, attributes: true, attributeFilter: ['selected', 'disabled'] });
    }

    function enhanceDate(input)
    {
        if (input._flatpickr || isSkipped(input))
        {
            return;
        }
        const dialog = dialogParentOf(input);
        flatpickr(input, {
            locale: 'id',
            dateFormat: 'Y-m-d',
            altInput: true,
            altFormat: ALT_DATE_FORMAT,
            altInputClass: (input.className + ' gx-date-field').trim(),
            allowInput: false,
            minDate: input.min || null,
            maxDate: input.max || null,
            appendTo: dialog || undefined
        });
    }

    function tableIsStatic(table)
    {
        const body = table.tBodies[0];
        const headerRows = table.tHead ? table.tHead.rows : [];
        if (!body || headerRows.length !== 1 || body.id || table.id || body.rows.length < 2)
        {
            return false;
        }
        if (table.tBodies.length > 1 || body.querySelector('td[colspan], td[rowspan], th[colspan], th[rowspan], input, select, textarea, form, [hidden], [aria-expanded]'))
        {
            return false;
        }
        const rowsOwnedByScript = Array.from(body.rows).some((row) => row.attributes.length > 0);
        const cellsWiredToScript = Array.from(table.querySelectorAll('tbody *')).some((element) =>
            element.tagName === 'BUTTON' || Array.from(element.attributes).some((attribute) => attribute.name.startsWith('data-')));
        if (rowsOwnedByScript || cellsWiredToScript)
        {
            return false;
        }
        const columnCount = headerRows[0].cells.length;
        if (headerRows[0].querySelector('[colspan], [rowspan]'))
        {
            return false;
        }
        return Array.from(body.rows).every((row) => row.cells.length === columnCount);
    }

    function enhanceTable(table)
    {
        if (table.dataset.gxReady || isSkipped(table) || dialogParentOf(table) || !tableIsStatic(table))
        {
            return;
        }
        table.dataset.gxReady = '1';
        const fullTools = table.tBodies[0].rows.length > ROWS_FOR_FULL_TABLE_TOOLS;
        new DataTable(table, {
            order: [],
            paging: fullTools,
            searching: fullTools,
            info: fullTools,
            lengthChange: fullTools,
            pageLength: 25,
            lengthMenu: [10, 25, 50, MAX_PAGE_LENGTH],
            autoWidth: false,
            language: TABLE_LANGUAGE
        });
    }

    function escapeHtml(value)
    {
        return String(value).replace(/[&<>"']/g, (character) => '&#' + character.charCodeAt(0) + ';');
    }

    function textOrDash(value)
    {
        return value === null || value === undefined || value === '' ? '-' : escapeHtml(value);
    }

    const CELL_RENDERERS = {
        text: (value) => textOrDash(value),
        mono: (value) => '<span class="mono">' + textOrDash(value) + '</span>',
        status: (value) => '<span class="status-chip ' + String(value || '').toLowerCase().replace(/[^a-z]/g, '') + '">' + textOrDash(value) + '</span>',
        stack: (value, row, header) => '<strong>' + textOrDash(value) + '</strong><br><span class="muted">' + textOrDash(row[header.dataset.gxSecondary]) + '</span>',
        link: (value, row, header) =>
        {
            const url = row[header.dataset.gxLink];
            return url ? '<a class="text-link" href="' + escapeHtml(url) + '">' + textOrDash(value) + '</a>' : textOrDash(value);
        }
    };

    function columnsFromHeader(table)
    {
        return Array.from(table.tHead.rows[0].cells).map(function (header, index)
        {
            const render = CELL_RENDERERS[header.dataset.gxCell] || CELL_RENDERERS.text;
            return {
                data: header.dataset.gxField || index,
                orderable: false,
                render: (value, type, row) => (type === 'display' ? render(value, row, header) : value)
            };
        });
    }

    function appliedFilters(table)
    {
        const form = document.getElementById(table.dataset.filterForm || '');
        const formData = form ? new FormData(form) : new FormData();
        const filters = {};
        (table.dataset.filterNames || '').split(' ').filter(Boolean).forEach(function (name)
        {
            filters[name] = formData.getAll(name).filter((value) => value !== '');
        });
        return filters;
    }

    function reportTableFailure(request)
    {
        const response = request.responseJSON || {};
        const sessionEnded = request.status === 401 || request.status === 400;
        const message = response.error || 'Data tabel gagal dimuat. Coba lagi sebentar lagi.';
        window.SADialog.alert(message, sessionEnded ? 'info' : 'error').then(function ()
        {
            if (sessionEnded)
            {
                window.location.reload();
            }
        });
    }

    function serverTable(table)
    {
        table.dataset.gxReady = '1';
        const filters = appliedFilters(table);
        return new DataTable(table, {
            serverSide: true,
            processing: true,
            ordering: false,
            searching: table.dataset.gxSearching !== 'false',
            pageLength: 25,
            lengthMenu: [10, 25, 50, MAX_PAGE_LENGTH],
            searchDelay: 400,
            autoWidth: false,
            language: TABLE_LANGUAGE,
            columns: columnsFromHeader(table),
            ajax: {
                url: table.dataset.serverUrl,
                type: 'POST',
                dataType: 'json',
                traditional: true,
                data: (request) => Object.assign({ draw: request.draw, start: request.start, length: request.length, 'search[value]': request.search.value }, filters),
                error: reportTableFailure
            }
        });
    }

    function enhanceWithin(root)
    {
        root.querySelectorAll('select').forEach(enhanceSelect);
        root.querySelectorAll('input[type="date"]').forEach(enhanceDate);
        root.querySelectorAll('table[data-server-url]:not([data-gx-ready])').forEach(serverTable);
        root.querySelectorAll('table').forEach(enhanceTable);
    }

    function watchNewContent()
    {
        let pending = false;
        new MutationObserver(function (mutations)
        {
            if (pending || !mutations.some((mutation) => mutation.addedNodes.length))
            {
                return;
            }
            pending = true;
            window.requestAnimationFrame(function ()
            {
                pending = false;
                document.querySelectorAll('select:not([data-gx-ready])').forEach(enhanceSelect);
                document.querySelectorAll('input[type="date"]').forEach(enhanceDate);
            });
        }).observe(document.body, { childList: true, subtree: true });
    }

    function start()
    {
        attachCsrfToAjax();
        keepEnhancedControlsInSync();
        enhanceWithin(document);
        watchNewContent();
    }

    window.GitaUI = { serverTable, enhanceWithin };

    if (document.readyState === 'loading')
    {
        document.addEventListener('DOMContentLoaded', start);
    }
    else
    {
        start();
    }
})();
