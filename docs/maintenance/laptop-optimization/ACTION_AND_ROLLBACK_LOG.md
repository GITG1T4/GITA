# Log aksi dan rollback

2026-12-02T20:40:37.5260292+07:00

- AI-LAB-03, port 8769, PID 46784, launcher 39800, working set 8.8 MiB. Cadangan pemulihan: jalankan C:/Python314/python.exe -I -B server.py dari docs/audit/ai-lab-03 dengan SQLite yang sudah ada.
- AI-LAB-03a, port 8770, PID 14936, launcher 28276, working set 12.7 MiB. Cadangan pemulihan: jalankan C:/Python314/python.exe -I -B server.py dari docs/audit/ai-lab-03a dengan SQLite yang sudah ada.
- AI-LAB-03b, port 8771, PID 36020, launcher 16660, working set 20.1 MiB. Cadangan pemulihan: jalankan C:/Python314/python.exe -I -B server.py dari docs/audit/ai-lab-03b dengan SQLite yang sudah ada.

Port tersisa: 8772, 8768, 8767, 8766.
PID dilindungi yang masih berjalan: 29588, 31316, 33976, 38108, 6432, 6680, 12608, 12988.
PID target yang tersisa: .
Tidak ada perubahan konfigurasi, penghapusan, migrasi, restart Windows, atau operasi produksi.

| Port | PID awal | Direktori/entry point sesuai konfigurasi lokal | Database | Hasil |
|---|---:|---|---|---|
| 8766 | 38108 | docs/audit/wp-06/candidate/run.py | demo.sqlite3 | Dipertahankan, tab terbuka. Status task belum diperiksa |
| 8767 | 33976 | docs/audit/ai-lab-01/server.py | office.sqlite3 | Dipertahankan, tab terbuka. Ledger 1 BLOCKED |
| 8768 | 29588 | docs/audit/ai-lab-02/server.py | office-lab02.sqlite3 | Dipertahankan, tab terbuka. Ledger 1 COMPLETED, 1 BLOCKED |
| 8769 | 46784 | docs/audit/ai-lab-03/server.py | office-lab03.sqlite3 | Port tutup. Ledger sebelum aksi 1 COMPLETED |
| 8770 | 14936 | docs/audit/ai-lab-03a/server.py | office-lab03a.sqlite3 | Port tutup. Ledger sebelum aksi 1 COMPLETED |
| 8771 | 36020 | docs/audit/ai-lab-03b/server.py | office-lab03b.sqlite3 | Port tutup. Ledger sebelum aksi 1 COMPLETED |
| 8772 | 31316 | docs/audit/ai-lab-03c/server.py | office-lab03c.sqlite3 | Dipertahankan. HTTP 200, ledger 1 COMPLETED |

Path database berdasarkan konfigurasi default aplikasi dan pemeriksaan file lokal read-only. Aksi dibatasi pada PID listener loopback dengan induk serta entry point yang cocok dan tanpa koneksi aktif pada pemeriksaan terakhir. Daftar port dan PID diperiksa ulang melalui Windows, lalu port 8772 dicek lewat HTTP. Pemulihan sandbox yang dihentikan bersifat opsional dan tidak dijalankan sebagai bagian audit.
