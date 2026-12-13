# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Histórico en SQLite (stdlib): muestras de batería y eventos."""
from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from typing import Optional

log = logging.getLogger("saiwatch.store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    ts INTEGER PRIMARY KEY,
    charge REAL,
    on_battery INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL,
    charge REAL,
    duration_s INTEGER
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._db.commit()

    def _exec(self, sql: str, args=(), fetch: bool = False):
        """Ejecuta con lock; un fallo de BD se registra pero nunca tumba el monitor."""
        with self._lock:
            try:
                cur = self._db.execute(sql, args)
                rows = cur.fetchall() if fetch else []
                self._db.commit()
                return rows
            except sqlite3.Error as e:
                log.warning("Error de base de datos: %s", e)
                return []

    def add_sample(self, ts: int, charge: Optional[float], on_battery: bool):
        self._exec("INSERT OR REPLACE INTO samples VALUES (?,?,?)", (int(ts), charge, int(on_battery)))

    def add_event(self, ts: int, kind: str, charge: Optional[float] = None, duration_s: Optional[int] = None):
        self._exec(
            "INSERT INTO events (ts, kind, charge, duration_s) VALUES (?,?,?,?)",
            (int(ts), kind, charge, duration_s),
        )

    def samples_since(self, ts: int):
        """[(ts, charge, on_battery)] ordenado por tiempo."""
        return self._exec(
            "SELECT ts, charge, on_battery FROM samples WHERE ts >= ? ORDER BY ts", (int(ts),), fetch=True
        )

    def events_last(self, n: int):
        """[(ts, kind, charge, duration_s)] más recientes primero."""
        return self._exec(
            "SELECT ts, kind, charge, duration_s FROM events ORDER BY ts DESC, id DESC LIMIT ?", (n,), fetch=True
        )

    def events_since(self, ts: int, kind: Optional[str] = None):
        sql = "SELECT ts, kind, charge, duration_s FROM events WHERE ts >= ?"
        args = [int(ts)]
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        return self._exec(sql + " ORDER BY ts", args, fetch=True)

    def last_event_ts(self, kind: str) -> Optional[int]:
        rows = self._exec("SELECT MAX(ts) FROM events WHERE kind = ?", (kind,), fetch=True)
        return rows[0][0] if rows and rows[0][0] is not None else None

    def first_ts(self) -> Optional[int]:
        rows = self._exec("SELECT MIN(ts) FROM samples", fetch=True)
        return rows[0][0] if rows and rows[0][0] is not None else None

    def get_meta(self, key: str) -> Optional[str]:
        rows = self._exec("SELECT value FROM meta WHERE key = ?", (key,), fetch=True)
        return rows[0][0] if rows else None

    def set_meta(self, key: str, value: str):
        self._exec("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))

    def prune(self, before_ts: int):
        self._exec("DELETE FROM samples WHERE ts < ?", (int(before_ts),))
        self._exec("DELETE FROM events WHERE ts < ?", (int(before_ts),))
