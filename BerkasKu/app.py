import os
import uuid
import io
import zipfile
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, send_from_directory, send_file, jsonify, abort
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(__file__), 'uploads')
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # Maksimal 50MB per file

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

from database import get_db, init_db, format_size, auto_detect_metadata

@app.route('/')
def index():
    conn = get_db()
    
    # Filter dari Query Parameters (Search Chips)
    nav = request.args.get('nav', 'all')             # all, favorites, incomplete, trash
    q = request.args.get('q', '').strip()
    subject_filter = request.args.get('subject', '')
    category_filter = request.args.get('category', '')
    ext_filter = request.args.get('ext', '')
    
    # Ambil daftar mata kuliah beserta jumlah dokumen aktifnya
    subjects = conn.execute('''
        SELECT s.*, COUNT(d.id) as doc_count
        FROM subjects s
        LEFT JOIN documents d ON s.id = d.subject_id AND d.is_trashed = 0
        GROUP BY s.id
        ORDER BY s.id ASC
    ''').fetchall()
    
    # Statistik Kartu Ringkasan
    stats = {
        'total': conn.execute('SELECT COUNT(*) FROM documents WHERE is_trashed = 0').fetchone()[0],
        'complete': conn.execute("SELECT COUNT(*) FROM documents WHERE is_trashed = 0 AND status = 'Lengkap'").fetchone()[0],
        'incomplete': conn.execute("SELECT COUNT(*) FROM documents WHERE is_trashed = 0 AND status = 'Perlu Dilengkapi'").fetchone()[0],
        'trash': conn.execute("SELECT COUNT(*) FROM documents WHERE is_trashed = 1").fetchone()[0]
    }
    
    # Query Utama Dokumen + Versi Terbaru
    query = '''
        SELECT d.*, s.name as subject_name, s.code as subject_code, s.icon as subject_icon, 
               s.color as subject_color, s.bg as subject_bg,
               v.filename, v.original_name, v.file_ext, v.file_size, v.version_label,
               (SELECT COUNT(*) FROM versions WHERE document_id = d.id) as version_count
        FROM documents d
        LEFT JOIN subjects s ON d.subject_id = s.id
        LEFT JOIN versions v ON v.id = (
            SELECT id FROM versions WHERE document_id = d.id ORDER BY id DESC LIMIT 1
        )
        WHERE 1=1
    '''
    params = []
    
    if nav == 'trash':
        query += ' AND d.is_trashed = 1'
    else:
        query += ' AND d.is_trashed = 0'
        if nav == 'favorites':
            query += ' AND d.is_favorite = 1'
        elif nav == 'incomplete':
            query += " AND d.status = 'Perlu Dilengkapi'"
            
    if q:
        query += ' AND (d.title LIKE ? OR s.name LIKE ? OR v.original_name LIKE ?)'
        params.extend([f'%{q}%', f'%{q}%', f'%{q}%'])
        
    if subject_filter:
        query += ' AND d.subject_id = ?'
        params.append(subject_filter)
        
    if category_filter:
        query += ' AND d.category = ?'
        params.append(category_filter)
        
    if ext_filter:
        query += ' AND v.file_ext = ?'
        params.append(ext_filter.lower())
        
    query += ' ORDER BY d.updated_at DESC'
    documents = conn.execute(query, params).fetchall()
    
    # Akses Cepat (4 dokumen terakhir diubah)
    quick_access = conn.execute('''
        SELECT d.*, s.name as subject_name, s.icon as subject_icon, s.color as subject_color,
               v.file_ext, v.file_size, v.filename
        FROM documents d
        LEFT JOIN subjects s ON d.subject_id = s.id
        LEFT JOIN versions v ON v.id = (
            SELECT id FROM versions WHERE document_id = d.id ORDER BY id DESC LIMIT 1
        )
        WHERE d.is_trashed = 0
        ORDER BY d.updated_at DESC LIMIT 4
    ''').fetchall()
    
    active_subject = None
    if subject_filter:
        active_subject = conn.execute('SELECT * FROM subjects WHERE id = ?', (subject_filter,)).fetchone()
        
    conn.close()
    return render_template(
        'index.html',
        subjects=subjects,
        documents=documents,
        quick_access=quick_access,
        stats=stats,
        nav=nav,
        q=q,
        subject_filter=subject_filter,
        category_filter=category_filter,
        ext_filter=ext_filter,
        active_subject=active_subject
    )

