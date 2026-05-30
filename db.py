import sqlite3
from pathlib import Path
from contextlib import contextmanager

DB_PATH = Path(__file__).parent / 'data' / 'cards.db'

FIELDS = [
    'full_name', 'full_name_kana',
    'company', 'department', 'position',
    'phone', 'mobile', 'fax', 'email', 'website',
    'postal_code', 'address',
    'linkedin', 'twitter',
    'exchange_date', 'exchange_place',
    'category', 'tags', 'notes',
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS business_cards (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  full_name TEXT,
  full_name_kana TEXT,
  company TEXT,
  department TEXT,
  position TEXT,
  phone TEXT,
  mobile TEXT,
  fax TEXT,
  email TEXT,
  website TEXT,
  postal_code TEXT,
  address TEXT,
  linkedin TEXT,
  twitter TEXT,
  image_filename TEXT NOT NULL,
  exchange_date TEXT,
  exchange_place TEXT,
  category TEXT,
  tags TEXT,
  notes TEXT,
  ocr_raw_json TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_company ON business_cards(company);
CREATE INDEX IF NOT EXISTS idx_name ON business_cards(full_name);
CREATE INDEX IF NOT EXISTS idx_category ON business_cards(category);
"""


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(SCHEMA)


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def insert_card(image_filename, fields, ocr_raw_json=None):
    cols = ['image_filename'] + FIELDS + ['ocr_raw_json']
    vals = [image_filename] + [fields.get(f) for f in FIELDS] + [ocr_raw_json]
    placeholders = ', '.join(['?'] * len(cols))
    sql = f"INSERT INTO business_cards ({', '.join(cols)}) VALUES ({placeholders})"
    with connect() as conn:
        cur = conn.execute(sql, vals)
        return cur.lastrowid


def update_card(card_id, fields):
    sets = ', '.join([f"{f} = ?" for f in FIELDS]) + ", updated_at = datetime('now')"
    vals = [fields.get(f) for f in FIELDS] + [card_id]
    with connect() as conn:
        conn.execute(f"UPDATE business_cards SET {sets} WHERE id = ?", vals)


def update_ocr_only(card_id, fields, ocr_raw_json):
    sets = ', '.join([f"{f} = ?" for f in FIELDS]) + ", ocr_raw_json = ?, updated_at = datetime('now')"
    vals = [fields.get(f) for f in FIELDS] + [ocr_raw_json, card_id]
    with connect() as conn:
        conn.execute(f"UPDATE business_cards SET {sets} WHERE id = ?", vals)


def get_card(card_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM business_cards WHERE id = ?", (card_id,)).fetchone()
        return dict(row) if row else None


def list_cards(q=None, category=None, tag=None):
    sql = "SELECT * FROM business_cards WHERE 1=1"
    params = []
    if q:
        like = f"%{q}%"
        sql += " AND (full_name LIKE ? OR full_name_kana LIKE ? OR company LIKE ? OR department LIKE ? OR position LIKE ? OR email LIKE ? OR notes LIKE ?)"
        params.extend([like] * 7)
    if category:
        sql += " AND category = ?"
        params.append(category)
    if tag:
        sql += " AND tags LIKE ?"
        params.append(f"%{tag}%")
    sql += " ORDER BY COALESCE(exchange_date, created_at) DESC, id DESC"
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def delete_card(card_id):
    with connect() as conn:
        conn.execute("DELETE FROM business_cards WHERE id = ?", (card_id,))


def get_image_filename(card_id):
    with connect() as conn:
        row = conn.execute("SELECT image_filename FROM business_cards WHERE id = ?", (card_id,)).fetchone()
        return row['image_filename'] if row else None
