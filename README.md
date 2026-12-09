# Phimart Interactive Analytics Dashboard

Dashboard analitik web interaktif pengganti dashboard Power BI Phimart (PHI Mini Market). Aplikasi ini mengonversi SQL dump MySQL/MariaDB `phi_minimart` ke SQLite secara otomatis, lalu menyajikannya dalam lima tab: Overview (dengan peta), Produk & Kategori, Karyawan, Penjualan, dan Analisis Inferensia.

**Teknologi:** Python 3.11 · Flask · Pandas · NumPy · SQLite · SQLAlchemy · SciPy · HTML/CSS/JavaScript · Plotly.js · Leaflet.js + OpenStreetMap

Tidak memerlukan XAMPP, MySQL Server, atau MariaDB.

---

## 1. Menjalankan di Windows (PowerShell)

### Prasyarat
- **Python 3.11** (64-bit). Unduh dari <https://www.python.org/downloads/>. Saat instalasi, centang **"Add python.exe to PATH"**.
- Koneksi internet hanya diperlukan untuk `pip install` dan untuk memuat *tile* peta OpenStreetMap. Plotly.js dan Leaflet sudah disertakan di `static/vendor/`.

### Langkah instalasi (sekali saja)

Buka **Windows PowerShell**, lalu:

```powershell
# 1. Masuk ke folder proyek (sesuaikan lokasi hasil ekstrak ZIP)
cd C:\Users\NamaAnda\Downloads\phimart_dashboard

# 2. Cek versi Python
py -3.11 --version

# 3. Buat virtual environment
py -3.11 -m venv .venv

# 4. Izinkan skrip aktivasi untuk sesi PowerShell ini saja
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

# 5. Aktifkan virtual environment (prompt akan diawali "(.venv)")
.\.venv\Scripts\Activate.ps1

# 6. Pasang dependensi
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Menjalankan aplikasi

```powershell
.\.venv\Scripts\Activate.ps1      # bila belum aktif
python app.py
```

Buka **<http://127.0.0.1:5000>** di browser (Chrome/Edge/Firefox). Hentikan server dengan `CTRL + C`.

Saat dijalankan, aplikasi memeriksa `data/phi_minimart.db`:

| Kondisi | Tindakan |
|---|---|
| Database ada, valid, dan hash file SQL sama | Import **dilewati** (start ±2 detik) |
| Database belum ada / rusak / gagal validasi | Import otomatis dari `data/phi_minimart.sql` (±10–30 detik) |
| File `phi_minimart.sql` diganti/diperbarui | Hash SHA-256 berbeda → database **dibangun ulang otomatis** |

### Perintah tambahan

```powershell
python app.py --port 8080          # port lain
python app.py --rebuild            # paksa bangun ulang database lalu jalankan
python importer.py --check         # cek status database (VALID / TIDAK VALID)
python importer.py --rebuild       # bangun ulang database saja, tampilkan laporan validasi
python analisis_inferensia.py      # cetak hasil uji statistik di terminal
```

Jika Python 3.11 tidak dikenali oleh `py -3.11`, gunakan `python -m venv .venv` dengan Python 3.11 yang ada di PATH.

---

## 2. Struktur proyek

```
phimart_dashboard/
├── index.html               # halaman dashboard (5 tab)
├── app.py                   # server Flask + endpoint API; memanggil importer saat start
├── importer.py              # konversi SQL dump MySQL → SQLite + validasi + tabel turunan
├── data_service.py          # koneksi SQLAlchemy, filter, agregasi & KPI
├── analisis_inferensia.py   # uji asumsi & uji hipotesis (SciPy)
├── requirements.txt
├── .env.example             # contoh konfigurasi (salin menjadi .env bila perlu)
├── .gitignore
├── README.md
├── data/
│   ├── phi_minimart.sql     # SUMBER ASLI (tidak diubah)
│   ├── phi_minimart.db      # hasil import otomatis (SQLite)
│   └── koordinat_kota.csv   # referensi koordinat pusat kota untuk peta
└── static/
    ├── css/style.css
    ├── js/app.js
    └── vendor/              # Plotly.js 2.35.3 & Leaflet 1.9.4 (lokal, tanpa CDN)
