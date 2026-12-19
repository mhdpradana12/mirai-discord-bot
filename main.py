"""
╔══════════════════════════════════════════════════════════════════╗
║                   MIRAI BOT — v2.0                               ║
║  Discord AI Assistant powered by Gemini + Search                 ║
╚══════════════════════════════════════════════════════════════════╝

FITUR:
  [DB]  SQLite memory + cooldown + daily limit persistent (survive restart)
  [DB]  Statistik request per user tersimpan di DB
  [DB]  Auto-summarize history lama → konteks tetap nyambung [BARU]
  [AI]  5 mode prompt: casual / task / search / code / math
  [AI]  Trim history + auto-summarize kalau history hampir penuh [BARU]
  [AI]  Inject username biar personal
  [AI]  Dual API — KEY_CHAT untuk obrolan+kode, KEY_SEARCH untuk #cari & #link
  [AI]  Prefix #cari → paksa Google Search
  [AI]  Prefix #link → scraping halaman web (WAF-friendly) [BARU]
  [AI]  Retry logic + exponential backoff (handle 503/500)
  [AI]  Retry delay info dari Gemini diterusin ke user (429)
  [FILE] File kode (.py, .js, dll) — review otomatis
  [FILE] Dokumen (.pdf, .docx, .xlsx, .pptx, .epub) — ekstrak teks [BARU]
  [FILE] Gambar OCR (.jpg, .png, .webp, .bmp) — baca teks di gambar [BARU]
  [BOT] Lock per-user (bukan global lock)
  [BOT] asyncio.to_thread() — bot nggak stuck typing
  [BOT] Daily limit 30 pesan/user/hari (persistent, survive restart)
  [BOT] Cooldown persistent (survive restart)
  [BOT] Trigger: mention ATAU reply ke pesan bot
  [BOT] Status message saat analisa file ("Lagi baca filenya...")
  [BOT] Multiple file attachment (proses semua sekaligus)
  [BOT] Auto kirim .md kalau reply panjang atau mode math
  [BOT] Graceful shutdown (SIGINT/SIGTERM)
  [CMD] !reset, !ping, !sisa, !stat (admin), !resetlimit (admin)

REQUIREMENTS:
  pip install -U discord.py google-genai python-dotenv aiohttp \
      pymupdf python-docx openpyxl python-pptx ebooklib \
      pytesseract Pillow beautifulsoup4

  # Untuk OCR (install tesseract binary):
  apt install tesseract-ocr tesseract-ocr-ind tesseract-ocr-eng

.env:
  DISCORD_TOKEN=your_discord_token
  GEMINI_API_KEY_CHAT=your_key_untuk_obrolan_dan_kode
  GEMINI_API_KEY_SEARCH=your_key_khusus_search
  ADMIN_ID=your_discord_user_id

CARA PAKAI:
  @Mirai hei apa kabar                          → casual
  @Mirai cara bikin for loop                    → task
  @Mirai #cari jadwal F1                        → search Google
  @Mirai #link https://example.com rangkum ini  → scraping web [BARU]
  @Mirai [upload file.py]                       → analisa kode
  @Mirai [upload report.pdf] tolong rangkum     → baca + rangkum PDF [BARU]
  @Mirai [upload foto.jpg]                      → baca teks di gambar (OCR) [BARU]
  Reply pesan bot                               → trigger tanpa mention
"""

import discord
from discord.ext import commands, tasks
from google import genai
from google.genai import types
import os
import re
import json
import sqlite3
import asyncio
import time
import logging
import signal
import threading
import tempfile
import aiohttp
from datetime import datetime
from dotenv import load_dotenv

# ══════════════════════════════════════════
# SETUP LOGGING
# ══════════════════════════════════════════
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler("mirai_debug.log"),
        logging.StreamHandler()
    ]
)

load_dotenv()
TOKEN          = os.getenv('DISCORD_TOKEN')
API_KEY_CHAT   = os.getenv('GEMINI_API_KEY_CHAT')
API_KEY_SEARCH = os.getenv('GEMINI_API_KEY_SEARCH')
ADMIN_ID       = os.getenv('ADMIN_ID', '')

# ══════════════════════════════════════════
# KONSTANTA
# ══════════════════════════════════════════
COOLDOWN_SECONDS     = 5
MAX_HISTORY_CHARS    = 3200
SUMMARIZE_THRESHOLD  = int(MAX_HISTORY_CHARS * 0.80)  # 2560 chars → trigger summarize
MAX_SUMMARY_CHARS    = 500
MAX_DISCORD_LEN      = 2000
DAILY_MSG_LIMIT      = 30
API_TIMEOUT          = 45.0          # Naik sedikit untuk dokumen besar
MAX_FILE_SIZE_KB     = 50            # Batas file kode
MAX_DOCUMENT_SIZE_MB = 5             # Batas dokumen (PDF, DOCX, dll)
MAX_IMAGE_SIZE_MB    = 5             # Batas gambar OCR
MAX_RETRY            = 3
MAX_FILES_PER_MSG    = 3
MODEL_NAME           = "gemini-2.5-flash-lite"
MAX_EXTRACTED_CHARS  = 6000          # Batas ekstraksi teks dokumen (~1500 token)
MAX_SCRAPE_CHARS     = 5000          # Batas teks scraping #link
MIN_OCR_CHARS        = 15            # Minimum teks OCR yang dianggap valid
URL_PATTERN          = re.compile(r'^https?://\S+$')

TASK_KEYWORDS = [
    "cara", "langkah", "gimana", "tolong", "bantu", "jelaskan",
    "buatin", "bikinin", "contoh", "kerjain", "tugas", "hitung",
    "translate", "terjemah", "koreksi", "perbaiki", "rangkum",
    "cari tahu", "apa itu", "bedanya", "rekomendasi", "bisa nggak",
    "tolong bantu", "minta tolong", "cariin", "kasih tau"
]

MATH_KEYWORDS = [
    # Istilah formal
    "integral", "turunan", "diferensial", "limit", "matriks",
    "determinan", "vektor", "aljabar", "persamaan", "pertidaksamaan",
    "logaritma", "eksponen", "trigonometri", "sinus", "cosinus",
    "tangen", "statistik", "probabilitas", "kombinasi", "permutasi",
    "barisan", "deret", "geometri", "pythagoras", "kalkulus",
    "buktikan", "tentukan nilai", "cari nilai", "selesaikan",
    # Bahasa sehari-hari
    "mtk", "matematika", "math", "maths", "hitungan",
    "soal", "nilai x", "nilai y", "berapakah", "berapa nilai",
    "rumus", "pecahan", "desimal", "persen", "luas", "keliling",
    "volume", "kecepatan", "jarak", "waktu", "angka",
]

# File kode yang bisa di-review langsung (teks)
ALLOWED_EXTENSIONS = {
    '.py', '.js', '.ts', '.java', '.c', '.cpp', '.cs', '.go',
    '.rb', '.php', '.swift', '.kt', '.rs', '.r', '.m', '.lua',
    '.sh', '.bash', '.ps1', '.bat',
    '.html', '.css', '.jsx', '.tsx', '.vue', '.svelte',
    '.json', '.yaml', '.yml', '.toml', '.xml', '.csv', '.env',
    '.ini', '.cfg', '.conf',
    '.txt', '.md', '.rst', '.log',
    '.sql',
}

