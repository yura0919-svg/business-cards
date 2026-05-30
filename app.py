import argparse
import datetime
import io
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from flask import (
    Flask, Response, abort, jsonify, redirect, render_template,
    request, send_file, url_for,
)
from PIL import Image, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

import db
import ocr

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / 'data'
INBOX_DIR = DATA_DIR / 'inbox'
PROCESSED_DIR = DATA_DIR / 'processed'
TRASH_DIR = DATA_DIR / '.trash'
CACHE_DIR = DATA_DIR / '.image_cache'
CONFIG_PATH = BASE_DIR / 'config.json'

IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.heic', '.heif', '.webp'}
CATEGORIES = ['個人', 'webdesign', '物販', 'その他']

for d in (INBOX_DIR, PROCESSED_DIR, TRASH_DIR, CACHE_DIR):
    d.mkdir(parents=True, exist_ok=True)

app = Flask(__name__, template_folder=str(BASE_DIR / 'templates'),
            static_folder=str(BASE_DIR / 'static'))


def log(msg):
    print(f"[business-cards] {msg}", flush=True)


def load_config():
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    return {}


def save_config(data):
    CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def get_api_key():
    return os.environ.get('GEMINI_API_KEY') or load_config().get('gemini_api_key', '')


def get_model():
    return load_config().get('gemini_model', 'gemini-2.5-flash')


def get_default_category():
    return load_config().get('default_category', '個人')


def open_image_safe(path):
    img = Image.open(path)
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    if img.mode in ('RGBA', 'P', 'LA'):
        img = img.convert('RGB')
    return img


def make_thumbnail_bytes(path, size=400):
    img = open_image_safe(path)
    img.thumbnail((size, size))
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=85)
    buf.seek(0)
    return buf.read()


def cache_key(path, size):
    st = path.stat()
    safe = path.name.replace('/', '_')
    return f"{size}_{int(st.st_mtime)}_{safe}.jpg"


def get_thumbnail_response(image_path, size=400):
    if not image_path.exists():
        abort(404)
    cache_file = CACHE_DIR / cache_key(image_path, size)
    if not cache_file.exists():
        data = make_thumbnail_bytes(image_path, size=size)
        cache_file.write_bytes(data)
    return send_file(str(cache_file), mimetype='image/jpeg')


def serve_heic_as_jpeg(image_path):
    """Convert HEIC/HEIF to JPEG with on-disk cache, then return Flask response."""
    st = image_path.stat()
    cache_file = CACHE_DIR / f"full_{int(st.st_mtime)}_{image_path.name}.jpg"
    if not cache_file.exists():
        img = open_image_safe(image_path)
        img.save(cache_file, format='JPEG', quality=92)
    return send_file(str(cache_file), mimetype='image/jpeg')


def get_size_param(default=400, maximum=2000):
    """Read ?size=... with bounds. Returns default if invalid."""
    raw = request.args.get('size', default, type=int)
    if raw is None:
        return default
    return max(50, min(maximum, raw))


def is_image(name):
    return Path(name).suffix.lower() in IMAGE_EXTS


def safe_join(base, filename):
    """Resolve filename inside base. Returns None if escape attempt detected."""
    base = base.resolve()
    try:
        candidate = (base / filename).resolve()
    except (OSError, RuntimeError):
        return None
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate


def list_inbox_files():
    return sorted([p.name for p in INBOX_DIR.iterdir()
                   if p.is_file() and is_image(p.name)])


def unique_processed_name(original_name, target_dir=None):
    """Reserve a unique filename in target_dir for the given file."""
    target_dir = target_dir or PROCESSED_DIR
    if not (target_dir / original_name).exists():
        return original_name
    stem = Path(original_name).stem
    suf = Path(original_name).suffix
    base_ts = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    candidate = f"{stem}-{base_ts}{suf}"
    counter = 0
    while (target_dir / candidate).exists():
        counter += 1
        candidate = f"{stem}-{base_ts}-{counter}{suf}"
    return candidate


def cleanup_cache_thread():
    """Delete cache files older than 7 days."""
    while True:
        try:
            cutoff = time.time() - 7 * 86400
            for p in CACHE_DIR.iterdir():
                if p.is_file() and p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
        except Exception as e:
            log(f"cache cleanup error: {e}")
        time.sleep(24 * 3600)


# ---------- Routes ----------

@app.route('/')
def list_view():
    q = request.args.get('q', '').strip() or None
    category = request.args.get('category', '').strip() or None
    tag = request.args.get('tag', '').strip() or None
    cards = db.list_cards(q=q, category=category, tag=tag)
    inbox_count = len(list_inbox_files())
    return render_template(
        'list.html',
        cards=cards, q=(q or ''), category=(category or ''), tag=(tag or ''),
        inbox_count=inbox_count, categories=CATEGORIES,
    )


@app.route('/cards/<int:card_id>')
def detail_view(card_id):
    card = db.get_card(card_id)
    if not card:
        abort(404)
    return render_template('detail.html', card=card, categories=CATEGORIES)


@app.route('/cards/<int:card_id>', methods=['POST'])
def update_card(card_id):
    card = db.get_card(card_id)
    if not card:
        abort(404)
    data = request.get_json(silent=True) or request.form.to_dict()
    fields = {f: (data.get(f) or None) for f in db.FIELDS}
    db.update_card(card_id, fields)
    return jsonify({'success': True})


