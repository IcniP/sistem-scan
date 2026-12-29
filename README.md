# Smart Scan & Klasifikasi Dokumen (Fujitsu SP-1425 Edition)

Aplikasi desktop super ringan (**~61 MB RAM**) untuk scan dokumen dengan **Fujitsu SP-1425**, klasifikasi otomatis berbasis **Halaman 1**, **Preview PDF**, dan penyimpanan otomatis ke folder tujuan — dirancang khusus agar lancar di laptop **Intel Core i3 / RAM 4 GB** (100% lokal & gratis, tanpa perlu install Python).

---

## Download Paket Siap Pakai (Windows 64-bit)

> **PENTING:** Jangan gunakan tombol `Code → Download ZIP` di GitHub (karena file besar disimpan via Git LFS). Gunakan link download langsung di bawah ini:

### [⬇ Download SmartScanClassifier_Portable_v1.0.zip (161,9 MB)](https://github.com/IcniP/sistem-scan/raw/main/release/SmartScanClassifier_Portable_v1.0.zip)

---

## Cara Pasang di Laptop Target (3 Langkah)

1. **Download & Extract** `SmartScanClassifier_Portable_v1.0.zip` ke folder pendek (misal `D:\SmartScan`).
2. Pastikan driver resmi **PaperStream IP (TWAIN)** untuk **Fujitsu SP-1425** sudah terinstall, lalu klik 2× **`INSTALL_NAPS2.bat`** *(cukup sekali saja di awal)*.
3. Klik 2× **`SmartScanClassifier.exe`** — aplikasi langsung siap dipakai!

---

## Fitur Utama

* **Scanner Fujitsu SP-1425 (TWAIN / PaperStream IP):**
  * **4 Paper Source:** `Front Side (ADF)`, `Back Side (ADF)`, `Both Side (Duplex)`, dan `Flatbed`.
  * **Deteksi Sensor Kertas Bawaan (`Siaga Kertas (ADF)` + `⏹ STOP`):** khusus mode non-Flatbed — membaca sensor kertas feeder bawaan scanner (`WIA 3087`). Jika ada kertas → langsung scan; jika kosong → **tidak** menjalankan scanner.
  * **Advanced Settings (`⚙ Advanced`):** driver TWAIN/WIA, ukuran kertas scan, auto-luruskan (`--deskew`), auto-buang halaman kosong (*blank page removal*), brightness/contrast, dan jeda cek sensor.
* **2 Mode Kerja:**
  * **Mode Terpandu:** ketik Nama Orang → pilih Tipe → Scan → klik `Lanjut Tipe →`.
  * **Mode Otomatis (Halaman 1 Saja):** khusus berkas tersusun — hanya OCR Halaman 1 agar super cepat, halaman berikutnya otomatis ikut ke berkas yang sama.
* **7 Kategori Bawaan (+ tombol `+ Add` & ganti tipe manual):**
  1. `SK (Surat Keterangan)` *(manual / tambah keyword via `+ Add`)*
  2. `IPK` (`instruksi pencairan kredit`)
  3. `Ceklist` (`cek list`, `ceklist`)
  4. `BA SK` *(manual / tambah keyword via `+ Add`)*
  5. `Asuransi` (`asuransi`)
  6. `PK` (`perjanjian kredit briguna`)
  7. `Riplay` (`riplay`)
* **Preview PDF Interaktif:** navigasi halaman, putar 90°, hapus halaman, tambah halaman, atur ukuran kertas (`Asli / A4 / F4 / Letter`) & kompresi target ukuran file (`300 KB – 2 MB`).
* **Folder Tujuan Manual + Checklist `Stay`:**
  * **`Stay` dicentang:** folder terkunci dan terus dipakai untuk penyimpanan berikutnya.
  * **`Stay` tidak dicentang:** folder hanya dipakai 1× simpan, lalu otomatis kembali ke folder terakhir sebelumnya.
* **Compose Gmail Draft Otomatis (`✉ Gmail Draft`):**
  * Otomatis membaca seluruh file PDF dari folder yang baru selesai disimpan, melampirkan semuanya ke **Draft Gmail** (via IMAP + App Password 16 huruf — mendukung Gmail bahasa Inggris `[Gmail]/Drafts` maupun Indonesia `[Gmail]/Draf`), lalu langsung membuka tab **Gmail Drafts** di browser untuk dicek & dikirim.
* **Kirim Folder via LAN / LAN Messenger 1.2.35 (`☑ Langsung kirim folder setelah Simpan`):**
  * Otomatis mengambil daftar orang dari **LAN Messenger 1.2.35** (UDP `239.255.100.100:50000` & AppData lokal), sesama PC **SmartScanClassifier** di LAN, dan kontak **Shared Folder LAN (`\\PC\Share`)**.
  * Jika dicentang, begitu selesai klik **Simpan**, seluruh folder PDF langsung dikirim ke orang yang dipilih (via TCP LAN langsung, Shared Folder `\\PC\Share`, atau auto-copy Clipboard + buka `LAN Messenger` tinggal `Ctrl+V`).