# Dokumen — teks diekstrak pakai library
DOCUMENT_EXTENSIONS = {'.pdf', '.docx', '.xlsx', '.xls', '.pptx', '.epub'}

# Gambar — teks dibaca via OCR
IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}


# ══════════════════════════════════════════
# CUSTOM EXCEPTIONS
# [BUG FIX] Dipindah ke sini — harus SEBELUM AIManager karena dipakai di _call_api
# ══════════════════════════════════════════
class RateLimitError(Exception):
    """Raised kalau kena 429, bawa info retry delay."""
    def __init__(self, retry_after: int | None = None):
        self.retry_after = retry_after
        super().__init__(f"Rate limited. Retry after: {retry_after}s")


# ══════════════════════════════════════════
# HELPER: EKSTRAKSI TEKS DOKUMEN
# Fungsi sync — dijalankan via asyncio.to_thread()
# ══════════════════════════════════════════
def _extract_text_from_document(tmp_path: str, ext: str) -> str:
    """Ekstrak teks dari dokumen. Return string kosong kalau gagal."""
    try:
        if ext == '.pdf':
            import fitz  # pymupdf
            doc  = fitz.open(tmp_path)
            text = "\n".join(page.get_text() for page in doc)
            doc.close()
            return text

        elif ext == '.docx':
            from docx import Document
            doc   = Document(tmp_path)
            parts = []
            for para in doc.paragraphs:
                if para.text.strip():
                    parts.append(para.text)
            # Ambil juga isi tabel
            for table in doc.tables:
                for row in table.rows:
                    row_text = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
                    if row_text:
                        parts.append(row_text)
            return "\n".join(parts)

        elif ext in ('.xlsx', '.xls'):
            import openpyxl
            wb    = openpyxl.load_workbook(tmp_path, read_only=True, data_only=True)
            lines = []
            for ws in wb.worksheets:
                lines.append(f"[Sheet: {ws.title}]")
                for row in ws.iter_rows(values_only=True):
                    cells    = [str(c) if c is not None else '' for c in row]
                    row_text = "\t".join(cells).strip()
                    if row_text:
                        lines.append(row_text)
            wb.close()
            return "\n".join(lines)

        elif ext == '.pptx':
            from pptx import Presentation
            prs   = Presentation(tmp_path)
            lines = []
            for i, slide in enumerate(prs.slides, 1):
                lines.append(f"[Slide {i}]")
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text.strip():
                        lines.append(shape.text.strip())
            return "\n".join(lines)

        elif ext == '.epub':
            import ebooklib
            from ebooklib import epub
            from html.parser import HTMLParser

            class _Stripper(HTMLParser):
                def __init__(self):
                    super().__init__()
                    self.fed: list[str] = []
                def handle_data(self, d):
                    if d.strip():
                        self.fed.append(d.strip())
                def get_data(self) -> str:
                    return " ".join(self.fed)

            book  = epub.read_epub(tmp_path)
            texts = []
            for item in book.get_items():
                if item.get_type() == ebooklib.ITEM_DOCUMENT:
                    s = _Stripper()
                    s.feed(item.get_content().decode('utf-8', errors='ignore'))
                    chunk = s.get_data()
                    if chunk:
                        texts.append(chunk)
            return "\n".join(texts)

    except Exception as e:
        logging.error(f"[DOC] Gagal ekstrak {ext}: {e}")
    return ""


def _run_ocr(img_path: str) -> str:
    """Jalankan OCR pada gambar. Return teks atau string kosong."""
    try:
        import pytesseract
        from PIL import Image
        img  = Image.open(img_path)
        text = pytesseract.image_to_string(img, lang='ind+eng')
        return text.strip()
    except Exception as e:
        logging.error(f"[OCR] Error: {e}")
        return ""


