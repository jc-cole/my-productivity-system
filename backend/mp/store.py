import sqlite3
from contextlib import contextmanager
from pathlib import Path

class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS task_meta (task_id INTEGER PRIMARY KEY, focus_day TEXT, estimate INTEGER);
                CREATE TABLE IF NOT EXISTS operations (operation_id TEXT PRIMARY KEY, payload TEXT NOT NULL, uid TEXT UNIQUE NOT NULL, task_id INTEGER NOT NULL, state TEXT NOT NULL);
            ''')
    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db: yield db
        finally: db.close()
    def note(self, text=None):
        with self.connect() as db:
            if text is not None:
                db.execute("INSERT INTO settings VALUES ('note',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (text,))
            row = db.execute("SELECT value FROM settings WHERE key='note'").fetchone()
            return row[0] if row else ''
    def meta(self, task_id=None, day=None, changes=None):
        with self.connect() as db:
            if changes is not None:
                db.execute('INSERT OR IGNORE INTO task_meta(task_id) VALUES (?)', (task_id,))
                if changes.focus is not None:
                    db.execute('UPDATE task_meta SET focus_day=? WHERE task_id=?', (day if changes.focus else None, task_id))
                if 'estimate_minutes' in changes.model_fields_set:
                    db.execute('UPDATE task_meta SET estimate=? WHERE task_id=?', (changes.estimate_minutes, task_id))
            return {r['task_id']: dict(r) for r in db.execute('SELECT * FROM task_meta')}
