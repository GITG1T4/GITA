# Deploy Server dengan MobaXterm + GitHub

Panduan ini untuk menjalankan:

- `bot.py` sebagai Telegram bot 24 jam
- `web_app.py` sebagai dashboard web
- server Linux Ubuntu/Debian
- akses SSH melalui MobaXterm

## 1. Persiapan GitHub

Di laptop project:

```powershell
cd /d C:\Users\ASUS\OneDrive\Documents\amie
git init
git add .
git commit -m "Initial bot + web setup"
git branch -M main
git remote add origin https://github.com/USERNAME/NAMA-REPO.git
git push -u origin main
```

Catatan:

- Pastikan `credentials.json` **tidak** ikut masuk GitHub
- Pastikan `.env` **tidak** ikut masuk GitHub
- Yang aman di-push adalah `.env.example`
- Kalau GitHub minta login, gunakan `Personal Access Token` atau SSH key

### Opsi yang lebih aman: SSH GitHub

Di laptop/server:

```bash
ssh-keygen -t ed25519 -C "email-kamu@example.com"
cat ~/.ssh/id_ed25519.pub
```

Lalu salin public key itu ke GitHub:

- `GitHub > Settings > SSH and GPG keys > New SSH key`

Setelah itu remote repo bisa dibuat seperti ini:

```bash
git remote add origin git@github.com:USERNAME/NAMA-REPO.git
```

## 2. Login ke Server dengan MobaXterm

1. Buka MobaXterm
2. Klik `Session`
3. Pilih `SSH`
4. Isi:
   - `Remote host`: IP server
   - `Specify username`: `root` atau user server
5. Klik `OK`

Catatan:

- MobaXterm hanya alat untuk masuk ke server
- Bot tetap jalan di server Linux, bukan di dalam MobaXterm

## 3. Install Paket Dasar di Server

```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv git nginx
```

## 4. Clone Project dari GitHub

```bash
cd /opt
sudo git clone https://github.com/USERNAME/NAMA-REPO.git absen-lensa
sudo chown -R $USER:$USER /opt/absen-lensa
cd /opt/absen-lensa
```

## 5. Buat Virtual Environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## 6. Siapkan File Rahasia

### `.env`

```bash
cp .env.example .env
nano .env
```

Isi nilai asli:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_GROUP_CHAT_ID`
- `TELEGRAM_OWNER_CHAT_ID`
- `GOOGLE_SERVICE_ACCOUNT_FILE`
- `WEB_SECRET_KEY`
- provider AI yang dipakai

### `credentials.json`

Upload file `credentials.json` ke server, lalu letakkan di:

```bash
/opt/absen-lensa/credentials.json
```

Kalau path file berbeda, samakan nilainya di `.env`:

```bash
GOOGLE_SERVICE_ACCOUNT_FILE=/opt/absen-lensa/credentials.json
```

## 7. Test Manual

### Test bot

```bash
cd /opt/absen-lensa
source .venv/bin/activate
python bot.py
```

Kalau bot sudah normal, hentikan dengan `Ctrl + C`.

### Test web

```bash
cd /opt/absen-lensa
source .venv/bin/activate
gunicorn web_app:app --bind 127.0.0.1:5000
```

Kalau normal, hentikan dengan `Ctrl + C`.

## 8. Jalankan Bot dengan systemd

Template service sudah tersedia di repo:

- `deploy/systemd/absen-bot.service`

Salin ke systemd:

```bash
sudo cp deploy/systemd/absen-bot.service /etc/systemd/system/absen-bot.service
sudo nano /etc/systemd/system/absen-bot.service
```

Sesuaikan minimal:

- `User=ubuntu` menjadi user Linux kamu jika berbeda
- `WorkingDirectory` jika repo tidak ada di `/opt/absen-lensa`

Lalu aktifkan:

```bash
sudo systemctl daemon-reload
sudo systemctl enable absen-bot
sudo systemctl start absen-bot
sudo systemctl status absen-bot
```

## 9. Jalankan Web dengan systemd

Template service sudah tersedia di repo:

- `deploy/systemd/absen-web.service`

Salin ke systemd:

```bash
sudo cp deploy/systemd/absen-web.service /etc/systemd/system/absen-web.service
sudo nano /etc/systemd/system/absen-web.service
```

Sesuaikan minimal:

- `User=ubuntu` menjadi user Linux kamu jika berbeda
- `WorkingDirectory` jika repo tidak ada di `/opt/absen-lensa`

Aktifkan:

```bash
sudo systemctl daemon-reload
sudo systemctl enable absen-web
sudo systemctl start absen-web
sudo systemctl status absen-web
```

## 10. Hubungkan dengan Nginx

Template Nginx sudah tersedia di repo:

- `deploy/nginx/absen-lensa.conf`

Salin:

```bash
sudo cp deploy/nginx/absen-lensa.conf /etc/nginx/sites-available/absen-lensa
sudo nano /etc/nginx/sites-available/absen-lensa
```

Jika nanti kamu punya domain, ganti:

- `server_name _;`

menjadi:

- `server_name domainkamu.com;`

Aktifkan:

```bash
sudo ln -s /etc/nginx/sites-available/absen-lensa /etc/nginx/sites-enabled/absen-lensa
sudo nginx -t
sudo systemctl restart nginx
```

Kalau server pakai firewall UFW:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw enable
```

Setelah itu dashboard bisa diakses lewat:

```text
http://IP_SERVER
```

## 11. Update Project dari GitHub

Saat ada perubahan baru:

```bash
cd /opt/absen-lensa
git pull origin main
source .venv/bin/activate
pip install -r requirements.txt
sudo systemctl restart absen-bot
sudo systemctl restart absen-web
```

## 12. Perintah Monitoring Penting

### Status service

```bash
sudo systemctl status absen-bot
sudo systemctl status absen-web
```

### Lihat log live

```bash
sudo journalctl -u absen-bot -f
sudo journalctl -u absen-web -f
```

### Restart cepat

```bash
sudo systemctl restart absen-bot
sudo systemctl restart absen-web
```

## 13. Rekomendasi Jujur

- Untuk testing awal, `screen` atau `tmux` boleh
- Untuk production, lebih baik pakai `systemd`, bukan `screen`
- Untuk web, lebih baik `gunicorn + nginx`, bukan `python web_app.py`
- Sebelum push ke GitHub, rotate token Telegram kalau sebelumnya pernah bocor