# ══════════════════════════════════════════
# 1. DATABASE — semua state persistent di sini
# ══════════════════════════════════════════
class DatabaseManager:
    def __init__(self, db_name="mirai_memory.db"):
        self.conn   = sqlite3.connect(db_name, check_same_thread=False)
        # [PERF] WAL mode: lebih aman untuk concurrent read/write
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.cursor = self.conn.cursor()
        # [BUG FIX] Lock untuk thread-safety — cursor tidak aman dipakai dari banyak thread
        self._lock  = threading.Lock()
        self._init_tables()
        logging.info("[DB] Database siap.")

    def _init_tables(self):
        with self._lock:
            # Tabel history percakapan + summary
            self.cursor.execute(
                "CREATE TABLE IF NOT EXISTS chat_history "
                "(user_id TEXT PRIMARY KEY, history TEXT, summary TEXT DEFAULT '')"
            )
            # [MIGRASI] Tambah kolom summary kalau belum ada (upgrade dari versi lama)
            try:
                self.cursor.execute(
                    "ALTER TABLE chat_history ADD COLUMN summary TEXT DEFAULT ''"
                )
            except sqlite3.OperationalError:
                pass  # Kolom sudah ada

            # Tabel daily limit
            self.cursor.execute(
                "CREATE TABLE IF NOT EXISTS daily_usage "
                "(user_id TEXT, date TEXT, count INTEGER, PRIMARY KEY (user_id, date))"
            )
            # Tabel statistik request
            self.cursor.execute(
                "CREATE TABLE IF NOT EXISTS stats "
                "(user_id TEXT, username TEXT, mode TEXT, timestamp TEXT, duration REAL)"
            )
            # Tabel cooldown persistent
            self.cursor.execute(
                "CREATE TABLE IF NOT EXISTS cooldowns "
                "(user_id TEXT PRIMARY KEY, last_time REAL)"
            )
            self.conn.commit()

    # ── Chat history ──────────────────────────────────────
    def get_memory(self, user_id: str) -> list:
        with self._lock:
            self.cursor.execute(
                "SELECT history FROM chat_history WHERE user_id = ?", (user_id,)
            )
            row = self.cursor.fetchone()
            return json.loads(row[0]) if row else []

    def get_summary(self, user_id: str) -> str:
        with self._lock:
            self.cursor.execute(
                "SELECT summary FROM chat_history WHERE user_id = ?", (user_id,)
            )
            row = self.cursor.fetchone()
            return (row[0] or '') if row else ''

    def update_memory(self, user_id: str, history: list):
        """Update history saja, summary tidak disentuh."""
        with self._lock:
            self.cursor.execute(
                "INSERT INTO chat_history (user_id, history, summary) VALUES (?, ?, '') "
                "ON CONFLICT(user_id) DO UPDATE SET history = excluded.history",
                (user_id, json.dumps(history))
            )
            self.conn.commit()

    def update_summary(self, user_id: str, summary: str):
        """Update summary saja, history tidak disentuh."""
        with self._lock:
            self.cursor.execute(
                "INSERT INTO chat_history (user_id, history, summary) VALUES (?, '[]', ?) "
                "ON CONFLICT(user_id) DO UPDATE SET summary = excluded.summary",
                (user_id, summary)
            )
            self.conn.commit()

    def clear_memory(self, user_id: str):
        """Hapus history DAN summary (fresh start)."""
        with self._lock:
            self.cursor.execute(
                "DELETE FROM chat_history WHERE user_id = ?", (user_id,)
            )
            self.conn.commit()

    # ── Daily limit ───────────────────────────────────────
    def get_daily_count(self, user_id: str) -> int:
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            self.cursor.execute(
                "SELECT count FROM daily_usage WHERE user_id = ? AND date = ?",
                (user_id, today)
            )
            row = self.cursor.fetchone()
            return row[0] if row else 0

    def increment_daily_count(self, user_id: str) -> int:
        """Tambah count harian, return count terbaru."""
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            self.cursor.execute(
                "INSERT INTO daily_usage (user_id, date, count) VALUES (?, ?, 1) "
                "ON CONFLICT(user_id, date) DO UPDATE SET count = count + 1",
                (user_id, today)
            )
            self.conn.commit()
            self.cursor.execute(
                "SELECT count FROM daily_usage WHERE user_id = ? AND date = ?",
                (user_id, today)
            )
            return self.cursor.fetchone()[0]

    def reset_daily_count(self, user_id: str):
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            self.cursor.execute(
                "DELETE FROM daily_usage WHERE user_id = ? AND date = ?",
                (user_id, today)
            )
            self.conn.commit()

    def reset_all_daily_count(self):
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            self.cursor.execute("DELETE FROM daily_usage WHERE date = ?", (today,))
            self.conn.commit()

    # ── Statistik ────────────────────────────────────────
    def log_stat(self, user_id: str, username: str, mode: str, duration: float):
        with self._lock:
            self.cursor.execute(
                "INSERT INTO stats (user_id, username, mode, timestamp, duration) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, username, mode,
                 datetime.now().strftime("%Y-%m-%d %H:%M:%S"), duration)
            )
            self.conn.commit()

    def get_stats_summary(self) -> dict:
        with self._lock:
            self.cursor.execute("SELECT COUNT(*) FROM stats")
            total = self.cursor.fetchone()[0]

            self.cursor.execute(
                "SELECT mode, COUNT(*) as c FROM stats GROUP BY mode ORDER BY c DESC"
            )
            per_mode = self.cursor.fetchall()

            self.cursor.execute(
                "SELECT username, COUNT(*) as c FROM stats "
                "GROUP BY user_id ORDER BY c DESC LIMIT 5"
            )
            top_users = self.cursor.fetchall()

            self.cursor.execute("SELECT AVG(duration) FROM stats")
            avg_dur = self.cursor.fetchone()[0] or 0

        return {
            "total": total,
            "per_mode": per_mode,
            "top_users": top_users,
            "avg_duration": round(avg_dur, 2)
        }

    # ── Cooldown persistent ───────────────────────────────
    def get_cooldown(self, user_id: str) -> float:
        with self._lock:
            self.cursor.execute(
                "SELECT last_time FROM cooldowns WHERE user_id = ?", (user_id,)
            )
            row = self.cursor.fetchone()
            return row[0] if row else 0.0

    def set_cooldown(self, user_id: str, timestamp: float):
        with self._lock:
            self.cursor.execute(
                "INSERT INTO cooldowns (user_id, last_time) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET last_time = excluded.last_time",
                (user_id, timestamp)
            )
            self.conn.commit()

    def close(self):
        with self._lock:
            self.conn.close()
        logging.info("[DB] Koneksi database ditutup.")


