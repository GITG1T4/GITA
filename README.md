# SA Palangkaraya

Aplikasi bantu kerja tim SA: **bot Telegram** + **website dashboard**.

## Isinya apa?

| Bagian | File | Gunanya |
|---|---|---|
| Bot | `bot.py` | Kirim order, laporan, pengingat ke Telegram |
| Web | `web_app.py` | Dashboard yang dibuka di browser |
| OTP relay | `otp_relay.py` | Meneruskan kode OTP saat login |

Ketiganya memakai **satu file pengaturan** (`.env`) dan **satu database** (PostgreSQL).

## Jalankan di laptop (Windows)

1. Pasang Python 3.11+.
2. Buka PowerShell di folder ini, lalu:

   ```powershell
   python -m venv venv
   venv\Scripts\pip install -r requirements.txt
   venv\Scripts\python -m playwright install chromium
   copy .env.example .env
   ```

3. Isi `.env` (lihat bagian di bawah).
4. Klik dua kali `start_all.bat`. Tiga jendela akan terbuka: bot, web, OTP.
5. Buka web di `http://127.0.0.1:5000`.

> **Penting:** satu token bot hanya boleh hidup di **satu** tempat. Kalau bot di server sedang jalan, jangan jalankan bot di laptop.

## Isi `.env`

| Kunci | Isi |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Token dari @BotFather |
| `TELEGRAM_OWNER_CHAT_ID` | ID Telegram pemilik |
| `WEB_SECRET_KEY` | Teks acak panjang (rahasia) |
| `WEB_PUBLIC_BASE_URL` | Alamat web, mis. `https://domain-anda` |
| `DATABASE_URL` | `postgresql://user:password@host:5432/nama_db` |
| `DB_SCHEMA` | `bot_sa` |
| `DB_READ_ENABLED` / `DB_WRITE_ENABLED` | `true` = boleh baca / tulis |

Contoh lengkap ada di `.env.example`. **Jangan pernah** upload `.env` ke GitHub.

### Database di server, dibuka dari laptop

Kalau database di server tidak bisa diakses langsung, buka "terowongan" SSH:

```powershell
ssh -N -L 127.0.0.1:15432:127.0.0.1:5432 user@ip-server -i path\ke\kunci_ssh
```

Lalu di `.env` laptop:

```env
DATABASE_URL=postgresql://user:password@127.0.0.1:15432/nama_db
DB_SSLMODE=disable
DB_WRITE_ENABLED=false
```

`DB_WRITE_ENABLED=false` = laptop hanya **melihat**, tidak bisa mengubah data asli.

## Pasang di server

Lihat **[DEPLOY_SERVER.md](DEPLOY_SERVER.md)**. Berlaku untuk server Linux mana pun.

## Cek kode sebelum kirim

```powershell
$env:DB_READ_ENABLED="false"; $env:DB_WRITE_ENABLED="false"; $env:DATABASE_URL=" "
venv\Scripts\python -m pytest tests -q
```

## Fitur opsional

- **ONT**: mati sampai `ONT_ENABLED=true` dan kunci `ONT_*` diisi.
- **OCR Tactical**: `pip install -r requirements-tactical-ocr.txt`.
- Panduan menu web: [WEB_GUIDE.md](WEB_GUIDE.md).