```

---

## 3. Hasil analisis SQL dump

| Aspek | Temuan |
|---|---|
| Dialek | `mysqldump 10.11`, MySQL Server **5.0.51**, encoding latin1, akhir baris **CRLF** |
| Struktur | 8 tabel, engine **MyISAM** (tidak ada FOREIGN KEY), *extended insert* (satu `INSERT` berisi ribuan tuple) |
| Ukuran | 35,7 MB, 271 baris fisik |

### Sintaks MySQL yang tidak kompatibel dengan SQLite dan penanganannya

| Sintaks MySQL | Penanganan di `importer.py` |
|---|---|
| Backtick `` `nama` `` | Diganti identifier standar `"nama"` |
| `ENGINE=MyISAM DEFAULT CHARSET=latin1` | Dibuang (tidak relevan di SQLite) |
| `int(11)` | `INTEGER` |
| `varchar(n)` | `TEXT`; panjang maksimum diperiksa setelah import |
| `datetime` | `TEXT` ISO `YYYY-MM-DD HH:MM:SS`; format divalidasi per nilai |
| `KEY nama (kolom, …)` di dalam `CREATE TABLE` | Dipisah menjadi `CREATE INDEX` |
| `/*!40101 SET … */;`, `SET @saved_cs_client …` | Diabaikan secara eksplisit (variabel sesi MySQL) |
| `/*!40000 ALTER TABLE … DISABLE KEYS */` | Diabaikan secara eksplisit (optimasi MyISAM) |
| `LOCK TABLES … WRITE` / `UNLOCK TABLES` | Diganti transaksi SQLite |
| Literal string dengan escape backslash MySQL (`\'`, `\n`, …) | Di-parse oleh tokenizer sendiri |

Setiap statement yang **tidak dikenali** menghentikan import dengan pesan error (tidak diabaikan diam-diam). File sementara `.db.tmp` dihapus dan database lama tidak tertimpa. Hal ini sudah diuji dengan sengaja menyisipkan sintaks asing (`PARTITION BY`) dan tuple berjumlah kolom salah.

### Validasi import (hasil aktual)

| Tabel | Baris di dump | Baris di SQLite | Status |
|---|---:|---:|---|
| ms_cabang | 500 | 500 | cocok |
| ms_harga_harian | 45.018 | 45.018 | cocok |
| ms_karyawan | 30 | 30 | cocok |
| ms_kategori | 3 | 3 | cocok |
| ms_kota | 95 | 95 | cocok |
| ms_produk | 41 | 41 | cocok |
| ms_propinsi | 34 | 34 | cocok |
| tr_penjualan | 437.724 | 437.724 | cocok |

Selain jumlah baris, importer juga memvalidasi:
- jumlah nilai non-NULL per kolom dan **checksum (jumlah total) setiap kolom integer**, dihitung dari dump dan dari SQLite;
- tipe setiap nilai integer (`typeof = integer`), format seluruh nilai `datetime`, dan aturan `NOT NULL`;
- tidak ada duplikasi primary key;
- **9 relasi logis** (mis. `tr_penjualan.kode_produk → ms_produk`, `ms_cabang.kode_kota → ms_kota`). Semuanya 0 baris tanpa pasangan.

Hasil validasi disimpan di tabel `_import_meta` dan ditampilkan pada *tooltip* status database di pojok kanan atas dashboard.

### Tabel turunan (dibuat importer; tabel sumber tidak diubah)
- **`fact_penjualan`**: `tr_penjualan` + atribut master + harga *as-of*. Harga diambil dari `ms_harga_harian` dengan **kode_produk dan kode_cabang yang sama, serta `tgl_berlaku` terakhir yang ≤ `tgl_transaksi`**. Hasilnya diverifikasi identik 100% dengan `pandas.merge_asof`; 437.724 dari 437.724 baris mendapat harga.
- **`agg_produk_harian`**: agregat tanggal × cabang × produk (44.894 baris) untuk grafik yang cepat. Seluruh filter tetap berlaku.

