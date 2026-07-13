import sqlite3
from typing import List, Dict
from datetime import datetime, timedelta


class DatabasePreparator:
    def __init__(self, db_path: str = "monitoring.db"):
        self.db_path = db_path
        self._init_database()
    
    def _init_database(self):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS containers (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                datacenter TEXT,
                server TEXT,
                service TEXT,
                image TEXT,
                description TEXT,
                created_at TIMESTAMP,
                last_updated TIMESTAMP
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                container_id TEXT,
                timestamp TIMESTAMP,
                cpu_percent REAL,
                memory_usage_mb REAL,
                memory_percent REAL,
                network_rx_mb REAL,
                network_tx_mb REAL,
                network_rx_packets INTEGER,
                network_tx_packets INTEGER,
                status TEXT,
                is_alive BOOLEAN,
                FOREIGN KEY (container_id) REFERENCES containers (id)
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                container_id TEXT,
                container_name TEXT,
                level TEXT,
                message TEXT,
                metric_name TEXT,
                metric_value REAL,
                timestamp TIMESTAMP,
                is_resolved BOOLEAN DEFAULT FALSE
            )
        ''')
        
        conn.commit()
        conn.close()
    
    def save_metrics(self, metrics_list):
        """metrics_list: List[ContainerMetrics]"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        for m in metrics_list:
            cursor.execute('''
                INSERT OR REPLACE INTO containers 
                (id, name, datacenter, server, service, last_updated)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (
                m.container_id,
                m.container_name,
                m.datacenter,
                m.server,
                m.service,
                m.timestamp
            ))
            
            cursor.execute('''
                INSERT INTO metrics 
                (container_id, timestamp, cpu_percent, memory_usage_mb, 
                 memory_percent, network_rx_mb, network_tx_mb,
                 network_rx_packets, network_tx_packets, status, is_alive)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                m.container_id,
                m.timestamp,
                m.cpu_percent,
                m.memory_usage_mb,
                m.memory_percent,
                m.network_rx_mb,
                m.network_tx_mb,
                m.network_rx_packets,
                m.network_tx_packets,
                m.status,
                m.is_alive
            ))
        
        conn.commit()
        conn.close()
    
    def save_alerts(self, alerts):
        """alerts: List[Alert]"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        for a in alerts:
            cursor.execute('''
                INSERT INTO alerts 
                (container_id, container_name, level, message, 
                 metric_name, metric_value, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                a.container_id,
                a.container_name,
                a.level.value,
                a.message,
                a.metric_name,
                a.metric_value,
                a.timestamp
            ))
        
        conn.commit()
        conn.close()
    
    def get_current_containers(self) -> List[Dict]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT c.name, c.datacenter, c.server, c.service,
                   m.cpu_percent, m.memory_percent, m.memory_usage_mb,
                   m.network_rx_mb, m.network_tx_mb,
                   m.status, m.is_alive, m.timestamp
            FROM containers c
            JOIN metrics m ON c.id = m.container_id
            WHERE m.id IN (
                SELECT MAX(id) FROM metrics GROUP BY container_id
            )
            ORDER BY c.datacenter, c.server, c.name
        """).fetchall()
        conn.close()
        
        return [{
            "name": r["name"],
            "datacenter": r["datacenter"],
            "server": r["server"],
            "service": r["service"],
            "cpu": r["cpu_percent"],
            "ram": r["memory_percent"],
            "ram_mb": r["memory_usage_mb"],
            "network_rx": r["network_rx_mb"],
            "network_tx": r["network_tx_mb"],
            "status": "up" if r["is_alive"] else "down",
            "is_alive": bool(r["is_alive"]),
            "last_seen": r["timestamp"][:19] if r["timestamp"] else "",
        } for r in rows]
    
    def get_metrics_history(self, container_name: str, minutes: int = 30) -> List[Dict]:
        since = (datetime.utcnow() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
        
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT m.cpu_percent, m.memory_percent, m.network_rx_mb, m.network_tx_mb,
                   m.status, m.is_alive, m.timestamp
            FROM metrics m
            JOIN containers c ON m.container_id = c.id
            WHERE c.name = ? AND m.timestamp >= ?
            ORDER BY m.timestamp ASC
        """, (container_name, since)).fetchall()
        conn.close()
        
        return [{
            "cpu": r["cpu_percent"],
            "ram": r["memory_percent"],
            "network_rx": r["network_rx_mb"],
            "network_tx": r["network_tx_mb"],
            "status": "up" if r["is_alive"] else "down",
            "time": r["timestamp"][:19] if r["timestamp"] else "",
        } for r in rows]
    
    def get_summary(self) -> Dict:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        
        row = conn.execute("""
            SELECT
                COUNT(DISTINCT c.id) as total,
                SUM(CASE WHEN m.is_alive = 1 THEN 1 ELSE 0 END) as alive,
                SUM(CASE WHEN m.is_alive = 0 THEN 1 ELSE 0 END) as dead
            FROM containers c
            JOIN metrics m ON c.id = m.container_id
            WHERE m.id IN (SELECT MAX(id) FROM metrics GROUP BY container_id)
        """).fetchone()
        
        by_dc = conn.execute("""
            SELECT c.datacenter,
                   COUNT(DISTINCT c.id) as total,
                   SUM(CASE WHEN m.is_alive = 1 THEN 1 ELSE 0 END) as alive
            FROM containers c
            JOIN metrics m ON c.id = m.container_id
            WHERE m.id IN (SELECT MAX(id) FROM metrics GROUP BY container_id)
            GROUP BY c.datacenter
        """).fetchall()
        
        conn.close()
        
        return {
            "total": row["total"] or 0,
            "alive": row["alive"] or 0,
            "dead": row["dead"] or 0,
            "by_dc": [{"name": d["datacenter"], "total": d["total"], "alive": d["alive"]} for d in by_dc],
        }
    
    def get_alerts(self, limit: int = 50) -> List[Dict]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT container_id, container_name, level, message, metric_name, metric_value, timestamp
            FROM alerts
            ORDER BY timestamp DESC
            LIMIT ?
        """, (limit,)).fetchall()
        conn.close()
        
        return [{
            "container": r["container_name"],
            "container_id": r["container_id"],
            "level": r["level"],
            "message": r["message"],
            "metric": r["metric_name"],
            "value": r["metric_value"],
            "time": r["timestamp"][:19] if r["timestamp"] else "",
        } for r in rows]
    
    def get_traffic_summary(self, minutes: int = 60) -> List[Dict]:
        since = (datetime.utcnow() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
        
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT c.name, c.datacenter, c.server,
                   SUM(m.network_rx_mb) as total_rx,
                   SUM(m.network_tx_mb) as total_tx
            FROM metrics m
            JOIN containers c ON m.container_id = c.id
            WHERE m.timestamp >= ?
            GROUP BY c.id
            ORDER BY total_rx DESC
        """, (since,)).fetchall()
        conn.close()
        
        return [{
            "container": r["name"],
            "datacenter": r["datacenter"],
            "server": r["server"],
            "rx_mb": round(r["total_rx"] or 0, 2),
            "tx_mb": round(r["total_tx"] or 0, 2),
        } for r in rows]