"""
Хранилище метрик ядра — SQLite вместо файла на каждое сообщение.

Специально без parser.py/alerter.py — тех же принципов, что
и в app.py: сначала убедиться, что данные долетают и сохраняются
надёжно, обработку и алерты подключим отдельным шагом.
"""

import sqlite3
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path("/app/data/monitoring.db")

# Сколько дней хранить подробную историю метрик. Дальше строки удаляются —
# иначе таблица metrics будет расти бесконечно, это именно тот случай,
# который заменил собой "бесконечные JSON-файлы".
RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", 7))

# Не чистим на каждой вставке (дорого) — раз в час достаточно.
_CLEANUP_INTERVAL_SEC = 3600
_last_cleanup = 0.0


def get_conn():
    DB_PATH.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    conn.execute('''
        CREATE TABLE IF NOT EXISTS containers (
            key TEXT PRIMARY KEY,     -- "datacenter:server:name" — уникально даже
            name TEXT,                 -- если одинаковые имена контейнеров есть в разных ЦОД
            datacenter TEXT,
            server TEXT,
            agent TEXT,
            last_seen TEXT
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            container_key TEXT,
            timestamp TEXT,
            status TEXT,
            is_alive INTEGER,
            cpu_percent REAL,
            memory_usage_mb REAL,
            memory_percent REAL,
            network_rx_mb REAL,
            network_tx_mb REAL,
            FOREIGN KEY (container_key) REFERENCES containers(key)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            datacenter TEXT,
            server TEXT,
            agent TEXT,
            container TEXT,
            type TEXT,          -- start / die / oom / kill / stop / restart / health_status: ...
            exit_code INTEGER,
            timestamp TEXT,
            received_at TEXT
        )
    ''')
    conn.commit()
    conn.close()


def cleanup_old_metrics(retention_days: int = None):
    """Удаляет метрики и события старше retention_days. Строки в containers
    не трогаем — это просто справочник последних известных контейнеров,
    он маленький."""
    retention_days = retention_days or RETENTION_DAYS
    cutoff = (datetime.utcnow() - timedelta(days=retention_days)).isoformat()

    conn = get_conn()
    cur = conn.execute("DELETE FROM metrics WHERE timestamp < ?", (cutoff,))
    deleted_metrics = cur.rowcount
    cur = conn.execute("DELETE FROM events WHERE timestamp < ?", (cutoff,))
    deleted_events = cur.rowcount
    conn.commit()
    conn.close()

    if deleted_metrics or deleted_events:
        print(f"[cleanup] удалено: metrics={deleted_metrics}, events={deleted_events} (старше {retention_days}д)")
    return deleted_metrics + deleted_events


def maybe_cleanup():
    """Вызывается на каждый /ingest, но реально чистит не чаще раза в час —
    сама проверка дешёвая, DELETE запускать на каждый запрос незачем."""
    global _last_cleanup
    now = time.time()
    if now - _last_cleanup >= _CLEANUP_INTERVAL_SEC:
        cleanup_old_metrics()
        _last_cleanup = now


def save_snapshot(payload: dict):
    """Сохраняет то, что прислал один агент за один цикл сбора."""
    dc = payload.get('datacenter', 'unknown')
    server = payload.get('server', 'unknown')
    agent = payload.get('agent', 'unknown')

    conn = get_conn()
    cur = conn.cursor()

    for c in payload.get('containers', []):
        key = f"{dc}:{server}:{c['name']}"
        mem = c.get('memory') or {}
        net = c.get('network') or {}

        cur.execute('''
            INSERT INTO containers (key, name, datacenter, server, agent, last_seen)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET last_seen = excluded.last_seen
        ''', (key, c['name'], dc, server, agent, c.get('timestamp')))

        cur.execute('''
            INSERT INTO metrics
                (container_key, timestamp, status, is_alive, cpu_percent,
                 memory_usage_mb, memory_percent, network_rx_mb, network_tx_mb)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            key, c.get('timestamp'), c.get('status'), int(bool(c.get('is_alive'))),
            c.get('cpu_percent', 0), mem.get('usage_mb', 0), mem.get('percent', 0),
            net.get('rx_mb', 0), net.get('tx_mb', 0)
        ))

    conn.commit()
    conn.close()
    return len(payload.get('containers', []))


def save_event(payload: dict):
    ev = payload.get('event', {})
    conn = get_conn()
    conn.execute('''
        INSERT INTO events (datacenter, server, agent, container, type, exit_code, timestamp, received_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        payload.get('datacenter'), payload.get('server'), payload.get('agent'),
        ev.get('container'), ev.get('type'), ev.get('exit_code'),
        ev.get('timestamp'), datetime.utcnow().isoformat()
    ))
    conn.commit()
    conn.close()


def get_recent_events(limit: int = 50):
    conn = get_conn()
    rows = conn.execute('''
        SELECT datacenter, server, agent, container, type, exit_code, timestamp
        FROM events
        ORDER BY id DESC
        LIMIT ?
    ''', (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_latest_containers():
    """Последнее известное состояние каждого контейнера — для проверки/дашборда."""
    conn = get_conn()
    rows = conn.execute('''
        SELECT c.name, c.datacenter, c.server, c.last_seen,
               m.status, m.is_alive, m.cpu_percent, m.memory_percent,
               m.network_rx_mb, m.network_tx_mb, m.timestamp
        FROM containers c
        JOIN metrics m ON m.container_key = c.key
        WHERE m.id IN (SELECT MAX(id) FROM metrics GROUP BY container_key)
        ORDER BY c.datacenter, c.server, c.name
    ''').fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_history(datacenter: str, server: str, name: str, minutes: int = 30):
    """История метрик одного контейнера — пригодится для будущих графиков."""
    key = f"{datacenter}:{server}:{name}"
    since = (datetime.utcnow() - timedelta(minutes=minutes)).isoformat()

    conn = get_conn()
    rows = conn.execute('''
        SELECT timestamp, cpu_percent, memory_percent, network_rx_mb, network_tx_mb, is_alive
        FROM metrics
        WHERE container_key = ? AND timestamp >= ?
        ORDER BY timestamp ASC
    ''', (key, since)).fetchall()
    conn.close()
    return [dict(r) for r in rows]