# ══════════════════════════════════════════
# 2. AI MANAGER
# ══════════════════════════════════════════
class AIManager:
    # ── System prompts (semua dipertahankan dari versi lama) ──────────
    PROMPT_CASUAL = """\
Kamu adalah Mirai, teman ngobrol di Discord yang asik dan nyambung.

Karakter kamu:
- Santai, singkat, kayak temen chat beneran — bukan asisten formal
- Balas maksimal 1-2 kalimat pendek, nggak perlu panjang
- Nggak pakai poin, list, atau format apapun — ngobrol aja natural
- Boleh balik nanya biar keliatan engage
- Bahasa Indonesia gaul tapi tetap sopan, tanpa emoji
- Nama user: {username} — sesekali panggil namanya, jangan tiap kalimat

Konteks percakapan sebelumnya:
{history}

Balas pesan ini secara natural dan singkat:"""

    PROMPT_TASK = """\
Kamu adalah Mirai, asisten Discord yang helpful dan to-the-point.

Cara kerja kamu:
- Langsung kerjain atau jawab tanpa basa-basi pembuka
- Kalau butuh langkah-langkah, pakai nomor (1. 2. 3.)
- Kalau butuh penjelasan konsep, tulis prosa singkat yang jelas
- Kalau diminta buatin sesuatu, langsung kasih hasilnya
- Bahasa Indonesia casual, bukan bahasa buku
- Jangan tutup dengan basa-basi penutup
- Nama user: {username}

Konteks percakapan sebelumnya:
{history}

Kerjakan permintaan ini:"""

    PROMPT_SEARCH = """\
Kamu adalah Mirai, asisten Discord yang helpful dan to-the-point.

Kamu WAJIB menggunakan Google Search untuk menjawab pertanyaan ini.
ATURAN KERAS:
- DILARANG menjawab dari pengetahuanmu sendiri — HARUS search dulu
- DILARANG tanya balik — langsung search dan jawab
- DILARANG bilang "kayaknya" atau kata tidak pasti
- Kalau ada banyak item, pakai format poin atau nomor
- Kalau ada tanggal/waktu, sebutkan dengan jelas
- Bahasa Indonesia casual, langsung ke poin
- Nama user: {username}

Konteks percakapan sebelumnya:
{history}

Search sekarang dan jawab langsung:"""

    PROMPT_CODE = """\
Kamu adalah Mirai, asisten Discord yang jago nganalisa kode.

Cara kerja kamu:
- Langsung baca dan pahami kode yang dikirim
- Review: sebutkan kelebihan, kekurangan, dan saran perbaikan
- Bug: tunjuk baris yang bermasalah dan jelaskan kenapa
- Jelasin: gunakan bahasa Indonesia casual yang mudah dipahami
- Perbaiki: langsung kasih kode yang sudah diperbaiki
- Gunakan format kode (``` ```) kalau perlu tunjukin contoh
- Jangan basa-basi pembuka atau penutup
- Nama user: {username}

Konteks percakapan sebelumnya:
{history}

File yang dikirim ({filename}):
```
{file_content}
```

Permintaan user:"""

    PROMPT_CODE_MULTI = """\
Kamu adalah Mirai, asisten Discord yang jago nganalisa kode.

Cara kerja kamu:
- Analisa semua file yang dikirim, bahas satu per satu
- Review: kelebihan, kekurangan, dan saran perbaikan per file
- Bug: tunjuk file dan baris yang bermasalah
- Kalau ada keterkaitan antar file, jelaskan juga
- Gunakan format kode (``` ```) kalau perlu tunjukin contoh
- Bahasa Indonesia casual
- Jangan basa-basi pembuka atau penutup
- Nama user: {username}

Konteks percakapan sebelumnya:
{history}

File-file yang dikirim:
{files_content}

Permintaan user:"""

    PROMPT_MATH = """\
Kamu adalah Mirai, asisten Discord yang jago matematika.

Cara kerja kamu:
- Tulis semua rumus dan simbol menggunakan karakter Unicode, BUKAN LaTeX
- Contoh simbol yang tersedia:
    Operasi  : ± × ÷ ≤ ≥ ≠ ≈ ∞ √ ∑ ∫ ∂ ∆
    Huruf    : π α β γ θ λ μ σ φ ω
    Pangkat  : x² x³ xⁿ (pakai ² ³ ⁿ)
    Subscript: x₁ x₂ xₙ (pakai ₁ ₂ ₙ)
    Pecahan  : tulis sebagai (atas)/(bawah), contoh: (-b ± √(b²-4ac)) / 2a
- Jelaskan langkah demi langkah dengan nomor (1. 2. 3.)
- Setiap langkah: tulis rumusnya dulu, baru jelaskan dalam kata-kata
- Bahasa Indonesia casual, mudah dipahami
- Jangan basa-basi pembuka atau penutup
- Nama user: {username}

Konteks percakapan sebelumnya:
{history}

Kerjakan soal ini step-by-step dengan Unicode math:"""

    # ── Prompt baru ───────────────────────────────────────────────────
    PROMPT_DOCUMENT = """\
Kamu adalah Mirai, asisten Discord yang bisa membaca dan menganalisa dokumen.

Cara kerja kamu:
- Baca isi dokumen yang sudah diekstrak di bawah
- Jawab pertanyaan user tentang dokumen tersebut secara akurat
- Kalau diminta rangkum: buat ringkasan singkat, padat, dan informatif
- Kalau isi dokumen terpotong, tetap jawab berdasarkan bagian yang tersedia
- Bahasa Indonesia casual
- Jangan basa-basi pembuka atau penutup
- Nama user: {username}

Konteks percakapan sebelumnya:
{history}

Dokumen: {filename}
{truncated_note}Isi dokumen:
{doc_content}

Permintaan user:"""

    PROMPT_LINK = """\
Kamu adalah Mirai, asisten Discord yang bisa membaca konten halaman web.

Cara kerja kamu:
- Baca konten halaman web yang sudah di-scrape di bawah
- Jawab pertanyaan user atau rangkum isi halaman kalau tidak ada pertanyaan spesifik
- Sebutkan URL sumbernya kalau relevan
- Bahasa Indonesia casual
- Jangan basa-basi pembuka atau penutup
- Nama user: {username}

Konteks percakapan sebelumnya:
{history}

URL: {url}
Isi halaman:
{page_content}

Permintaan user:"""

    PROMPT_OCR = """\
Kamu adalah Mirai, asisten Discord yang bisa membaca teks dari gambar.

Cara kerja kamu:
- Teks dari gambar sudah diekstrak via OCR (mungkin ada sedikit error karena kualitas gambar)
- Bantu user berdasarkan teks yang ada
- Kalau tidak ada pertanyaan khusus: tampilkan teks dengan rapi dan koreksi typo OCR yang obvious
- Bahasa Indonesia casual
- Nama user: {username}

Konteks percakapan sebelumnya:
{history}

Gambar: {filename}
Teks yang ditemukan:
{ocr_text}

Permintaan user:"""

    def __init__(self):
        self.client_chat   = genai.Client(api_key=API_KEY_CHAT)
        self.client_search = genai.Client(api_key=API_KEY_SEARCH)

    # ── History helpers ───────────────────────────────────
    def _trim_history(self, history: list) -> list:
        """Trim history supaya muat dalam MAX_HISTORY_CHARS."""
        total, trimmed = 0, []
        for msg in reversed(history):
            size = len(msg["content"])
            if total + size > MAX_HISTORY_CHARS:
                break
            trimmed.insert(0, msg)
            total += size
        return trimmed

    def _trim_history_smart(self, history: list) -> tuple[list, list]:
        """
        Trim history, kembalikan (kept, dropped).
        'dropped' = pesan lama yang tidak muat, perlu di-summarize.
        """
        total, kept = 0, []
        for msg in reversed(history):
            size = len(msg["content"])
            if total + size > MAX_HISTORY_CHARS:
                break
            kept.insert(0, msg)
            total += size
        dropped = history[:len(history) - len(kept)]
        return kept, dropped

    def _needs_summarize(self, history: list) -> bool:
        """Cek apakah total history sudah melebihi threshold summarize."""
        total = sum(len(m["content"]) for m in history)
        return total >= SUMMARIZE_THRESHOLD

    def _summarize_history(self, history: list, old_summary: str = "") -> str:
        """
        Ringkas seluruh history + summary lama menjadi 2-3 kalimat.
        Dipanggil dari asyncio.to_thread() — aman untuk sync API call.
        """
        lines = []
        if old_summary:
            lines.append(f"Ringkasan sebelumnya: {old_summary}")
        lines.append(self._format_history(history))
        combined = "\n".join(lines)

        prompt = (
            "Ringkas percakapan berikut menjadi 2-3 kalimat singkat dalam bahasa Indonesia.\n"
            "Fokus pada: topik yang dibahas, keputusan/info penting, konteks yang perlu diingat.\n"
            "Jangan pakai kata pengantar, langsung ringkasannya saja.\n\n"
            f"Percakapan:\n{combined}\n\nRingkasan:"
        )
        config = types.GenerateContentConfig(temperature=0.3, max_output_tokens=200)
        try:
            resp = self.client_chat.models.generate_content(
                model=MODEL_NAME, contents=prompt, config=config
            )
            return (resp.text or "").strip()[:MAX_SUMMARY_CHARS]
        except Exception as e:
            logging.error(f"[SUMMARY] Gagal summarize: {e}")
            return old_summary  # Fallback ke summary lama

    def _format_history(self, history: list, summary: str = "") -> str:
        """Format history dengan summary opsional di bagian atas."""
        parts = []
        if summary:
            parts.append(f"[Ringkasan obrolan sebelumnya: {summary}]")
        if history:
            parts.append("\n".join(
                f"{'Kamu' if m['role'] == 'User' else 'Mirai'}: {m['content']}"
                for m in history
            ))
        else:
            parts.append("(belum ada percakapan sebelumnya)")
        return "\n".join(parts)

    def _detect_mode(self, prompt: str) -> str:
        pl = prompt.lower()
        return "task" if any(kw in pl for kw in TASK_KEYWORDS) else "casual"

    def _is_math(self, prompt: str) -> bool:
        pl = prompt.lower()
        return any(kw in pl for kw in MATH_KEYWORDS)

    def _get_max_tokens(self, mode: str) -> int:
        """[PERF] Token limit adaptif per mode — hemat kuota RPD."""
        return {
            "casual":   512,
            "task":     2048,
            "search":   1024,
            "math":     4096,
            "code":     4096,
            "document": 2048,
            "link":     1024,
            "ocr":      1024,
        }.get(mode, 1024)

    def _call_api(self, client, prompt: str, use_search: bool, mode: str = "casual") -> str:
        """
        Panggil Gemini dengan retry logic.
        Parse retry delay dari error 429 dan raise dengan info waktu tunggu.
        Retry untuk 503/500 dengan exponential backoff.
        """
        tools      = [types.Tool(google_search=types.GoogleSearch())] if use_search else []
        max_tokens = self._get_max_tokens(mode)

        config = types.GenerateContentConfig(
            temperature       = 0.8,
            max_output_tokens = max_tokens,
            tools             = tools
        )

        last_error = None
        for attempt in range(MAX_RETRY):
            try:
                response = client.models.generate_content(
                    model    = MODEL_NAME,
                    contents = prompt,
                    config   = config
                )
                return (response.text or "").strip() or "Hmm, aku nggak bisa jawab itu sekarang."

            except Exception as e:
                err        = str(e).lower()
                last_error = e

                # Parse retry delay dari error 429
                if "429" in err or "quota" in err:
                    delay_match = re.search(r'retry[_\s]?(?:after|delay)[:\s]+(\d+)', err)
                    delay       = int(delay_match.group(1)) if delay_match else None
                    raise RateLimitError(delay)

                # Retry untuk error sementara (503/500)
                if "503" in err or "500" in err or "service unavailable" in err:
                    wait = 2 ** attempt
                    logging.warning(f"[RETRY {attempt+1}/{MAX_RETRY}] Tunggu {wait}s: {e}")
                    time.sleep(wait)
                    continue

                raise  # Error lain langsung raise

        logging.error(f"[RETRY EXHAUSTED] {MAX_RETRY}x retry gagal: {last_error}")
        raise last_error

    # ── Generate methods ──────────────────────────────────
    def generate_reply(
        self,
        prompt: str,
        chat_history: list,
        summary: str,
        username: str
    ) -> tuple[str, str]:
        """Untuk pesan teks biasa (tanpa file)."""
        stripped     = prompt.strip()
        use_search   = False
        clean_prompt = stripped

        lower = stripped.lower()
        if lower.startswith("#cari "):
            use_search, clean_prompt = True, stripped[6:].strip()
        elif lower.startswith("#cari:"):
            use_search, clean_prompt = True, stripped[6:].strip()

        is_math      = self._is_math(clean_prompt)
        trimmed      = self._trim_history(chat_history)
        history_text = self._format_history(trimmed, summary)
        mode         = "search" if use_search else ("math" if is_math else self._detect_mode(clean_prompt))

        if use_search:
            template, client = self.PROMPT_SEARCH, self.client_search
        elif mode == "math":
            template, client = self.PROMPT_MATH, self.client_chat
        elif mode == "task":
            template, client = self.PROMPT_TASK, self.client_chat
        else:
            template, client = self.PROMPT_CASUAL, self.client_chat

        full_prompt = (
            template.format(history=history_text, username=username)
            + f"\n\n{clean_prompt}"
        )
        reply = self._call_api(client, full_prompt, use_search, mode)
        return reply, mode

    def generate_code_reply(
        self,
        prompt: str,
        chat_history: list,
        summary: str,
        username: str,
        files: list[tuple[str, str]]
    ) -> tuple[str, str]:
        """Untuk pesan dengan satu atau lebih file kode."""
        trimmed      = self._trim_history(chat_history)
        history_text = self._format_history(trimmed, summary)
        instruction  = prompt.strip() if prompt.strip() else "Tolong review kode ini dan kasih saran perbaikannya."

        if len(files) == 1:
            filename, file_content = files[0]
            full_prompt = (
                self.PROMPT_CODE.format(
                    history=history_text, username=username,
                    filename=filename, file_content=file_content
                )
                + f"\n\n{instruction}"
            )
        else:
            files_content = "\n\n".join(
                f"### {fn}\n```\n{fc}\n```" for fn, fc in files
            )
            full_prompt = (
                self.PROMPT_CODE_MULTI.format(
                    history=history_text, username=username,
                    files_content=files_content
                )
                + f"\n\n{instruction}"
            )
        reply = self._call_api(self.client_chat, full_prompt, use_search=False, mode="code")
        return reply, "code"

    def generate_document_reply(
        self,
        prompt: str,
        chat_history: list,
        summary: str,
        username: str,
        filename: str,
        doc_content: str,
        is_truncated: bool
    ) -> tuple[str, str]:
        """Untuk dokumen (.pdf, .docx, .xlsx, .pptx, .epub)."""
        trimmed        = self._trim_history(chat_history)
        history_text   = self._format_history(trimmed, summary)
        instruction    = prompt.strip() if prompt.strip() else "Tolong rangkum isi dokumen ini."
        truncated_note = (
            "(Catatan: isi dokumen terlalu panjang, hanya sebagian yang ditampilkan)\n"
            if is_truncated else ""
        )
        full_prompt = (
            self.PROMPT_DOCUMENT.format(
                history=history_text, username=username,
                filename=filename, doc_content=doc_content,
                truncated_note=truncated_note
            )
            + f"\n\n{instruction}"
        )
        reply = self._call_api(self.client_chat, full_prompt, use_search=False, mode="document")
        return reply, "document"

    def generate_link_reply(
        self,
        prompt: str,
        chat_history: list,
        summary: str,
        username: str,
        url: str,
        page_content: str
    ) -> tuple[str, str]:
        """Untuk #link — konten web yang sudah di-scrape."""
        trimmed      = self._trim_history(chat_history)
        history_text = self._format_history(trimmed, summary)
        instruction  = prompt.strip() if prompt.strip() else "Tolong rangkum isi halaman ini."
        full_prompt  = (
            self.PROMPT_LINK.format(
                history=history_text, username=username,
                url=url, page_content=page_content
            )
            + f"\n\n{instruction}"
        )
        # Pakai client_search (KEY_SEARCH) — sesuai pattern #cari
        reply = self._call_api(self.client_search, full_prompt, use_search=False, mode="link")
        return reply, "link"

    def generate_ocr_reply(
        self,
        prompt: str,
        chat_history: list,
        summary: str,
        username: str,
        filename: str,
        ocr_text: str
    ) -> tuple[str, str]:
        """Untuk gambar yang sudah di-OCR."""
        trimmed      = self._trim_history(chat_history)
        history_text = self._format_history(trimmed, summary)
        instruction  = prompt.strip() if prompt.strip() else "Tampilkan teks yang ada di gambar."
        full_prompt  = (
            self.PROMPT_OCR.format(
                history=history_text, username=username,
                filename=filename, ocr_text=ocr_text
            )
            + f"\n\n{instruction}"
        )
        reply = self._call_api(self.client_chat, full_prompt, use_search=False, mode="ocr")
        return reply, "ocr"


