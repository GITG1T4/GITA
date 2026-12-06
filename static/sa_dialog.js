(function ()
{
    'use strict';

    function currentTheme()
    {
        return document.documentElement.dataset.theme === 'light' ? 'bootstrap-5-light' : 'bootstrap-5-dark';
    }

    function baseOptions()
    {
        return {
            theme: currentTheme(),
            target: document.querySelector('dialog[open]') || 'body',
            reverseButtons: true,
            cancelButtonText: 'Batal',
            returnFocus: true
        };
    }

    async function confirmAction(message, options = {})
    {
        const result = await Swal.fire({
            ...baseOptions(),
            icon: 'warning',
            title: 'Konfirmasi',
            text: message,
            showCancelButton: true,
            confirmButtonText: 'Ya, lanjutkan',
            focusCancel: true,
            ...options
        });
        return result.isConfirmed;
    }

    async function askText(message, options = {})
    {
        const result = await Swal.fire({
            ...baseOptions(),
            icon: 'question',
            title: message,
            input: 'textarea',
            inputAttributes: { maxlength: '500', 'aria-label': message },
            showCancelButton: true,
            confirmButtonText: 'Simpan',
            inputValidator: (value) => (value.trim() ? undefined : 'Wajib diisi.'),
            ...options
        });
        return result.isConfirmed ? result.value.trim() : null;
    }

    function notify(message, icon = 'info', options = {})
    {
        return Swal.fire({
            ...baseOptions(),
            icon,
            text: message,
            confirmButtonText: 'OK',
            ...options
        });
    }

    window.SADialog = { confirm: confirmAction, prompt: askText, alert: notify };
})();
