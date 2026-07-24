"""
Хранилище метрик ядра
"""

import sqlite3
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path("/app/data/monitoring.db")

# Сколько дней хранить подробную историю метрик
RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", 7))

_CLEANUP_INTERVAL_SEC = 3600
_last_cleanup = 0.0

# Через сколько секунд без НОВЫХ данных считаем хост/контейнер упавшим.
STALE_AFTER_SEC = int(os.getenv("STALE_AFTER_SEC", 30))


def _is_stale(timestamp_iso: str, now: datetime = None) -> bool:
    if not timestamp_iso:
        return True
    now = now or datetime.utcnow()
    try:
        ts = datetime.fromisoformat(timestamp_iso)
    except ValueError:
        return True
    return (now - ts).total_seconds() > STALE_AFTER_SEC


def get_conn():
    DB_PATH.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _add_column_if_missing(conn, table, column, coltype):
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")
    except sqlite3.OperationalError:
        pass


def _migrate_legacy_names(conn):
    existing_tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}

    if 'containers' in existing_tables and 'units' not in existing_tables:
        conn.execute("ALTER TABLE containers RENAME TO units")
        print("[migration] containers -> units")

    if 'metrics' in existing_tables and 'unit_metrics' not in existing_tables:
        conn.execute("ALTER TABLE metrics RENAME TO unit_metrics")
        print("[migration] metrics -> unit_metrics")

    unit_metrics_cols = set()
    try:
        unit_metrics_cols = {r[1] for r in conn.execute("PRAGMA table_info(unit_metrics)")}
    except sqlite3.OperationalError:
        pass
    if 'container_key' in unit_metrics_cols and 'unit_key' not in unit_metrics_cols:
        conn.execute("ALTER TABLE unit_metrics RENAME COLUMN container_key TO unit_key")
        print("[migration] unit_metrics.container_key -> unit_key")


