# LeadDesk Pribadi

Aplikasi lokal gratis tanpa batas dan tanpa aktivasi lisensi untuk mengumpulkan data bisnis dari Google Maps, mengambil kontak langsung dari website (email, WhatsApp, media sosial), menandai favorit, memberi catatan riset, lalu mengekspornya ke Excel (`.xlsx`), `.csv`, atau `.json`.

Semua data disimpan di komputermu sendiri dalam satu file SQLite (`data/leaddesk.db`), sehingga aman untuk kebutuhan tugas kuliah, riset pasar, pemetaan UMKM, atau keperluan pribadi lainnya.

---

## Cara Menjalankan (Paling Cepat: 1 Klik)

### Di Windows
1. Buka folder proyek (`d:\Codes\LeadDesk`).
2. Klik dua kali file **`run.bat`** (atau jalankan `.\run.bat` lewat PowerShell).
3. Tunggu sekitar 2 detik. Server lokal berjalan dan browser otomatis membuka **`http://127.0.0.1:8000`**.
4. Untuk menghentikan aplikasi, tekan `Ctrl + C` di jendela terminal atau tutup jendela terminalnya.

### Di Linux / macOS
```bash
chmod +x run.sh
./run.sh
```

---

## Cara Instalasi & Menjalankan Manual (Jika Pindah ke PC Baru)

Pastikan **Python 3.11 atau lebih baru** sudah terpasang.

### 1. Buat Virtual Environment & Pasang Paket

Di Windows (PowerShell):
```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Di Linux / macOS:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Pasang Browser Chromium untuk Playwright (Jika Belum Ada)

Aplikasi otomatis mencari browser Chromium di cache lokal maupun Chrome/Edge yang sudah terpasang di sistem. Jika di PC baru belum ada browser sama sekali, jalankan satu kali:

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

### 3. Jalankan Server Lokal

```powershell
.\.venv\Scripts\python.exe -m leaddesk
```

Opsi tambahan yang bisa dipakai:

```powershell
# Ganti port jika port 8000 sedang dipakai aplikasi lain
.\.venv\Scripts\python.exe -m leaddesk --port 8080

# Jalankan server tanpa membuka browser otomatis
.\.venv\Scripts\python.exe -m leaddesk --no-browser

# Pakai file database SQLite terpisah (misal untuk memisahkan mata kuliah atau proyek tugas)
.\.venv\Scripts\python.exe -m leaddesk --db data/tugas_umkm.db
```

---

## Panduan Pemakaian di Dashboard

### 1. Eksplorasi Data Mendalam Skala Global (Tab Eksplorasi)
Ketik target apa saja dari seluruh dunia di kotak pencarian universal: nama tokoh/orang dalam maupun luar negeri, file geospasial/GIS (`.shp`, `.geojson`, `.kml`, `.gpkg`), dokumen (`.pdf`, `.docx`, `.xlsx`, `.pptx`, `.csv`, `.parquet`), repositori GitHub, paket PyPI/npm, CVE, domain/URL, email publik, `@username`, alamat IP, nomor telepon internasional (`+1`, `+44`, `+65`, `+81`, `+62`, dll.), atau topik riset. Setiap hasil selalu menyertakan **tautan URL lengkap (`https://...`)**, tombol `Salin Link`, dan tombol `Salin Semua Link`:
- **File, GIS (`.shp`) & Dataset Global**: menelusuri **Humanitarian Data Exchange (HDX)**, **CERN Zenodo**, **Crossref (150 juta+ dokumen/jurnal/DOI)**, **Internet Archive**, dan **GitHub Data Repos** untuk mendapatkan **link unduh file langsung** (`.shp`, `.geojson`, `.csv`, `.xlsx`, `.pdf`, `.docx`, `.zip`), sekaligus membedah file lokal PC (termasuk header biner ESRI Shapefile `.shp` & bounding box, GeoJSON, PE32/PE32+ `.exe`/`.dll`, arsip ZIP, SHA-256, dan pencarian kode lokal `local:<kata>`).
- **Orang & Sosmed Global**: menelusuri GitHub Users, 13 platform publik (GitHub, GitLab, DEV, HuggingFace, Kaggle, Medium, Mastodon, Instagram, TikTok, LinkedIn, YouTube, Linktree), crawl rantai Linktree/website pribadi, akun terverifikasi **Wikidata**, **Wikipedia EN + ID**, **Bluesky**, **Stack Overflow**, **OpenAlex & ORCID**, serta **Google News Global (EN) + Indonesia (ID)**.
- **Source & Repo**: bedah repositori GitHub (`owner/repo` atau URL GitHub) termasuk struktur file root & rilis terbaru, cari repositori open-source terpopuler, cek paket di PyPI (`pypi:<pkg>`) & npm (`npm:<pkg>`), serta cek detail kerentanan `CVE-YYYY-NNNNN` lewat OSV.dev.
- **Domain / Web**: DNS lengkap (A/AAAA/MX/NS/TXT/CNAME), sertifikat TLS & SAN, header HTTP & keamanan, fingerprint tech stack, RDAP registrasi domain, daftar subdomain dari Certificate Transparency (`crt.sh`), crawl kontak (email/WA/medsos) & profil tim, serta `robots.txt`.
- **Email**: validasi DNS MX, deteksi mail provider, Gravatar, pemindaian handle lintas platform, ditambah investigasi penuh domain emailnya.
- **Username**: pemindaian lintas platform publik (GitHub, DEV.to, GitLab, Reddit, npm, PyPI, dll.) serta pengayaan otomatis website/blog yang tertaut di profil.
- **Alamat IP**: Reverse DNS (PTR), informasi RDAP jaringan/CIDR, ASN, ISP, dan lokasi jaringan.
- **Nomor Telepon Indonesia**: normalisasi kanonik (`62`), identifikasi operator seluler atau kode wilayah kabel, tautan klik WhatsApp, dan pencarian rujukan terbuka.
- **Topik / Bisnis**: ringkasan ensiklopedia (Wikipedia ID/EN), hasil web terbuka, crawl kontak dari situs teratas, pencocokan silang SQLite lokal, dan tombol eskalasi 1 klik ke Scraper Google Maps.
- Setiap hasil tersimpan otomatis di SQLite dan bisa diekspor ke **Excel multi-sheet (`.xlsx`)** maupun **JSON (`.json`)**.

