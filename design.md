Buatkan saya aplikasi **B2B Auto-Scraper & Lead Enrichment Platform** yang siap dijual (commercial-grade), menggunakan arsitektur yang bersih, modular, dan mudah dijalankan di Windows/Linux.

### 1. Tech Stack & Arsitektur
- **Backend & Engine:** Python 3.11+, FastAPI (REST API + Server-Sent Events/WebSocket untuk progress real-time), SQLite (dengan SQLAlchemy/SQLModel untuk menyimpan riwayat job & hasil leads agar tidak hilang jika crash).
- **Scraping Engine:** Playwright (Chromium headless/headed) + `httpx` / `BeautifulSoup4` / `lxml` untuk ekstraksi cepat.
- **Frontend / Dashboard UI:** Web dashboard modern (HTML/Tailwind CSS + Alpine.js atau React/Vite) yang langsung disajikan oleh FastAPI (1 perintah jalan, buka otomatis di browser) dengan desain *dark-mode* profesional.
- **Export:** `openpyxl` & `pandas` untuk ekspor ke `.xlsx` (rapi dengan auto-width kolom & header) dan `.csv`.

### 2. Fitur Utama yang Wajib Dibangun
1. **Multi-Stage Lead Scraper (Google Maps & Direktori Publik):**
   - Input pencarian: **Kata Kunci Niche** (mis. `Klinik Kecantikan`, `Kontraktor`, `Restoran`), **Lokasi / Kota** (bisa banyak kota sekaligus/batch), dan **Target Maksimal Leads**.
   - Data yang diambil: Nama Bisnis, Kategori, Alamat Lengkap, Kota, Rating, Jumlah Ulasan, Nomor Telepon, Link Google Maps, Status Website (Punya / Tidak Punya).
2. **Deep Website Enrichment Crawler (Nilai Jual Utama):**
   - Untuk setiap bisnis yang memiliki website, kunjungi halaman utama + halaman `/contact`, `/kontak`, `/about` secara paralel (async/worker pool).
   - Ekstrak otomatis: **Email bisnis** (`info@`, `admin@`, `sales@`, dll.), **Nomor/Link WhatsApp (`wa.me/...`)**, serta tautan **Instagram, Facebook, TikTok, dan LinkedIn**.
3. **Smart Filtering & Niche Finder (untuk Agensi & Tim Sales):**
   - Filter cepat di dashboard:
     - *"Hanya yang punya WhatsApp/Telepon"*
     - *"Hanya yang punya Email"*
     - *"Belum punya Website"* (target empuk untuk agensi jasa pembuatan website/SEO)
     - Filter minimum Rating & minimum Jumlah Ulasan.
   - **Auto-Deduplikasi** berdasarkan nomor telepon (dinormalisasi ke format `628xxx`) dan nama+alamat agar tidak ada data ganda.
4. **Validasi Dasar Leads:**
   - Normalisasi nomor telepon Indonesia (`08xx` / `+628xx`) menjadi format siap-klik `https://wa.me/628...`.
   - Validasi sintaks email & opsional pengecekan DNS MX record domain agar email valid.
5. **Stabilitas & Anti-Block:**
   - Rate-limiting acak yang manusiawi, rotasi User-Agent, dukungan input daftar proxy HTTP/SOCKS5 opsional di pengaturan.
   - Fitur **Pause / Resume** dan **Auto-Save per batch** ke SQLite sehingga progres tidak hilang saat kuota/koneksi terputus.
6. **Sistem Lisensi Siap Jual (Commercial Licensing):**
   - Sertakan modul `licensing.py` sederhana berbasis **License Key + Hardware ID (HWID)** (menggunakan HMAC-SHA256 offline verification + generator key CLI untuk admin) agar aplikasi versi desktop ini bisa langsung dijual dengan sistem aktivasi per perangkat/masa aktif.

### 3. Struktur Proyek & Kualitas Kode
- Pisahkan kode ke dalam struktur rapi:
  - `src/b2b_leads/main.py` (entry point + FastAPI server + auto-launch browser)
  - `src/b2b_leads/database.py` (model & CRUD SQLite)
  - `src/b2b_leads/scraper_maps.py` (engine pengumpul bisnis)
  - `src/b2b_leads/enricher.py` (async crawler email, WA, & medsos dari website)
  - `src/b2b_leads/validator.py` (normalisasi nomor WA & validasi MX email)
  - `src/b2b_leads/exporter.py` (ekspor XLSX/CSV berformat rapi)
  - `src/b2b_leads/licensing.py` (validasi lisensi HWID & CLI generator key)
  - `src/b2b_leads/static/` (UI Dashboard modern)
  - `tests/` (unit test `pytest` untuk validator, deduplikasi, exporter, dan licensing).
- Sertakan `README.md` berisi cara instalasi, cara menjalankan (`python -m b2b_leads`), dan cara generate license key untuk pembeli.

### 4. Langkah Pengerjaan
1. Buat struktur proyek, `pyproject.toml`, dan `requirements.txt`.
2. Bangun database SQLite, validator, dan modul licensing terlebih dahulu.
3. Bangun scraper Maps + async website enricher dengan penanganan error & timeout yang kuat.
4. Bangun FastAPI backend + real-time progress stream + UI dashboard interaktif.
5. Tulis unit test (`pytest`) dan pastikan seluruh test lulus 100%, lalu jalankan server untuk verifikasi UI.