---

## 4. Definisi metrik & keputusan data

| Metrik | Definisi |
|---|---|
| **Nilai penjualan** | `jumlah_pembelian × harga_berlaku_cabang` (harga *as-of*) |
| **Baris detail penjualan** | Jumlah baris `tr_penjualan`. **Bukan jumlah nota**, karena dump tidak memiliki nomor nota/transaksi |
| **Sesi kasir-harian** | Kombinasi unik tanggal × cabang × kasir (10.585). Pendekatan aktivitas, bukan nota |
| **Kuantitas satuan** | `jumlah_pembelian × unit` dalam `kode_satuan` produk (mie instant: 1 kotak = 40 bks). **Tidak pernah dijumlahkan lintas satuan** |
| **Margin kotor indikatif** | `(harga − modal) × jumlah`. **Bukan profit final**, karena makna `biaya_cabang` (per unit? per transaksi? per hari?) belum dipastikan |

Temuan data penting:
- Dari **500 cabang terdaftar** di 95 kota, **hanya 3 cabang yang memiliki transaksi**: CABANG-039 Makassar, CABANG-047 Jakarta Pusat, dan CABANG-065 Surabaya. Semua perbandingan antarcabang terbatas pada tiga cabang ini.
- Periode transaksi: 1 Jan – 30 Des 2008 (365 tanggal). Kolom waktu selalu 00:00:00, sehingga tidak ada analisis per jam.
- Kasir **065-078** tidak memiliki transaksi, sedangkan **065-076** mencatat ±2× baris kasir lain. Dashboard menampilkannya sebagai catatan data tanpa menafsirkannya sebagai kinerja.
- **Peta:** dump tidak memuat koordinat cabang. Titik peta memakai **koordinat pusat kota** dari `data/koordinat_kota.csv` (95 kota, nilai dapat dikoreksi di file tersebut). Ini bukan lokasi toko.

---

## 5. Isi dashboard

| Tab | Konten |
|---|---|
| **Overview** | 6 KPI, total penjualan per bulan (total/per cabang), distribusi kategori, top 10 produk, performa cabang (grafik + tabel), **peta Leaflet** persebaran cabang & performa per kota, insight otomatis dari data aktual |
| **Produk & Kategori** | Ringkasan per `kode_satuan`, kuantitas per bulan untuk satuan terpilih, heatmap kuantitas produk × bulan, performa kategori per bulan, harga rata-rata tertimbang per produk, heatmap nilai produk × bulan, tabel ranking yang dapat diurutkan |
| **Karyawan** | Distribusi karyawan per cabang & jenis kelamin, perbandingan deskriptif (rata-rata & median), aktivitas kasir, boxplot baris per hari, heatmap kasir × bulan, catatan data, tabel kasir |
| **Penjualan** | Tren harian + rata-rata bergerak 7 hari, cabang per bulan, rata-rata per hari dalam seminggu, komposisi kategori per cabang, tabel kota, analisis provinsi, **tabel detail** dengan pencarian, pengurutan, dan pagination di server |
| **Analisis Inferensia** | 4 uji hipotesis lengkap: H0/H1, metode, alasan pemilihan, uji asumsi, statistik uji, df, p-value, α, ukuran efek, keputusan, interpretasi, implikasi bisnis, keterbatasan, dan uji lanjut bila signifikan |

**Filter global:** rentang tanggal, cabang, kategori, produk (opsinya mengikuti kategori & satuan), dan satuan, plus tombol **Reset filter**. Semua filter dikirim ke backend dan memengaruhi seluruh query, termasuk analisis inferensia. Warna sekuensial: nilai rendah = `#FAC3F4` (terang) → `#A594F7` → `#4532DC` (gelap). Warna kategorikal cabang tetap per entitas dan sudah divalidasi untuk buta warna di latar gelap.

---

## 6. Analisis inferensia

Unit analisis harian dipakai untuk uji beda agar 437 ribu baris detail tidak diperlakukan sebagai observasi independen. Metode **dipilih otomatis** dari uji asumsi, bukan dengan menjalankan semua metode:

