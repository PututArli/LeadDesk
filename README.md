# LeadDesk Pribadi

Aplikasi lokal gratis tanpa batas dan tanpa aktivasi lisensi untuk mengumpulkan data bisnis dari Google Maps, mengambil kontak langsung dari website (email, WhatsApp, media sosial), menandai favorit, memberi catatan riset, lalu mengekspornya ke Excel (`.xlsx`), `.csv`, atau `.json`.

Semua data disimpan di komputermu sendiri dalam satu file SQLite (`data/b2b_leads.db`), sehingga aman untuk kebutuhan tugas kuliah, riset pasar, pemetaan UMKM, atau keperluan pribadi lainnya.

---

## Cara Menjalankan (Paling Cepat: 1 Klik)

### Di Windows
1. Buka folder proyek (`d:\Codes\new`).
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
.\.venv\Scripts\python.exe -m b2b_leads
```

Opsi tambahan yang bisa dipakai:

```powershell
# Ganti port jika port 8000 sedang dipakai aplikasi lain
.\.venv\Scripts\python.exe -m b2b_leads --port 8080

# Jalankan server tanpa membuka browser otomatis
.\.venv\Scripts\python.exe -m b2b_leads --no-browser

# Pakai file database SQLite terpisah (misal untuk memisahkan mata kuliah atau proyek tugas)
.\.venv\Scripts\python.exe -m b2b_leads --db data/tugas_umkm.db
```

---

## Panduan Pemakaian di Dashboard

### 1. Mengumpulkan Data Bisnis (Tab Scraper & Data)
1. Pilih salah satu tombol **Isi cepat** (`Kafe & Restoran`, `Klinik Kecantikan`, `Kontraktor Bangunan`, `Bengkel Mobil`) atau ketik kata kunci topik riset sendiri.
2. Isi kolom **Kota / Wilayah**. Kamu bisa memasukkan banyak kota sekaligus dipisah koma, misalnya: `Bandung, Yogyakarta, Surabaya`.
3. Tentukan **Target per Kota** (saran untuk uji coba awal: `10` sampai `20`).
4. Pilih opsi tambahan:
   - **Ambil Email, WA & Medsos dari Website**: otomatis mengunjungi halaman utama dan halaman `/contact`, `/kontak`, `/about`, `/tentang` di setiap website bisnis.
   - **Cek DNS MX Email**: mengecek apakah domain email benar-benar memiliki mail server aktif.
   - **Jalankan Browser di Latar Belakang**: hilangkan centang ini jika ingin melihat jendela Chromium bekerja secara langsung.
5. Klik **Mulai Scraping**. Selama berjalan, kamu bisa memakai tombol **Jeda**, **Lanjutkan**, **Hentikan**, dan **Lihat Log**. Data disimpan bertahap ke SQLite sehingga aman jika koneksi terputus.

### 2. Menyaring, Menandai Favorit & Menulis Catatan
- Gunakan filter cepat di atas tabel: **Hanya Favorit**, **Punya WA/Telepon**, **Punya Email**, **Belum Punya Website**, plus filter **Kota**, **Sumber Job**, **Min Rating**, **Min Ulasan**, dan kotak pencarian teks.
- Klik **Tandai** pada baris bisnis untuk memasukkan data ke daftar **Favorit** (baris favorit otomatis naik ke bagian atas tabel).
- Klik **Catatan** pada baris bisnis untuk menyimpan catatan riset pribadi (misalnya status survei atau keterangan sampel).
- Klik **Tambah Data Manual** jika kamu ingin memasukkan data tambahan sendiri agar tergabung di tabel dan hasil ekspor.

### 3. Mengekspor Data untuk Tugas atau Laporan
Tombol ekspor mengikuti filter yang sedang aktif di layar:
- **Excel (`.xlsx`)**: tabel rapi dengan header, auto-filter, lebar kolom otomatis, catatan, dan hyperlink WhatsApp/Website/Maps siap klik.
- **CSV (`.csv`)**: format UTF-8 BOM sehingga langsung terbuka rapi di Microsoft Excel atau Google Sheets.
- **JSON (`.json`)**: cocok untuk diolah kembali di skrip Python, Jupyter Notebook, atau aplikasi web.
- **Salin Email**: menyalin seluruh alamat email dari hasil filter langsung ke clipboard.

### 4. Cek Kontak Satu Website (Tab Cek Website)
Tempel satu alamat website bisnis untuk langsung mengekstrak email (termasuk yang disamarkan Cloudflare `data-cfemail`), nomor WhatsApp, tautan Instagram/Facebook/TikTok/LinkedIn, dan hasil cek MX domain tanpa perlu menjalankan scraping Maps.

### 5. Pengaturan, Backup & Reset (Tab Pengaturan & Backup)
- Atur jeda acak antar permintaan, jumlah worker paralel, atau daftar proxy opsional (kosongkan jika memakai koneksi internet biasa).
- Klik **Unduh Backup SQLite (`.db`)** kapan saja untuk menyimpan cadangan database pribadimu.
- Klik **Kosongkan Semua Data** jika ingin memulai proyek tugas baru dari database bersih.

---

## Menjalankan Unit Test

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## Troubleshooting Umum

- **Port 8000 sudah terpakai**: jalankan `.\run.bat --port 8080` lalu buka `http://127.0.0.1:8080`.
- **Google Maps meminta persetujuan cookie atau hasil kosong**: hilangkan centang *Jalankan Browser di Latar Belakang*, jalankan ulang dengan target kecil (`5`), lalu lihat halaman yang tampil di Chromium.
- **PowerShell menolak aktivasi `.venv` (`ExecutionPolicy`)**: tidak perlu mengaktifkan venv secara manual, cukup klik `run.bat` atau panggil langsung `.\.venv\Scripts\python.exe -m b2b_leads`.
