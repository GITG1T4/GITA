(function () {
  'use strict';
  window.SACompactAssign = function (options) {
    window.SAReleaseAssignmentInit?.();
    const dialog = document.getElementById('popupAssignDialog');
    const form = document.getElementById('popupAssignForm');
    const statusForm = document.getElementById('popupAssignStatusForm');
    const result = document.getElementById('popupAssignResult');
    const technicians = JSON.parse(document.getElementById('popupAssignTechnicians').textContent);
    const submit = document.getElementById('popupAssignSubmit');
    const notify = document.getElementById('popupAssignNotify');
    let workId = 0, generation = 0, saving = false;
    const normalized = value => String(value || '').toLowerCase().replace(/[^a-z0-9]/g, '');
    const fuzzy = (needle, haystack) => { let i = 0; for (const c of needle) { i = haystack.indexOf(c, i); if (i < 0) return false; i++; } return true; };
    function picker(inputId, hiddenId, resultsId, solo) {
      const input = document.getElementById(inputId), hidden = document.getElementById(hiddenId), list = document.getElementById(resultsId);
      const choose = tech => { hidden.value = tech ? String(tech.id) : ''; input.value = tech ? `${tech.full_name || '-'} · ${tech.nik || '-'}${tech.sto ? ' · STO ' + tech.sto : ''}` : ''; list.hidden = true; window.SAAssignAttendance?.selection(hidden); };
      const render = () => {
        const term = normalized(input.value);
        const matches = technicians.filter(t => { const text = normalized(`${t.full_name || ''}${t.nik || ''}`); return !term || text.includes(term) || fuzzy(term, text); }).slice(0, 12);
        list.replaceChildren();
        if (solo && !term) { const b = document.createElement('button'); b.type = 'button'; b.className = 'tech-result'; b.textContent = 'Solo'; b.onclick = () => choose(null); list.append(b); }
        matches.forEach(t => { const b = document.createElement('button'); b.type = 'button'; b.className = 'tech-result'; b.dataset.technicianId = String(t.id); b.textContent = t.full_name || '-'; const meta = document.createElement('small'); meta.textContent = `NIK ${t.nik || '-'}${t.sto ? ' · STO ' + t.sto : ''}`; b.append(meta); b.onclick = () => choose(t); list.append(b); });
        list.hidden = !list.children.length;
      };
      list.addEventListener('pointerdown', e => e.preventDefault());
      input.closest('.tech-picker').addEventListener('focusout', e => { if (!input.closest('.tech-picker').contains(e.relatedTarget)) list.hidden = true; });
      input.addEventListener('input', () => { hidden.value = ''; render(); }); input.addEventListener('focus', render);
      return { set: id => choose(technicians.find(t => String(t.id) === String(id)) || null), input, hidden, list };
    }
    const main = picker('popupAssignMainSearch', 'popupAssignMain', 'popupAssignMainResults', false);
    const partner = picker('popupAssignPartnerSearch', 'popupAssignPartner', 'popupAssignPartnerResults', true);
    function notifyMode() {
      document.getElementById('popupNotifyLabel').textContent = notify.checked ? 'Kirim ke Telegram teknisi' : 'Admin/Korlap saja';
      document.getElementById('popupNotifyHint').textContent = notify.checked ? 'ON · Teknisi menerima order dan tombol progres.' : 'OFF · Assignment tersimpan tanpa pesan Telegram.';
      submit.textContent = notify.checked ? 'Assign & Kirim Telegram' : 'Assign Tanpa Telegram';
    }
    notify.addEventListener('change', notifyMode);
    function close() { generation++; dialog.close(); }
    ['popupAssignClose', 'popupAssignCancel'].forEach(id => document.getElementById(id).addEventListener('click', close));
    dialog.addEventListener('cancel', () => generation++);
    async function context(token) {
      const response = await fetch(options.contextUrl(workId), {cache: 'no-store'}), data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || 'Data order belum dapat dibaca.');
      if (token !== generation || !dialog.open) return false;
      const order = data.order, team = data.assignment || {};
      for (const [suffix, value] of Object.entries({Order: order.order, Sto: order.sto, Customer: order.customer, Manja: order.manja, Location: order.location})) document.getElementById('popupAssign' + suffix).textContent = value || '-';
      main.set(team.main_technician_id); partner.set(team.partner_technician_id);
      form.querySelector('[name="priority"]').value = team.priority || 'NORMAL';
      form.querySelector('[name="target_date"]').value = (data.target_date || options.reportDate).slice(0, 10);
      form.querySelector('[name="note"]').value = team.note || '';
      statusForm.querySelector('[name="assignment_id"]').value = team.id || ''; statusForm.hidden = !team.id;
      dialog.dispatchEvent(new CustomEvent('sa-assignment-context',{detail:{workId,data}}));
      const map = document.getElementById('popupAssignMap'), coordinates = String(order.coordinates || '').trim();
      if (/^-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?$/.test(coordinates)) { map.src = `https://www.google.com/maps?q=${encodeURIComponent(coordinates)}&output=embed`; map.classList.add('visible'); }
      else { map.removeAttribute('src'); map.classList.remove('visible'); }
      return true;
    }
    async function open(button) {
      if (saving) return;
      workId = Number(button.dataset.workOrderId); if (!Number.isSafeInteger(workId) || workId <= 0) return;
      const token = ++generation; form.reset(); statusForm.reset(); statusForm.hidden = true; main.set(''); partner.set('');
      notifyMode(); submit.disabled = true; result.textContent = 'Memuat assignment…';
      document.getElementById('popupAssignMap').classList.remove('visible');
      for (const suffix of ['Order', 'Sto', 'Customer', 'Manja', 'Location']) document.getElementById('popupAssign' + suffix).textContent = '-';
      dialog.showModal();
      try { if (await context(token)) { result.textContent = ''; submit.disabled = false; } }
      catch (error) { if (token === generation) result.textContent = error.message; }
    }
    form.addEventListener('submit', async event => {
      event.preventDefault(); if (saving || !workId) return;
      if (!main.hidden.value) { main.input.focus(); result.textContent = 'Pilih teknisi utama dari hasil pencarian.'; return; }
      if (partner.input.value.trim() && !partner.hidden.value) { partner.input.focus(); result.textContent = 'Pilih pendamping dari hasil pencarian atau kosongkan untuk Solo.'; return; }
      if (main.hidden.value === partner.hidden.value) { result.textContent = 'Teknisi utama dan pendamping harus berbeda.'; return; }
      saving = true; submit.disabled = true; result.textContent = 'Menyimpan assignment…';
      try {
        const response = await fetch(options.assignUrl(workId), {method: 'POST', body: new FormData(form)}), data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || 'Assignment gagal disimpan.');
        await context(generation); await options.onSaved(); result.textContent = `Assignment tersimpan. Telegram: ${data.telegram_sent || 0}.`;
      } catch (error) { result.textContent = error.message; }
      finally { saving = false; submit.disabled = false; }
    });
    statusForm.addEventListener('submit', async event => {
      event.preventDefault(); if (saving || !event.submitter) return;
      const payload = new FormData(statusForm); payload.set('status_code', event.submitter.dataset.assignStatus);
      saving = true; statusForm.querySelectorAll('button').forEach(b => b.disabled = true); result.textContent = 'Menyimpan status lapangan…';
      try {
        const response = await fetch(options.statusUrl(workId), {method: 'POST', body: payload}), data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || 'Status gagal disimpan.');
        await context(generation); await options.onSaved(); result.textContent = 'Status lapangan diperbarui: ' + data.status;
      } catch (error) { result.textContent = error.message; }
      finally { saving = false; statusForm.querySelectorAll('button').forEach(b => b.disabled = false); }
    });
    dialog.addEventListener('sa-assignment-released',async()=>{
      try {await context(generation);await options.onSaved();result.textContent='Assignment dilepas. Order kembali Belum Assign.';}
      catch(error){result.textContent='Assignment sudah dilepas. Muat ulang untuk memperbarui daftar: '+error.message;}
    });
    return {open};
  };
})();
