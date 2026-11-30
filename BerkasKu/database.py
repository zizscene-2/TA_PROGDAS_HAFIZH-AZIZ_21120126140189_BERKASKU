import os
import sqlite3

DB_NAME = os.path.join(os.path.dirname(__file__), 'berkasku.db')

# Daftar Mata Kuliah Default beserta Ikon (Lucide Icons) & Warna Khas
DEFAULT_SUBJECTS = [
    {"name": "Fisika Dasar", "code": "FIS101", "icon": "atom", "color": "#2563EB", "bg": "#EFF6FF"},
    {"name": "Kimia Dasar", "code": "KIM102", "icon": "flask-conical", "color": "#059669", "bg": "#ECFDF5"},
    {"name": "Rangkaian Listrik", "code": "ELK201", "icon": "cpu", "color": "#D97706", "bg": "#FFFBEB"},
    {"name": "Pemrograman Dasar", "code": "INF105", "icon": "terminal", "color": "#7C3AED", "bg": "#F5F3FF"},
    {"name": "Teknologi Informasi", "code": "TIF101", "icon": "globe", "color": "#0891B2", "bg": "#ECFEFF"},
    {"name": "Kalkulus & Aljabar", "code": "MAT103", "icon": "sigma", "color": "#E11D48", "bg": "#FFF1F2"},
]

def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    
    # Tabel Mata Kuliah
    c.execute('''
        CREATE TABLE IF NOT EXISTS subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            code TEXT,
            icon TEXT DEFAULT 'folder',
            color TEXT DEFAULT '#13312E',
            bg TEXT DEFAULT '#F0FDF4'
        )
    ''')
    
    # Tabel Dokumen Utama (Master File)
    c.execute('''
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            subject_id INTEGER,
            category TEXT NOT NULL,          -- Materi, Tugas, Laporan Praktikum, Silabus
            semester TEXT DEFAULT 'Semester 1',
            status TEXT DEFAULT 'Lengkap',   -- Lengkap, Perlu Dilengkapi
            deadline TEXT,
            is_favorite INTEGER DEFAULT 0,
            is_trashed INTEGER DEFAULT 0,
            updated_at TEXT,
            FOREIGN KEY (subject_id) REFERENCES subjects (id)
        )
    ''')
    
    # Tabel Riwayat Revisi (Version Stacking)
    c.execute('''
        CREATE TABLE IF NOT EXISTS versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL,
            version_label TEXT NOT NULL,
            filename TEXT NOT NULL,
            original_name TEXT NOT NULL,
            file_ext TEXT NOT NULL,
            file_size TEXT NOT NULL,
            notes TEXT,
            uploaded_at TEXT,
            FOREIGN KEY (document_id) REFERENCES documents (id)
        )
    ''')
    
    # Masukkan mata kuliah default jika kosong
    for sub in DEFAULT_SUBJECTS:
        c.execute('''
            INSERT OR IGNORE INTO subjects (name, code, icon, color, bg)
            VALUES (?, ?, ?, ?, ?)
        ''', (sub['name'], sub['code'], sub['icon'], sub['color'], sub['bg']))
        
    conn.commit()
    conn.close()

def format_size(bytes_size):
    for unit in ['B', 'KB', 'MB', 'GB']:
        if bytes_size < 1024:
            return f"{bytes_size:.1f} {unit}"
        bytes_size /= 1024
    return f"{bytes_size:.1f} TB"

def auto_detect_metadata(filename):
    """Deteksi otomatis kategori berdasarkan nama file."""
    lower = filename.lower()
    if any(k in lower for k in ['tugas', 'assignment', 'latihan', 'quiz']):
        return 'Tugas', 'Perlu Dilengkapi'
    elif any(k in lower for k in ['laporan', 'praktikum', 'modul_lab']):
        return 'Laporan Praktikum', 'Lengkap'
    elif any(k in lower for k in ['silabus', 'rps', 'kontrak']):
        return 'Silabus', 'Lengkap'
    return 'Materi', 'Lengkap'