### 2. Mengumpulkan Data Bisnis (Tab Bisnis)
1. Pilih salah satu tombol **Contoh cepat** (`Kafe`, `Klinik`, `Kontraktor`, `Bengkel`) atau ketik kata kunci topik riset sendiri.
2. Isi kolom **Kota / Wilayah**. Kamu bisa memasukkan banyak kota sekaligus dipisah koma, misalnya: `Bandung, Yogyakarta, Surabaya`.
3. Tentukan **Target / Kota** (saran untuk uji coba awal: `10` sampai `20`).
4. Klik **Opsi Scraping** jika ingin mengatur ekstraksi kontak website, validasi DNS MX, atau mode browser latar belakang.
5. Klik **Mulai Scraping**. Selama berjalan, kamu bisa memakai tombol **Jeda**, **Lanjutkan**, **Hentikan**, dan **Lihat Log**. Data disimpan bertahap ke SQLite sehingga aman jika koneksi terputus.

### 3. Menyaring, Menandai Favorit, Catatan & Ekspor (Tab Bisnis & Profil)
- Gunakan segmen cepat di atas tabel: **Semua**, **Favorit**, **Punya WA**, **Punya Email**, **Tanpa Website**, plus pengurutan (Terbaru, Rating, Ulasan, Nama A-Z) dan pencarian instan (tekan `/` atau `Ctrl+K`).
- Klik nama bisnis atau **Detail** untuk membuka laci detail, menulis catatan riset, atau menjalankan pengambilan kontak website ulang.
- Di tab **Profil**, telusuri profil publik lintas platform berdasarkan nama, username, email, atau domain perusahaan lalu simpan ke koleksi lokal.
- Tombol ekspor (**Excel `.xlsx`**, **CSV `.csv`**, **JSON `.json`**, dan **Salin Email**) mengikuti filter yang sedang aktif.

### 4. Pengaturan, Backup & Reset (Tab Setelan)
- Atur jeda acak antar permintaan, jumlah worker paralel, atau daftar proxy opsional (kosongkan jika memakai koneksi internet biasa).
- Klik **Unduh Backup (`.db`)** kapan saja untuk menyimpan cadangan database SQLite pribadimu.
- Klik **Kosongkan Data** jika ingin memulai proyek tugas baru dari database bersih.

---

## Menjalankan Unit Test

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## Troubleshooting Umum

- **Port 8000 sudah terpakai**: jalankan `.\run.bat --port 8080` lalu buka `http://127.0.0.1:8080`.
- **Google Maps meminta persetujuan cookie atau hasil kosong**: hilangkan centang *Jalankan Browser di Latar Belakang*, jalankan ulang dengan target kecil (`5`), lalu lihat halaman yang tampil di Chromium.
- **PowerShell menolak aktivasi `.venv` (`ExecutionPolicy`)**: tidak perlu mengaktifkan venv secara manual, cukup klik `run.bat` atau panggil langsung `.\.venv\Scripts\python.exe -m leaddesk`.