def init_db():
    conn = get_conn()
    _migrate_legacy_names(conn)

    conn.execute('''
        CREATE TABLE IF NOT EXISTS units (
            key TEXT PRIMARY KEY,     -- "datacenter:server:name" — уникально даже
            name TEXT,                 -- если одинаковые имена единиц есть в разных ЦОД
            datacenter TEXT,
            server TEXT,
            agent TEXT,
            last_seen TEXT
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS unit_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_key TEXT,
            timestamp TEXT,
            status TEXT,
            is_alive INTEGER,
            cpu_percent REAL,
            memory_usage_mb REAL,
            memory_percent REAL,
            network_rx_mb REAL,
            network_tx_mb REAL,
            FOREIGN KEY (unit_key) REFERENCES units(key)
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
    conn.execute('''
        CREATE TABLE IF NOT EXISTS hosts (
            key TEXT PRIMARY KEY,     -- "datacenter:server" — сам сервер, не контейнер
            datacenter TEXT,
            server TEXT,
            agent TEXT,
            last_seen TEXT
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS host_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            host_key TEXT,
            timestamp TEXT,
            cpu_percent REAL,
            memory_used_mb REAL,
            memory_total_mb REAL,
            memory_percent REAL,
            disk_used_gb REAL,
            disk_total_gb REAL,
            disk_percent REAL,
            network_rx_mb REAL,
            network_tx_mb REAL,
            FOREIGN KEY (host_key) REFERENCES hosts(key)
        )
    ''')

    _add_column_if_missing(conn, 'units', 'image', 'TEXT')
    _add_column_if_missing(conn, 'unit_metrics', 'metrics_source', 'TEXT')
    _add_column_if_missing(conn, 'unit_metrics', 'exit_code', 'INTEGER')

    conn.commit()
    conn.close()


def cleanup_old_metrics(retention_days: int = None):
    """Удаляет метрики и события старше retention_days."""
    retention_days = retention_days or RETENTION_DAYS
    cutoff = (datetime.utcnow() - timedelta(days=retention_days)).isoformat()

    conn = get_conn()
    cur = conn.execute("DELETE FROM unit_metrics WHERE timestamp < ?", (cutoff,))
    deleted_metrics = cur.rowcount
    cur = conn.execute("DELETE FROM events WHERE timestamp < ?", (cutoff,))
    deleted_events = cur.rowcount
    cur = conn.execute("DELETE FROM host_metrics WHERE timestamp < ?", (cutoff,))
    deleted_host_metrics = cur.rowcount
    conn.commit()
    conn.close()

    if deleted_metrics or deleted_events or deleted_host_metrics:
        print(f"[cleanup] удалено: unit_metrics={deleted_metrics}, events={deleted_events}, "
              f"host_metrics={deleted_host_metrics} (старше {retention_days}д)")
    return deleted_metrics + deleted_events + deleted_host_metrics


def maybe_cleanup():
    """Вызывается на каждый /ingest"""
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
            INSERT INTO units (key, name, datacenter, server, agent, last_seen, image)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET last_seen = excluded.last_seen, image = excluded.image
        ''', (key, c['name'], dc, server, agent, c.get('timestamp'), c.get('image', 'unknown')))

        cur.execute('''
            INSERT INTO unit_metrics
                (unit_key, timestamp, status, is_alive, cpu_percent,
                 memory_usage_mb, memory_percent, network_rx_mb, network_tx_mb,
                 metrics_source, exit_code)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            key, c.get('timestamp'), c.get('status'), int(bool(c.get('is_alive'))),
            c.get('cpu_percent', 0), mem.get('usage_mb', 0), mem.get('percent', 0),
            net.get('rx_mb', 0), net.get('tx_mb', 0),
            c.get('metrics_source'), c.get('exit_code')
        ))

    host = payload.get('host')
    if host:
        host_key = f"{dc}:{server}"
        mem = host.get('memory') or {}
        disk = host.get('disk') or {}
        net = host.get('network') or {}

        cur.execute('''
            INSERT INTO hosts (key, datacenter, server, agent, last_seen)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET last_seen = excluded.last_seen
        ''', (host_key, dc, server, agent, host.get('timestamp')))

        cur.execute('''
            INSERT INTO host_metrics
                (host_key, timestamp, cpu_percent, memory_used_mb, memory_total_mb,
                 memory_percent, disk_used_gb, disk_total_gb, disk_percent,
                 network_rx_mb, network_tx_mb)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            host_key, host.get('timestamp'), host.get('cpu_percent', 0),
            mem.get('used_mb', 0), mem.get('total_mb', 0), mem.get('percent', 0),
            disk.get('used_gb', 0), disk.get('total_gb', 0), disk.get('percent', 0),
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


ALERT_THRESHOLDS = {
    'cpu_critical': 90,
    'cpu_warning': 70,
    'memory_critical': 90,
    'memory_warning': 70,
    'disk_critical': 90,
    'disk_warning': 75,
}


def get_active_alerts():
    alerts = []
    for c in get_latest_units():
        name, dc, server = c['name'], c['datacenter'], c['server']

        if c['stale']:
            alerts.append({
                'level': 'CRITICAL', 'container': name, 'datacenter': dc, 'server': server,
                'message': f'Нет свежих данных от {name} — сервер или агент недоступен',
                'metric': 'stale', 'timestamp': c['timestamp']
            })
            continue

        if not c['is_alive']:
            alerts.append({
                'level': 'CRITICAL', 'container': name, 'datacenter': dc, 'server': server,
                'message': f'Контейнер {name} недоступен', 'metric': 'is_alive', 'value': 0,
                'timestamp': c['timestamp']
            })
            continue

        cpu = c['cpu_percent'] or 0
        if cpu > ALERT_THRESHOLDS['cpu_critical']:
            alerts.append({'level': 'CRITICAL', 'container': name, 'datacenter': dc, 'server': server,
                            'message': f'Высокая нагрузка CPU на {name}', 'metric': 'cpu_percent',
                            'value': cpu, 'timestamp': c['timestamp']})
        elif cpu > ALERT_THRESHOLDS['cpu_warning']:
            alerts.append({'level': 'WARNING', 'container': name, 'datacenter': dc, 'server': server,
                            'message': f'Повышенная нагрузка CPU на {name}', 'metric': 'cpu_percent',
                            'value': cpu, 'timestamp': c['timestamp']})

        mem = c['memory_percent'] or 0
        if mem > ALERT_THRESHOLDS['memory_critical']:
            alerts.append({'level': 'CRITICAL', 'container': name, 'datacenter': dc, 'server': server,
                            'message': f'Высокое использование памяти на {name}', 'metric': 'memory_percent',
                            'value': mem, 'timestamp': c['timestamp']})
        elif mem > ALERT_THRESHOLDS['memory_warning']:
            alerts.append({'level': 'WARNING', 'container': name, 'datacenter': dc, 'server': server,
                            'message': f'Повышенное использование памяти на {name}', 'metric': 'memory_percent',
                            'value': mem, 'timestamp': c['timestamp']})

    for h in get_latest_hosts():
        dc, server = h['datacenter'], h['server']

        if h['stale']:
            alerts.append({
                'level': 'CRITICAL', 'container': 'host', 'datacenter': dc, 'server': server,
                'message': f'Нет свежих данных с сервера {server} — сервер недоступен',
                'metric': 'host_stale', 'timestamp': h['timestamp']
            })
            continue

        checks = [
            ('cpu_percent', h['cpu_percent'], 'CPU', 'host_cpu_percent'),
            ('memory_percent', h['memory_percent'], 'памяти', 'host_memory_percent'),
            ('disk_percent', h['disk_percent'], 'диска', 'host_disk_percent'),
        ]
        for field, value, label, metric_key in checks:
            value = value or 0
            threshold_key = field.split('_')[0]
            if value > ALERT_THRESHOLDS[f'{threshold_key}_critical']:
                alerts.append({'level': 'CRITICAL', 'container': 'host', 'datacenter': dc, 'server': server,
                                'message': f'Критически мало {label} на сервере {server}' if field == 'disk_percent'
                                           else f'Высокая нагрузка {label} на сервере {server}',
                                'metric': metric_key, 'value': value, 'timestamp': h['timestamp']})
            elif value > ALERT_THRESHOLDS[f'{threshold_key}_warning']:
                alerts.append({'level': 'WARNING', 'container': 'host', 'datacenter': dc, 'server': server,
                                'message': f'Заканчивается {label} на сервере {server}' if field == 'disk_percent'
                                           else f'Повышенная нагрузка {label} на сервере {server}',
                                'metric': metric_key, 'value': value, 'timestamp': h['timestamp']})

    order = {'CRITICAL': 0, 'WARNING': 1}
    alerts.sort(key=lambda a: (order.get(a['level'], 9), a['timestamp']), reverse=False)
    return alerts


def get_latest_units():
    """Последнее известное состояние каждой единицы (контейнера или
    процесса) — для проверки/дашборда."""
    conn = get_conn()
    rows = conn.execute('''
        SELECT u.name, u.datacenter, u.server, u.last_seen, u.image,
               m.status, m.is_alive, m.cpu_percent, m.memory_percent,
               m.memory_usage_mb, m.network_rx_mb, m.network_tx_mb,
               m.metrics_source, m.exit_code, m.timestamp
        FROM units u
        JOIN unit_metrics m ON m.unit_key = u.key
        WHERE m.id IN (SELECT MAX(id) FROM unit_metrics GROUP BY unit_key)
        ORDER BY u.datacenter, u.server, u.name
    ''').fetchall()
    conn.close()
    now = datetime.utcnow()
    result = []
    for r in rows:
        d = dict(r)
        d['stale'] = _is_stale(d['timestamp'], now)
        result.append(d)
    return result


def get_latest_hosts():
    """Последнее известное состояние каждого сервера (не контейнера) —
    CPU/память/диск/сеть самого хоста."""
    conn = get_conn()
    rows = conn.execute('''
        SELECT h.datacenter, h.server, h.last_seen,
               m.cpu_percent, m.memory_percent, m.memory_used_mb, m.memory_total_mb,
               m.disk_percent, m.disk_used_gb, m.disk_total_gb,
               m.network_rx_mb, m.network_tx_mb, m.timestamp
        FROM hosts h
        JOIN host_metrics m ON m.host_key = h.key
        WHERE m.id IN (SELECT MAX(id) FROM host_metrics GROUP BY host_key)
        ORDER BY h.datacenter, h.server
    ''').fetchall()
    conn.close()

    now = datetime.utcnow()
    result = []
    for r in rows:
        d = dict(r)
        d['stale'] = _is_stale(d['timestamp'], now)
        result.append(d)
    return result


def get_host_history(datacenter: str, server: str, minutes: int = 30):
    """История метрик одного сервера — для графиков CPU/памяти/диска хоста."""
    key = f"{datacenter}:{server}"

    conn = get_conn()
    if minutes and minutes > 0:
        since = (datetime.utcnow() - timedelta(minutes=minutes)).isoformat()
        rows = conn.execute('''
            SELECT timestamp, cpu_percent, memory_percent, disk_percent, network_rx_mb, network_tx_mb
            FROM host_metrics
            WHERE host_key = ? AND timestamp >= ?
            ORDER BY timestamp ASC
        ''', (key, since)).fetchall()
    else:
        rows = conn.execute('''
            SELECT timestamp, cpu_percent, memory_percent, disk_percent, network_rx_mb, network_tx_mb
            FROM host_metrics
            WHERE host_key = ?
            ORDER BY timestamp ASC
        ''', (key,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_history(datacenter: str, server: str, name: str, minutes: int = 30):
    """История метрик одной единицы (контейнера или процесса)"""
    key = f"{datacenter}:{server}:{name}"

    conn = get_conn()
    if minutes and minutes > 0:
        since = (datetime.utcnow() - timedelta(minutes=minutes)).isoformat()
        rows = conn.execute('''
            SELECT timestamp, cpu_percent, memory_percent, network_rx_mb, network_tx_mb, is_alive
            FROM unit_metrics
            WHERE unit_key = ? AND timestamp >= ?
            ORDER BY timestamp ASC
        ''', (key, since)).fetchall()
    else:
        rows = conn.execute('''
            SELECT timestamp, cpu_percent, memory_percent, network_rx_mb, network_tx_mb, is_alive
            FROM unit_metrics
            WHERE unit_key = ?
            ORDER BY timestamp ASC
        ''', (key,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]
