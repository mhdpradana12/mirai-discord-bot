# Mirai Bot

Bot asisten Discord berbasis **Gemini** yang bisa ngobrol santai, bantu mengerjakan tugas, mencari informasi di Google, mereview kode, membaca dokumen, membaca halaman web, dan membaca teks dari gambar (OCR). Ingatan percakapan, cooldown, dan batas harian tersimpan di SQLite, jadi tetap aman saat bot di-restart.

## Fitur

### AI

- **5 mode percakapan** yang dipilih otomatis: `casual`, `task`, `search`, `code`, dan `math`.
- **Pencarian Google** lewat prefix `#cari`.
- **Baca halaman web** lewat prefix `#link <url>`, dengan header mirip browser supaya lebih lolos proteksi WAF.
- **Review kode** dari file yang diunggah. Bisa beberapa file sekaligus.
- **Baca dokumen** (PDF, DOCX, XLSX, PPTX, EPUB), lalu dirangkum atau ditanyakan isinya.
- **OCR gambar** untuk membaca teks di gambar (bahasa Indonesia dan Inggris).
- **Dua API key**: satu untuk obrolan, kode, dokumen, dan OCR; satu khusus untuk `#cari` dan `#link`.
- **Retry dengan exponential backoff** untuk error 503/500, dan info waktu tunggu diteruskan ke user saat kena rate limit (429).
- Username user disisipkan ke prompt supaya balasan terasa personal.

### Memori

- Riwayat percakapan disimpan per user di SQLite.
- Riwayat lama yang tidak muat **diringkas otomatis** (di latar belakang) supaya konteks tetap nyambung.
- Statistik request per user (mode dan durasi) disimpan di database.

### Bot

- Aktif saat di-**mention** atau saat user **membalas pesan bot**.
- **Lock per user**, jadi pesan dari satu user diproses berurutan tanpa menghambat user lain.
- Pemanggilan API berjalan di thread terpisah, jadi bot tidak macet saat memproses.
- Balasan yang panjang (lebih dari 2000 karakter) atau jawaban mode matematika dikirim sebagai file `.md`.
- Pesan status ("Lagi baca dokumennya...") saat memproses file, dokumen, gambar, atau link.
- Shutdown yang rapi saat menerima SIGINT atau SIGTERM.

## Cara Pakai

| Perintah | Hasil |
|---|---|
| `@Mirai hei apa kabar` | Obrolan santai |
| `@Mirai cara bikin for loop` | Mode task |
| `@Mirai #cari jadwal F1` | Cari di Google |
| `@Mirai #link https://example.com rangkum ini` | Baca dan rangkum halaman web |
| `@Mirai` + unggah `file.py` | Review kode |
| `@Mirai` + unggah `report.pdf` + "tolong rangkum" | Baca dan rangkum dokumen |
| `@Mirai` + unggah `foto.jpg` | Baca teks di gambar (OCR) |
| Balas pesan bot | Memanggil bot tanpa mention |

Pesan yang berisi soal matematika (misalnya integral, matriks, persamaan) otomatis dijawab dengan langkah-langkah, rumus ditulis dengan simbol Unicode, dan hasilnya dikirim sebagai file `.md`.

### Format File yang Didukung

| Jenis | Format |
|---|---|
| Kode dan teks | `.py` `.js` `.ts` `.java` `.c` `.cpp` `.cs` `.go` `.rb` `.php` `.swift` `.kt` `.rs` `.lua` `.sh` `.html` `.css` `.jsx` `.tsx` `.vue` `.json` `.yaml` `.xml` `.csv` `.sql` `.txt` `.md` dan lainnya |
| Dokumen | `.pdf` `.docx` `.xlsx` `.pptx` `.epub` |
| Gambar (OCR) | `.jpg` `.jpeg` `.png` `.webp` `.bmp` |

Bila satu pesan memuat beberapa jenis lampiran, urutan prioritas pemrosesannya: dokumen, kode, gambar, lalu `#link`, kemudian teks biasa.

### Command

| Command | Keterangan |
|---|---|
| `!reset` | Hapus memori percakapan dan ringkasan |
| `!ping` | Cek latensi bot |
| `!sisa` | Cek sisa kuota pesan hari ini |
| `!stat` | Statistik pemakaian bot (admin) |
| `!resetlimit` | Reset batas harian sendiri (admin). Tambahkan mention untuk user lain, atau `all` untuk semua user |

## Batas Penggunaan

| Pengaturan | Nilai |
|---|---|
| Cooldown antar pesan | 5 detik |
| Batas pesan per user per hari | 30 |
| Ukuran file kode | maks. 50 KB |
| Ukuran dokumen | maks. 5 MB |
| Ukuran gambar | maks. 5 MB |
| Lampiran diproses per pesan | maks. 3 |
| Teks yang diekstrak dari dokumen | 6000 karakter |
| Teks yang diambil dari halaman web | 5000 karakter |

Semua nilai di atas bisa diubah di bagian konstanta pada awal kode. Model yang dipakai adalah `gemini-2.5-flash-lite`.

## Instalasi

### 1. Siapkan bot Discord

1. Buat aplikasi dan bot di [Discord Developer Portal](https://discord.com/developers/applications).
2. Di menu **Bot**, aktifkan **Message Content Intent**.
3. Undang bot ke server dengan izin membaca dan mengirim pesan, membaca riwayat pesan, dan melampirkan file.

### 2. Siapkan API key Gemini

Buat API key di [Google AI Studio](https://aistudio.google.com/apikey). Bot memakai dua key supaya kuota obrolan dan kuota pencarian terpisah.

### 3. Pasang dependensi

```
pip install -U discord.py google-genai python-dotenv aiohttp pymupdf python-docx openpyxl python-pptx ebooklib pytesseract Pillow beautifulsoup4
```

Untuk fitur OCR, pasang juga **Tesseract**:

```
# Linux (Debian/Ubuntu)
sudo apt install tesseract-ocr tesseract-ocr-ind tesseract-ocr-eng
```

Di Windows, pasang Tesseract dari installer-nya, sertakan data bahasa Indonesia, lalu pastikan folder instalasinya ada di `PATH`.

### 4. Buat file `.env`

```
DISCORD_TOKEN=token_bot_discord
GEMINI_API_KEY_CHAT=api_key_untuk_obrolan_dan_kode
GEMINI_API_KEY_SEARCH=api_key_khusus_search
ADMIN_ID=id_discord_admin
```

`ADMIN_ID` adalah ID akun Discord yang boleh memakai `!stat` dan `!resetlimit`.

### 5. Jalankan

```
python main.py
```

Saat pertama kali jalan, bot membuat `mirai_memory.db` (database) dan `mirai_debug.log` (log) secara otomatis.

## Catatan Keamanan

- **Jangan commit file `.env`.** Isinya token bot dan API key.
- `mirai_memory.db` berisi riwayat percakapan user, jadi jangan dipublikasikan.
