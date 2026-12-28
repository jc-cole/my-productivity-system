import sqlite3
import json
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
                CREATE TABLE IF NOT EXISTS ai_activity (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL, action TEXT NOT NULL, entity_id TEXT, status TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ai_task_operations (operation_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, task_id INTEGER, status TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ai_project_operations (operation_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, project_id INTEGER, status TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ai_event_operations (operation_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, event_id TEXT NOT NULL, status TEXT NOT NULL);
            ''')
            if 'fields' not in {row['name'] for row in db.execute('PRAGMA table_info(ai_activity)')}:
                db.execute("ALTER TABLE ai_activity ADD COLUMN fields TEXT NOT NULL DEFAULT '[]'")
            existing={row['name'] for row in db.execute('PRAGMA table_info(ai_activity)')}
            for name in ('operation_id','previous','result'):
                if name not in existing: db.execute(f'ALTER TABLE ai_activity ADD COLUMN {name} TEXT')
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
    def activity_start(self, action, entity_id):
        with self.connect() as db:
            cur = db.execute("INSERT INTO ai_activity(timestamp,action,entity_id,status) VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),?,?,'pending')", (action, entity_id))
            return cur.lastrowid
    def activity_finish(self, activity_id, status):
        with self.connect() as db:
            db.execute('UPDATE ai_activity SET status=? WHERE id=?', (status, activity_id))
    def activity_fields(self, activity_id, fields):
        with self.connect() as db:
            db.execute('UPDATE ai_activity SET fields=? WHERE id=?',(json.dumps(sorted(fields)),activity_id))
    def activity_values(self, activity_id, previous=None, result=None, entity_id=None, operation_id=None):
        with self.connect() as db:
            db.execute('UPDATE ai_activity SET previous=COALESCE(?,previous),result=COALESCE(?,result),entity_id=COALESCE(?,entity_id),operation_id=COALESCE(?,operation_id) WHERE id=?',
                       (json.dumps(previous) if previous is not None else None,json.dumps(result) if result is not None else None,str(entity_id) if entity_id is not None else None,operation_id,activity_id))
    def activity_recent(self, limit=50):
        with self.connect() as db:
            rows=[dict(row) for row in db.execute('SELECT id,timestamp,action,entity_id,status,fields,operation_id,previous,result FROM ai_activity ORDER BY id DESC LIMIT ?', (limit,))]
            for row in rows:
                row['fields']=json.loads(row['fields'])
                for key in ('previous','result'):
                    if row[key] is not None: row[key]=json.loads(row[key])
            return rows
    def meta(self, task_id=None, day=None, changes=None):
        with self.connect() as db:
            if changes is not None:
                db.execute('INSERT OR IGNORE INTO task_meta(task_id) VALUES (?)', (task_id,))
                if changes.focus is not None:
                    db.execute('UPDATE task_meta SET focus_day=? WHERE task_id=?', (day if changes.focus else None, task_id))
                if 'estimate_minutes' in changes.model_fields_set:
                    db.execute('UPDATE task_meta SET estimate=? WHERE task_id=?', (changes.estimate_minutes, task_id))
            return {r['task_id']: dict(r) for r in db.execute('SELECT * FROM task_meta')}