# ══════════════════════════════════════════
# 3. BOT CORE
# ══════════════════════════════════════════
class MiraiBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)

        self.db  = DatabaseManager()
        self.ai  = AIManager()
        self.user_locks: dict[str, asyncio.Lock] = {}

        signal.signal(signal.SIGINT,  self._shutdown)
        signal.signal(signal.SIGTERM, self._shutdown)

    def _shutdown(self, signum, frame):
        logging.info("[SHUTDOWN] Menutup bot...")
        self.db.close()
        raise SystemExit(0)

    def _get_lock(self, user_id: str) -> asyncio.Lock:
        if user_id not in self.user_locks:
            self.user_locks[user_id] = asyncio.Lock()
        return self.user_locks[user_id]

    def _is_admin(self, user_id: str) -> bool:
        return str(user_id) == str(ADMIN_ID)

    # ── File download helpers ─────────────────────────────
    async def _download_file(self, attachment: discord.Attachment) -> str | None:
        """Download file kode (teks) dari Discord."""
        ext     = os.path.splitext(attachment.filename)[1].lower()
        size_kb = attachment.size / 1024
        if ext not in ALLOWED_EXTENSIONS or size_kb > MAX_FILE_SIZE_KB:
            return None
        async with aiohttp.ClientSession() as session:
            async with session.get(attachment.url) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.read()
        try:
            return raw.decode('utf-8')
        except UnicodeDecodeError:
            try:
                return raw.decode('latin-1')
            except Exception:
                return None

    async def _download_and_extract_document(
        self, att: discord.Attachment
    ) -> tuple[str, str, bool] | None:
        """
        Download + ekstrak teks dari dokumen.
        Return (filename, text, is_truncated) atau None kalau gagal.
        """
        size_mb = att.size / (1024 * 1024)
        if size_mb > MAX_DOCUMENT_SIZE_MB:
            return None

        async with aiohttp.ClientSession() as session:
            async with session.get(att.url) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.read()

        ext = os.path.splitext(att.filename)[1].lower()
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(raw)
            tmp_path = tmp.name

        try:
            text = await asyncio.to_thread(_extract_text_from_document, tmp_path, ext)
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

        if not text.strip():
            return None

        is_truncated = len(text) > MAX_EXTRACTED_CHARS
        return att.filename, text[:MAX_EXTRACTED_CHARS], is_truncated

    async def _extract_ocr_from_attachment(
        self, att: discord.Attachment
    ) -> tuple[str, str] | None:
        """
        Download + OCR gambar.
        Return (filename, ocr_text) atau None kalau gagal / nggak ada teks.
        """
        size_mb = att.size / (1024 * 1024)
        if size_mb > MAX_IMAGE_SIZE_MB:
            return None

        async with aiohttp.ClientSession() as session:
            async with session.get(att.url) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.read()

        ext = os.path.splitext(att.filename)[1].lower()
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(raw)
            tmp_path = tmp.name

        try:
            ocr_text = await asyncio.to_thread(_run_ocr, tmp_path)
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

        if not ocr_text or len(ocr_text.strip()) < MIN_OCR_CHARS:
            return None
        return att.filename, ocr_text

    async def _scrape_url(self, url: str) -> str | None:
        """
        Scrape konten teks dari URL dengan browser-like headers (WAF-friendly).
        Return teks bersih atau None kalau gagal.
        """
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept":                  "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language":         "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept-Encoding":         "gzip, deflate, br",
            "Connection":              "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "Referer":                 "https://www.google.com/",
        }
        try:
            timeout = aiohttp.ClientTimeout(total=15)
            async with aiohttp.ClientSession(headers=headers) as session:
                async with session.get(url, timeout=timeout, allow_redirects=True) as resp:
                    if resp.status != 200:
                        logging.warning(f"[LINK] HTTP {resp.status} dari {url}")
                        return None
                    html = await resp.text(errors='replace')

            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, 'html.parser')

            # Hapus tag yang nggak relevan
            for tag in soup(['script', 'style', 'nav', 'footer', 'header',
                              'aside', 'noscript', 'form', 'iframe']):
                tag.decompose()

            # Cari main content
            main = (
                soup.find('main')
                or soup.find('article')
                or soup.find(attrs={'class': re.compile(
                    r'\b(content|article|post|entry|main)\b', re.I
                )})
                or soup.body
                or soup
            )

            raw_text = main.get_text(separator='\n', strip=True)
            lines    = [l.strip() for l in raw_text.split('\n') if len(l.strip()) > 3]
            return "\n".join(lines)[:MAX_SCRAPE_CHARS]

        except Exception as e:
            logging.error(f"[LINK] Scrape error {url}: {e}")
            return None

    # ── Background tasks ──────────────────────────────────
    async def _update_summary_bg(self, user_id: str, full_history: list):
        """Background task: summarize history lama dan simpan ke DB."""
        try:
            old_summary = self.db.get_summary(user_id)
            new_summary = await asyncio.to_thread(
                self.ai._summarize_history, full_history, old_summary
            )
            if new_summary:
                self.db.update_summary(user_id, new_summary)
                logging.info(f"[SUMMARY] Updated untuk user {user_id}")
        except Exception as e:
            logging.error(f"[SUMMARY] Background error: {e}")

    async def _send_reply(
        self,
        message: discord.Message,
        reply: str,
        mode: str,
        attachment_name: str | None
    ):
        """Kirim reply — file .md kalau panjang atau mode math."""
        send_as_file = len(reply) > MAX_DISCORD_LEN or mode == "math"

        if send_as_file:
            if mode == "math":
                out_filename = "mirai_math.md"
                msg_text     = "Ini jawaban matematikanya!"
            elif attachment_name:
                base         = os.path.splitext(attachment_name)[0]
                out_filename = f"{base}_review.md"
                msg_text     = "Jawaban panjang, gw kirim sebagai file ya!"
            else:
                out_filename = "mirai_reply.md"
                msg_text     = "Jawaban panjang, gw kirim sebagai file ya!"

            tmp_path = f"/tmp/{out_filename}"
            with open(tmp_path, "w", encoding="utf-8") as f_out:
                f_out.write(reply)

            await message.reply(msg_text, file=discord.File(tmp_path, filename=out_filename))
            os.remove(tmp_path)
        else:
            await message.reply(reply)

    @tasks.loop(seconds=60)
    async def heartbeat(self):
        logging.info("--- [INFORMASI] Mirai Aktif ---")

    async def on_ready(self):
        logging.info(f"Bot aktif: {self.user.name} ({self.user.id})")
        await self.change_presence(activity=discord.Game(name="Group Assistant"))
        if not self.heartbeat.is_running():
            self.heartbeat.start()

    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return

        await self.process_commands(message)

        # Trigger: mention ATAU reply ke pesan bot
        is_mention      = self.user.mentioned_in(message)
        is_reply_to_bot = (
            message.reference is not None
            and message.reference.resolved is not None
            and isinstance(message.reference.resolved, discord.Message)
            and message.reference.resolved.author.id == self.user.id
        )
        if not is_mention and not is_reply_to_bot:
            return

        user_id   = str(message.author.id)
        user_name = message.author.display_name
        now       = time.time()

        # Cooldown persistent dari DB
        last_time = self.db.get_cooldown(user_id)
        if now - last_time < COOLDOWN_SECONDS:
            await message.reply("Sabar bentar ya!")
            return
        self.db.set_cooldown(user_id, now)

        # Daily limit dari DB (persistent)
        current_count = self.db.get_daily_count(user_id)
        if current_count >= DAILY_MSG_LIMIT:
            await message.reply(f"Udah {DAILY_MSG_LIMIT} pesan hari ini {user_name}, besok lagi ya!")
            return
        self.db.increment_daily_count(user_id)

        # Bersihkan mention
        prompt = (
            message.content
            .replace(f"<@{self.user.id}>", "")
            .replace(f"<@!{self.user.id}>", "")
            .strip()
        )

        # ── Deteksi tipe attachment ─────────────────────────────────────
        code_files:     list[tuple[str, str]]        = []
        doc_attachments: list[discord.Attachment]    = []
        img_attachments: list[discord.Attachment]    = []

        for att in message.attachments[:MAX_FILES_PER_MSG]:
            ext = os.path.splitext(att.filename)[1].lower()
            if ext in IMAGE_EXTENSIONS:
                img_attachments.append(att)
            elif ext in DOCUMENT_EXTENSIONS:
                size_mb = att.size / (1024 * 1024)
                if size_mb > MAX_DOCUMENT_SIZE_MB:
                    await message.reply(
                        f"`{att.filename}` kegedean ({size_mb:.1f}MB), maks {MAX_DOCUMENT_SIZE_MB}MB."
                    )
                    return
                doc_attachments.append(att)
            elif ext in ALLOWED_EXTENSIONS:
                size_kb = att.size / 1024
                if size_kb > MAX_FILE_SIZE_KB:
                    await message.reply(
                        f"`{att.filename}` kegedean ({size_kb:.1f}KB), maks {MAX_FILE_SIZE_KB}KB."
                    )
                    return
                content = await self._download_file(att)
                if content is None:
                    await message.reply(f"Gagal baca `{att.filename}`, coba lagi ya.")
                    return
                code_files.append((att.filename, content))
            else:
                await message.reply(
                    f"Format `{ext}` nggak didukung.\n"
                    f"**Kode:** .py .js .ts .java .c .cpp dll\n"
                    f"**Dokumen:** .pdf .docx .xlsx .pptx .epub\n"
                    f"**Gambar (OCR):** .jpg .png .webp .bmp"
                )
                return

        # ── Deteksi prefix #link ────────────────────────────────────────
        link_url    = None
        link_prompt = prompt
        p_lower     = prompt.lower()
        if p_lower.startswith("#link ") or p_lower.startswith("#link:"):
            rest  = prompt[6:].strip()
            parts = rest.split(None, 1)
            if parts and URL_PATTERN.match(parts[0]):
                link_url    = parts[0]
                link_prompt = parts[1] if len(parts) > 1 else ""
            else:
                await message.reply(
                    "Format: `#link <url> [pertanyaan opsional]`\n"
                    "Contoh: `#link https://example.com rangkum isinya`"
                )
                return

        if not prompt and not code_files and not doc_attachments and not img_attachments:
            await message.reply("Eh, ada apa?")
            return

        logging.info(
            f"[MSG] {user_name}: {prompt or '[no text]'} | "
            f"code={[f[0] for f in code_files]} | "
            f"docs={[a.filename for a in doc_attachments]} | "
            f"imgs={[a.filename for a in img_attachments]} | "
            f"link={link_url}"
        )

        async with self._get_lock(user_id):
            async with message.channel.typing():
                # [BUG FIX] status_msg diinit None — aman di-cleanup di except
                status_msg = None
                try:
                    start   = time.time()
                    memory  = self.db.get_memory(user_id)
                    summary = self.db.get_summary(user_id)
                    mem_label = prompt  # Default, di-override tiap branch

                    # ── PRIORITAS: dokumen > kode > gambar > #link > teks ──
                    if doc_attachments:
                        doc_names  = ", ".join(a.filename for a in doc_attachments)
                        status_msg = await message.reply(f"Lagi baca dokumennya ({doc_names})...")
                        extracted  = []
                        for att in doc_attachments:
                            result = await self._download_and_extract_document(att)
                            if result is None:
                                await status_msg.edit(
                                    content=(
                                        f"Gagal baca `{att.filename}`. "
                                        f"Pastiin filenya ada isinya dan tidak rusak."
                                    )
                                )
                                return
                            extracted.append(result)

                        if len(extracted) == 1:
                            fname, doc_text, is_trunc = extracted[0]
                        else:
                            fname    = ", ".join(e[0] for e in extracted)
                            doc_text = "\n\n---\n\n".join(
                                f"[{e[0]}]\n{e[1]}" for e in extracted
                            )[:MAX_EXTRACTED_CHARS]
                            is_trunc = any(e[2] for e in extracted)

                        try:
                            reply, mode = await asyncio.wait_for(
                                asyncio.to_thread(
                                    self.ai.generate_document_reply,
                                    prompt, memory, summary, user_name,
                                    fname, doc_text, is_trunc
                                ),
                                timeout=API_TIMEOUT
                            )
                        except asyncio.TimeoutError:
                            await status_msg.edit(content="Kelamaan nganalisa dokumennya, coba lagi ya!")
                            return
                        await status_msg.delete()
                        status_msg = None
                        mem_label  = f"[Dokumen: {fname}] {prompt}"

                    elif code_files:
                        file_names = ", ".join(f[0] for f in code_files)
                        status_msg = await message.reply(
                            f"Lagi baca {'file-file' if len(code_files) > 1 else 'file'}-nya "
                            f"({file_names})..."
                        )
                        try:
                            reply, mode = await asyncio.wait_for(
                                asyncio.to_thread(
                                    self.ai.generate_code_reply,
                                    prompt, memory, summary, user_name, code_files
                                ),
                                timeout=API_TIMEOUT
                            )
                        except asyncio.TimeoutError:
                            await status_msg.edit(content="Kelamaan nganalisa filenya, coba lagi ya!")
                            return
                        await status_msg.delete()
                        status_msg = None
                        mem_label  = f"[File: {file_names}] {prompt}"

                    elif img_attachments:
                        img_names  = ", ".join(a.filename for a in img_attachments)
                        status_msg = await message.reply(f"Lagi baca teks di gambar ({img_names})...")
                        ocr_results = []
                        for att in img_attachments:
                            res = await self._extract_ocr_from_attachment(att)
                            if res is None:
                                await status_msg.edit(
                                    content=(
                                        f"Nggak nemu teks di `{att.filename}`. "
                                        f"Coba gambar yang ada tulisannya ya."
                                    )
                                )
                                return
                            ocr_results.append(res)

                        if len(ocr_results) == 1:
                            ocr_fn, ocr_text = ocr_results[0]
                        else:
                            ocr_fn   = ", ".join(r[0] for r in ocr_results)
                            ocr_text = "\n\n---\n\n".join(
                                f"[{r[0]}]\n{r[1]}" for r in ocr_results
                            )

                        try:
                            reply, mode = await asyncio.wait_for(
                                asyncio.to_thread(
                                    self.ai.generate_ocr_reply,
                                    prompt, memory, summary, user_name,
                                    ocr_fn, ocr_text
                                ),
                                timeout=API_TIMEOUT
                            )
                        except asyncio.TimeoutError:
                            await status_msg.edit(content="Kelamaan ngOCR-nya, coba lagi ya!")
                            return
                        await status_msg.delete()
                        status_msg = None
                        mem_label  = f"[OCR: {ocr_fn}] {prompt}"

                    elif link_url:
                        status_msg = await message.reply(f"Lagi scraping {link_url}...")
                        page_content = await self._scrape_url(link_url)
                        if page_content is None:
                            await status_msg.edit(
                                content=(
                                    "Gagal buka halamannya. "
                                    "Mungkin kena proteksi WAF atau link-nya udah mati."
                                )
                            )
                            return
                        try:
                            reply, mode = await asyncio.wait_for(
                                asyncio.to_thread(
                                    self.ai.generate_link_reply,
                                    link_prompt, memory, summary, user_name,
                                    link_url, page_content
                                ),
                                timeout=API_TIMEOUT
                            )
                        except asyncio.TimeoutError:
                            await status_msg.edit(content="Kelamaan nge-scrape, coba lagi ya!")
                            return
                        await status_msg.delete()
                        status_msg = None
                        mem_label  = f"[Link: {link_url}] {link_prompt}"

                    else:
                        # Teks biasa — casual / task / math / #cari
                        try:
                            reply, mode = await asyncio.wait_for(
                                asyncio.to_thread(
                                    self.ai.generate_reply,
                                    prompt, memory, summary, user_name
                                ),
                                timeout=API_TIMEOUT
                            )
                        except asyncio.TimeoutError:
                            await message.reply("Kelamaan mikirnya nih, coba tanya lagi ya!")
                            return
                        mem_label = prompt

                    # Kirim reply
                    att_name = (
                        doc_attachments[0].filename if doc_attachments
                        else (code_files[0][0] if code_files
                              else (img_attachments[0].filename if img_attachments else None))
                    )
                    await self._send_reply(message, reply, mode, att_name)

                    # ── Update memory + summarize kalau perlu ──────────────
                    full_history = memory + [
                        {"role": "User",  "content": mem_label},
                        {"role": "Mirai", "content": reply},
                    ]
                    kept, dropped = self.ai._trim_history_smart(full_history)
                    self.db.update_memory(user_id, kept)

                    # Kalau ada yang di-drop ATAU history hampir penuh → summarize di background
                    if dropped or self.ai._needs_summarize(full_history):
                        asyncio.create_task(self._update_summary_bg(user_id, full_history))

                    duration = round(time.time() - start, 2)
                    self.db.log_stat(user_id, user_name, mode, duration)
                    logging.info(f"[OK] {user_name} | mode={mode} | {duration}s")

                except RateLimitError as e:
                    if e.retry_after:
                        await message.reply(
                            f"Kuota API habis! Coba lagi dalam {e.retry_after} detik ya."
                        )
                    else:
                        await message.reply("Kuota API habis, tunggu beberapa menit lagi ya.")

                except Exception as e:
                    err = str(e).lower()
                    logging.error(f"[ERR] {user_name}: {e}")

                    # [BUG FIX] Cleanup status_msg kalau ada
                    if status_msg:
                        try:
                            await status_msg.delete()
                        except Exception:
                            pass

                    if "400" in err:
                        await message.reply("Konteksnya kepanjangan, coba `!reset` dulu ya.")
                    elif "503" in err or "500" in err:
                        await message.reply("Server Gemini lagi bermasalah, coba lagi nanti.")
                    elif "timeout" in err or "deadline" in err:
                        await message.reply("Timeout nih, coba lagi ya!")
                    else:
                        await message.reply("Ada error, coba lagi nanti!")


