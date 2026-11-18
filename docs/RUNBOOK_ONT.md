# Runbook tahap lokal

> Tahap 2 tersedia di `ONT_PHASE2_HANDOFF.md`: portal privat sudah dibuat dan diuji lokal,
> begitu juga export JSON n8n nonaktif. Bagian di bawah adalah checkpoint tahap 1;
> deployment/aktivasi Aren dan login Tactical tetap belum diizinkan.

## Perintah aman

```
python -m unittest tests.test_ont_mission tests.test_ont_repository tests.test_ont_pg_integration tests.test_new_order_notifications tests.test_order_dispatch_validation tests.test_reporting_canonical_refresh -q
python ont_tactical_worker.py
python -m scripts.ont_preview
python -m scripts.ont_dry_run source.xlsx --master master.json
```

master.json format `{ "001234567890": {"sto":"PLK"} }`. Gunakan file privat/anonymized;
jangan commit raw workbook, master pelanggan, cookies atau hasil parse berisi PII.
Dry-run hanya mencetak hash, angka QA, dan kode error; tidak menyimpan events.

## Aktivasi yang belum diizinkan

- Jangan set ONT_ENABLED=true sebelum DB migration+master Tactical+role+akses PII siap.
- ONT_ALLOWED_USER_IDS wajib, masih harus lolos otorisasi admin existing dan private chat.
- Portal >20 MB belum dibuat. URL opsional hanya boleh menuju portal HTTPS yang sudah
  diautentikasi; bot tidak menerima public link atau mengambil file dari URL bebas.
- Tidak ada scheduler ONT. `/ontreport` manual belum tersedia produksi dan hanya private
  bagi authorized uploader pada fase ini.
- Worker hanya --health/default. Adapter kosong => SELECTOR_AUDIT_REQUIRED, bukan sukses.
- Tidak mengunduh/login/menyentuh akun lama, bahkan ketika session ONT habis.

## Retensi, arsip, audit

Temporary upload terhapus pada sukses/gagal. Arsip Drive dan retensi private source
file belum diimplementasikan; jangan mengklaim file telah masuk ARSIP. Event/audit DB
tidak dihapus aplikasi. Role DB append-only dan retention PII harus ditetapkan sebelum production.
Job duplikat mengembalikan receipt job lama; job rolled-back tidak otomatis diaktifkan ulang.
Mengulang file lama tidak memundurkan current calling karena query memilih source_updated_at.
Job dengan timestamp sama dan nilai berbeda ditolak sebagai konflik.

## Dashboard native

Tujuh patch di `ont_dashboard_formula_patch.json` merupakan proposal saja. Sebelum apply:
audit formula lengkap+grid+permissions, compare expected formula, backup, validasi
SA/STO pada semua angka dan chart, lalu verify value/error dengan connector.
Tidak mengubah hidden flag/gid, tidak menambah sheet, tidak menulis ALOKASI TL!L:O.
Keputusan menampilkan tiga tab tersembunyi dan perubahan sharing menunggu admin.
