(() => {
  'use strict';
  const form = document.getElementById('ontUpload');
  if (!form) return;
  const result = document.getElementById('result');
  let generation = 0;
  async function poll(url, ticket) {
    if (!/^\/ont\/jobs\/[0-9]+$/.test(url)) return;
    for (let attempt = 0; attempt < 120 && ticket === generation; attempt++) {
      await new Promise(resolve => setTimeout(resolve, 5000));
      if (document.hidden) continue;
      try {
        const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store'});
        if (!response.ok) { result.textContent = 'Status belum tersedia. Masuk kembali untuk memeriksa job.'; return; }
        const data = await response.json();
        result.textContent = `Job ${data.job_id} · ${data.state}`;
        if (data.state === 'COMMITTED') {
          result.textContent += `\nEvent cocok: ${data.result?.stats?.matched_events || 0} · Anomali: ${data.result?.stats?.anomalies || 0}`;
          return;
        }
        if (['FAILED', 'BLOCKED', 'UNCERTAIN'].includes(data.state)) {
          result.textContent += '\nPerlu pemeriksaan admin. Jangan mengirim salinan file baru.';
          return;
        }
      } catch (_) { result.textContent = 'Koneksi terputus; status job akan diperiksa kembali.'; }
    }
    if (ticket === generation) result.textContent += '\nPeriksa kembali status job nanti; jangan menggandakan unggahan.';
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('button'), file = form.querySelector('input[type=file]').files[0];
    if (!file || file.size > 64 * 1024 * 1024) { result.textContent = 'Pilih Excel .xlsx maksimal 64 MiB.'; return; }
    const ticket = ++generation;
    button.disabled = true;
    result.textContent = 'File sedang dikirim ke penyimpanan privat…';
    try {
      const response = await fetch('/ont/upload', {method: 'POST', credentials: 'same-origin', headers: {'X-ONT-CSRF': form.dataset.csrf, 'X-CSRF-Token': form.dataset.csrf}, body: new FormData(form)});
      const data = await response.json();
      if (!response.ok || !data.ok) { result.textContent = 'Belum berhasil: ' + (data.error || 'SERVER_ERROR'); return; }
      result.textContent = `Job ${data.job_id} · ${data.state}${data.duplicate ? ' · file sudah diterima sebelumnya' : ''}`;
      if (data.status_url) { result.textContent += '\nPemrosesan dilanjutkan oleh worker terpisah.'; void poll(data.status_url, ticket); }
      else result.textContent += `\nEvent cocok: ${data.stats?.matched_events || 0} · Anomali: ${data.stats?.anomalies || 0}`;
    } catch (_) { result.textContent = 'Koneksi terputus. Periksa status atau unggah file yang sama; jangan membuat salinan baru.'; }
    finally { button.disabled = false; }
  });
})();