@app.route('/upload', methods=['POST'])
def upload_file():
    file = request.files.get('file')
    if not file or file.filename == '':
        return redirect(url_for('index'))
        
    original_name = file.filename
    ext = os.path.splitext(original_name)[1].lower().replace('.', '') or 'file'
    timestamp = uuid.uuid4().hex
    safe_name = f"{timestamp}_{secure_filename(original_name)}"
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], safe_name)
    if not secure_filename(original_name):
        abort(400)
    file.save(filepath)
    
    file_size = format_size(os.path.getsize(filepath))
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    
    auto_cat, auto_stat = auto_detect_metadata(original_name)
    title = request.form.get('title', '').strip() or os.path.splitext(original_name)[0]
    subject_id = request.form.get('subject_id')
    category = request.form.get('category') or auto_cat
    semester = request.form.get('semester') or 'Semester 1'
    status = request.form.get('status') or auto_stat
    deadline = request.form.get('deadline') or ''
    notes = request.form.get('notes') or 'Unggahan awal'
    existing_doc_id = request.form.get('existing_doc_id')
    
    conn = get_db()
    c = conn.cursor()
    
    if existing_doc_id:
        # Tambah sebagai revisi baru (Version Stacking)
        doc = c.execute('SELECT * FROM documents WHERE id=? AND is_trashed=0', (existing_doc_id,)).fetchone()
        if not doc:
            conn.close()
            os.remove(filepath)
            abort(404)
        status = request.form.get('status') or doc['status']
        ver_count = c.execute('SELECT COUNT(*) FROM versions WHERE document_id = ?', (existing_doc_id,)).fetchone()[0]
        ver_label = f"v{ver_count + 1}"
        c.execute('UPDATE documents SET updated_at = ?, status = ? WHERE id = ?', (now_str, status, existing_doc_id))
        doc_id = existing_doc_id
    else:
        # Buat entri dokumen baru
        ver_label = "v1"
        c.execute('''
            INSERT INTO documents (title, subject_id, category, semester, status, deadline, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (title, subject_id, category, semester, status, deadline, now_str))
        doc_id = c.lastrowid
        
    c.execute('''
        INSERT INTO versions (document_id, version_label, filename, original_name, file_ext, file_size, notes, uploaded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (doc_id, ver_label, safe_name, original_name, ext, file_size, notes, now_str))
    
    conn.commit()
    conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route('/add_subject', methods=['POST'])
def add_subject():
    name = request.form.get('name', '').strip()
    code = request.form.get('code', '').strip().upper()
    icon = request.form.get('icon', 'book-open')
    color = request.form.get('color', '#13312E')
    
    if name:
        conn = get_db()
        conn.execute(
            'INSERT OR IGNORE INTO subjects (name, code, icon, color, bg) VALUES (?, ?, ?, ?, ?)',
            (name, code, icon, color, '#F1F5F9')
        )
        conn.commit()
        conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route('/api/versions/<int:doc_id>')
def get_versions(doc_id):
    conn = get_db()
    doc = conn.execute('''
        SELECT d.*, s.name as subject_name 
        FROM documents d LEFT JOIN subjects s ON d.subject_id = s.id 
        WHERE d.id = ?
    ''', (doc_id,)).fetchone()
    versions = conn.execute('SELECT * FROM versions WHERE document_id = ? ORDER BY id DESC', (doc_id,)).fetchall()
    conn.close()
    return jsonify({
        'document': dict(doc) if doc else {},
        'versions': [dict(v) for v in versions]
    })

@app.route('/toggle_favorite/<int:doc_id>')
def toggle_favorite(doc_id):
    conn = get_db()
    conn.execute('UPDATE documents SET is_favorite = 1 - is_favorite WHERE id = ?', (doc_id,))
    conn.commit()
    conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route('/toggle_status/<int:doc_id>')
def toggle_status(doc_id):
    conn = get_db()
    doc = conn.execute('SELECT status FROM documents WHERE id = ?', (doc_id,)).fetchone()
    if doc:
        new_status = 'Lengkap' if doc['status'] == 'Perlu Dilengkapi' else 'Perlu Dilengkapi'
        conn.execute('UPDATE documents SET status = ? WHERE id = ?', (new_status, doc_id))
        conn.commit()
    conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route('/trash/<int:doc_id>')
def move_to_trash(doc_id):
    conn = get_db()
    conn.execute('UPDATE documents SET is_trashed = 1 WHERE id = ?', (doc_id,))
    conn.commit()
    conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route('/restore/<int:doc_id>')
def restore_from_trash(doc_id):
    conn = get_db()
    conn.execute('UPDATE documents SET is_trashed = 0 WHERE id = ?', (doc_id,))
    conn.commit()
    conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route('/delete_permanent/<int:doc_id>')
def delete_permanent(doc_id):
    conn = get_db()
    versions = conn.execute('SELECT filename FROM versions WHERE document_id = ?', (doc_id,)).fetchall()
    for v in versions:
        path = os.path.join(app.config['UPLOAD_FOLDER'], v['filename'])
        if os.path.exists(path):
            os.remove(path)
    conn.execute('DELETE FROM versions WHERE document_id = ?', (doc_id,))
    conn.execute('DELETE FROM documents WHERE id = ?', (doc_id,))
    conn.commit()
    conn.close()
    return redirect(request.referrer or url_for('index'))

@app.route('/files/<filename>')
def serve_file(filename):
    as_attachment = request.args.get('download') == '1' or filename.rsplit('.', 1)[-1].lower() not in {'pdf', 'png', 'jpg', 'jpeg', 'gif', 'webp'}
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename, as_attachment=as_attachment)

@app.route('/exam_bundle/<int:subject_id>')
def download_exam_bundle(subject_id):
    """Fitur Mode Paket Ujian: Menggabungkan seluruh file mata kuliah menjadi 1 ZIP."""
    conn = get_db()
    subject = conn.execute('SELECT * FROM subjects WHERE id = ?', (subject_id,)).fetchone()
    if not subject:
        conn.close()
        abort(404)
    rows = conn.execute('''
        SELECT d.title, d.category, v.filename, v.original_name
        FROM documents d
        JOIN versions v ON v.id = (SELECT id FROM versions WHERE document_id = d.id ORDER BY id DESC LIMIT 1)
        WHERE d.subject_id = ? AND d.is_trashed = 0
    ''', (subject_id,)).fetchall()
    conn.close()
    
    memory_file = io.BytesIO()
    with zipfile.ZipFile(memory_file, 'w', zipfile.ZIP_DEFLATED) as zf:
        for r in rows:
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], r['filename'])
            if os.path.exists(file_path):
                arcname = f"{secure_filename(r['category'])}/{r['filename']}"
                zf.write(file_path, arcname)
    memory_file.seek(0)
    bundle_name = f"Paket_Ujian_{subject['name'].replace(' ', '_')}.zip"
    return send_file(memory_file, download_name=bundle_name, as_attachment=True)

if __name__ == '__main__':
    init_db()
    app.run(port=8000)

