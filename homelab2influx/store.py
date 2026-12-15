"""SQLite state: samples, alert events, key/value bookkeeping."""
import os
import sqlite3
import time


class Store:
    def __init__(self, path):
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS samples(
                ts REAL, name TEXT, value_num REAL, value_str TEXT);
            CREATE INDEX IF NOT EXISTS samples_name_ts ON samples(name, ts);
            CREATE TABLE IF NOT EXISTS events(
                ts REAL, name TEXT, old TEXT, new TEXT, value TEXT);
            CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
        """)
        self.db.commit()

    def add_sample(self, name, value, ts=None):
        ts = time.time() if ts is None else ts
        if isinstance(value, (int, float)):
            self.db.execute("INSERT INTO samples VALUES (?,?,?,NULL)", (ts, name, float(value)))
        else:
            self.db.execute("INSERT INTO samples VALUES (?,?,NULL,?)", (ts, name, str(value)))
        self.db.commit()

    def add_event(self, name, old, new, value, ts=None):
        self.db.execute("INSERT INTO events VALUES (?,?,?,?,?)",
                        (time.time() if ts is None else ts, name, old, new, value))
        self.db.commit()

    def kv_get(self, key):
        row = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def kv_set(self, key, value):
        self.db.execute("INSERT INTO kv VALUES (?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        self.db.commit()

    def range(self, t0, t1):
        """{name: [(ts, num|None, str|None), ...]} between t0 and t1."""
        out = {}
        for ts, name, num, s in self.db.execute(
                "SELECT ts,name,value_num,value_str FROM samples WHERE ts>=? AND ts<? "
                "ORDER BY ts", (t0, t1)):
            out.setdefault(name, []).append((ts, num, s))
        return out

    def events_range(self, t0, t1):
        return list(self.db.execute(
            "SELECT ts,name,old,new,value FROM events WHERE ts>=? AND ts<? ORDER BY ts",
            (t0, t1)))

    def last_samples(self):
        """{name: (ts, num|None, str|None)} most recent sample per name."""
        out = {}
        for row in self.db.execute(
                "SELECT ts,name,value_num,value_str FROM samples s "
                "WHERE ts=(SELECT MAX(ts) FROM samples WHERE name=s.name)"):
            out[row[1]] = (row[0], row[2], row[3])
        return out

    def close(self):
        self.db.close()