```
Normalitas per kelompok (Shapiro-Wilk, n ≤ 5000; D'Agostino-Pearson, n > 5000)
Homogenitas varians (Levene, center = median)
  semua normal + varians homogen     → One-Way ANOVA   (+ Tukey HSD)
  semua normal + varians tidak homogen → Welch ANOVA   (+ Games-Howell)
  ada yang tidak normal              → Kruskal-Wallis  (+ Dunn-Bonferroni)
Korelasi: keduanya normal → Pearson, selain itu → Spearman
```

Hasil pada seluruh data (α = 0,05):

| # | Uji | Metode terpilih | Statistik | p-value | Keputusan |
|---|---|---|---|---|---|
| 1 | Nilai penjualan harian antar cabang | Kruskal-Wallis (2 cabang tidak normal) | H = 4,955 | 0,0840 | Gagal menolak H0 |
| 2 | Nilai penjualan harian antar hari dalam seminggu | One-Way ANOVA (normal & homogen) | F(6, 358) = 1,318 | 0,2483 | Gagal menolak H0 |
| 3 | Jumlah pembelian per baris antar kategori | Kruskal-Wallis (data diskret 1–20) | H = 4,284 | 0,1174 | Gagal menolak H0 |
| 4 | Harga berlaku vs kuantitas per baris (z-score dalam produk-cabang) | Spearman (tidak normal) | ρ = 0,0006 | 0,8968 | Gagal menolak H0 |

Pada α = 0,10, uji 1 menjadi signifikan dan uji lanjut Dunn menunjukkan pasangan Jakarta Pusat vs Surabaya (p = 0,079); dashboard menampilkannya otomatis. Implementasi Welch ANOVA sudah dicocokkan dengan `statsmodels` dan hasilnya identik.

**Keterbatasan:** hanya 3 cabang aktif; data satu tahun tanpa hari libur, jam, atau nomor nota; observasi harian mungkin berautokorelasi; profit tidak diuji karena definisi `biaya_cabang` belum pasti. Distribusi data (jumlah pembelian seragam 1–20, cabang hampir identik) menunjukkan karakteristik data sintetis/latihan, sehingga hasil "tidak signifikan" adalah temuan yang wajar.

---

## 7. Endpoint API

Semua endpoint menerima filter opsional `start`, `end` (YYYY-MM-DD), `cabang`, `kategori`, `produk`, dan `satuan` (dipisah koma).

| Endpoint | Isi |
|---|---|
| `GET /api/health` | Status validitas database |
| `GET /api/meta` | Opsi filter, rentang tanggal, laporan import |
| `GET /api/overview` | KPI, bulanan, kategori, top 10, cabang, peta, insight |
| `GET /api/produk?satuan_fokus=kg` | Data tab Produk & Kategori |
| `GET /api/karyawan` | Data tab Karyawan |
| `GET /api/penjualan` | Data tab Penjualan |
| `GET /api/penjualan/detail?q=&sort=&order=&page=&size=` | Tabel detail (pagination di server, maksimal 100 baris/halaman) |
| `GET /api/inferensia?alpha=0.05` | Hasil uji hipotesis |

---

## 8. Pemecahan masalah

| Masalah | Solusi |
|---|---|
| `Activate.ps1 cannot be loaded because running scripts is disabled` | Jalankan `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` lalu aktifkan ulang |
| `py` tidak dikenali | Pakai `python` (pastikan versi 3.11 dengan `python --version`) |
| Port 5000 sudah dipakai | `python app.py --port 8080` |
| Peta tampil tanpa latar | Tile OpenStreetMap membutuhkan internet; titik kota & popup tetap berfungsi |
| Ingin import ulang dari awal | `python importer.py --rebuild` atau hapus `data\phi_minimart.db` lalu jalankan `python app.py` |
| Push ke GitHub ditolak karena file > 100 MB | `phi_minimart.db` (±160 MB) dapat dibangun ulang otomatis. Tambahkan `data/phi_minimart.db` ke `.gitignore` sebelum commit |