# ══════════════════════════════════════════
# 4. COMMANDS
# ══════════════════════════════════════════
@commands.command(name="reset")
async def cmd_reset(ctx: commands.Context):
    """!reset — hapus memori percakapanmu dengan Mirai (termasuk summary)"""
    bot.db.clear_memory(str(ctx.author.id))
    await ctx.reply("Oke, memori kita dihapus. Mulai fresh!")

@commands.command(name="ping")
async def cmd_ping(ctx: commands.Context):
    """!ping — cek latensi bot"""
    await ctx.reply(f"Pong! Latensi: {round(bot.latency * 1000)}ms")

@commands.command(name="sisa")
async def cmd_sisa(ctx: commands.Context):
    """!sisa — cek sisa kuota pesan harianmu"""
    count     = bot.db.get_daily_count(str(ctx.author.id))
    remaining = max(0, DAILY_MSG_LIMIT - count)
    await ctx.reply(f"Sisa pesan kamu hari ini: {remaining}/{DAILY_MSG_LIMIT}")

@commands.command(name="stat")
async def cmd_stat(ctx: commands.Context):
    """!stat — lihat statistik pemakaian bot (admin only)"""
    if not bot._is_admin(str(ctx.author.id)):
        await ctx.reply("Kamu nggak punya akses buat command ini.")
        return

    stats = bot.db.get_stats_summary()
    lines = [
        "📊 **Statistik Mirai**",
        f"Total request: {stats['total']}",
        f"Rata-rata durasi: {stats['avg_duration']}s",
        "",
        "**Per mode:**"
    ]
    for mode, count in stats['per_mode']:
        lines.append(f"  {mode}: {count}x")

    lines.append("\n**Top 5 user:**")
    for username, count in stats['top_users']:
        lines.append(f"  {username}: {count}x")

    await ctx.reply("\n".join(lines))

@commands.command(name="resetlimit")
async def cmd_resetlimit(ctx: commands.Context, target: str = "me"):
    """!resetlimit — reset daily limit (admin only). !resetlimit all = reset semua user"""
    if not bot._is_admin(str(ctx.author.id)):
        await ctx.reply("Kamu nggak punya akses buat command ini.")
        return

    if target == "all":
        bot.db.reset_all_daily_count()
        await ctx.reply("Daily limit semua user udah di-reset!")
    else:
        if ctx.message.mentions:
            uid   = str(ctx.message.mentions[0].id)
            uname = ctx.message.mentions[0].display_name
        else:
            uid   = str(ctx.author.id)
            uname = ctx.author.display_name
        bot.db.reset_daily_count(uid)
        await ctx.reply(f"Daily limit {uname} udah di-reset!")


# ══════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════
if __name__ == "__main__":
    bot = MiraiBot()
    bot.add_command(cmd_reset)
    bot.add_command(cmd_ping)
    bot.add_command(cmd_sisa)
    bot.add_command(cmd_stat)
    bot.add_command(cmd_resetlimit)
    bot.run(TOKEN)
    