@app.route('/cards/<int:card_id>/delete', methods=['POST'])
def delete_card(card_id):
    card = db.get_card(card_id)
    if not card:
        abort(404)
    db.delete_card(card_id)
    return redirect(url_for('list_view'))


@app.route('/cards/<int:card_id>/reocr', methods=['POST'])
def reocr_card(card_id):
    card = db.get_card(card_id)
    if not card:
        abort(404)
    image_path = PROCESSED_DIR / card['image_filename']
    if not image_path.exists():
        return jsonify({'error': '画像ファイルが見つかりません'}), 404
    try:
        fields, raw = ocr.extract_card(str(image_path), get_api_key(), model=get_model())
    except Exception as e:
        log(f"OCR error: {e}")
        return jsonify({'error': str(e)}), 500
    # 既存のメタ情報（カテゴリ・タグ・メモ・交換日など）は維持し、OCR 由来フィールドのみ上書き
    merged = {f: card.get(f) for f in db.FIELDS}
    for f in ocr.OCR_FIELDS:
        merged[f] = fields.get(f)
    db.update_ocr_only(card_id, merged, raw)
    return jsonify({'success': True})


@app.route('/inbox')
def inbox_view():
    files = list_inbox_files()
    return render_template('inbox.html', files=files)


@app.route('/inbox/scan', methods=['POST'])
def inbox_scan():
    return jsonify({'files': list_inbox_files()})


@app.route('/inbox/<path:filename>/ocr', methods=['POST'])
def inbox_ocr(filename):
    src = safe_join(INBOX_DIR, filename)
    if src is None or not src.exists() or not src.is_file() or not is_image(src.name):
        return jsonify({'error': 'ファイルが見つかりません'}), 404

    try:
        fields, raw = ocr.extract_card(str(src), get_api_key(), model=get_model())
    except Exception as e:
        log(f"OCR error for {filename}: {e}")
        return jsonify({'error': str(e)}), 500

    target_name = unique_processed_name(src.name, target_dir=PROCESSED_DIR)
    shutil.move(str(src), str(PROCESSED_DIR / target_name))

    record = {f: fields.get(f) for f in db.FIELDS}
    record['category'] = get_default_category()
    record['exchange_date'] = datetime.date.today().isoformat()
    card_id = db.insert_card(target_name, record, ocr_raw_json=raw)
    return jsonify({'success': True, 'card_id': card_id, 'redirect': url_for('detail_view', card_id=card_id)})


@app.route('/inbox/<path:filename>/discard', methods=['POST'])
def inbox_discard(filename):
    src = safe_join(INBOX_DIR, filename)
    if src is None or not src.exists() or not src.is_file():
        return jsonify({'error': 'ファイルが見つかりません'}), 404
    target = TRASH_DIR / unique_processed_name(src.name, target_dir=TRASH_DIR)
    shutil.move(str(src), str(target))
    return jsonify({'success': True})


@app.route('/image/<path:filename>')
def serve_image(filename):
    path = safe_join(PROCESSED_DIR, filename)
    if path is None or not path.exists() or not path.is_file():
        abort(404)
    if path.suffix.lower() in ('.heic', '.heif'):
        return serve_heic_as_jpeg(path)
    return send_file(str(path))


@app.route('/inbox-image/<path:filename>')
def serve_inbox_image(filename):
    path = safe_join(INBOX_DIR, filename)
    if path is None or not path.exists() or not path.is_file():
        abort(404)
    if path.suffix.lower() in ('.heic', '.heif'):
        return serve_heic_as_jpeg(path)
    return send_file(str(path))


@app.route('/thumb/<path:filename>')
def serve_thumb(filename):
    path = safe_join(PROCESSED_DIR, filename)
    if path is None:
        abort(404)
    return get_thumbnail_response(path, size=get_size_param())


@app.route('/inbox-thumb/<path:filename>')
def serve_inbox_thumb(filename):
    path = safe_join(INBOX_DIR, filename)
    if path is None:
        abort(404)
    return get_thumbnail_response(path, size=get_size_param())


@app.route('/api/search')
def api_search():
    q = request.args.get('q', '').strip() or None
    category = request.args.get('category', '').strip() or None
    tag = request.args.get('tag', '').strip() or None
    cards = db.list_cards(q=q, category=category, tag=tag)
    return jsonify({'cards': cards})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--lan', action='store_true', help='Bind to 0.0.0.0 (LAN)')
    parser.add_argument('--port', type=int, default=None)
    parser.add_argument('--debug', action='store_true')
    args = parser.parse_args()

    db.init_db()
    cfg = load_config()
    port = args.port or cfg.get('port', 5003)
    host = '0.0.0.0' if args.lan else '127.0.0.1'

    threading.Thread(target=cleanup_cache_thread, daemon=True).start()

    log(f"starting on http://{host}:{port}")
    if not get_api_key():
        log("WARN: GEMINI_API_KEY 未設定。OCR 機能は使えません（config.json または環境変数）")

    app.run(host=host, port=port, debug=args.debug)


if __name__ == '__main__':
    main()
