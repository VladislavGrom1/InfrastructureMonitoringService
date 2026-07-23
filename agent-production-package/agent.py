import os
import sys
import time
import signal
import threading
import requests
import psutil
from datetime import datetime

from workload_sources import build_workload_source_from_env

# Под systemd (и в PyInstaller-бинарнике в частности) stdout/stderr по
# умолчанию полностью буферизуются, если не подключены к tty — строки
# оседают в буфере и не долетают до `journalctl -f` в реальном времени,
# а при жёстком SIGTERM (systemctl stop/restart) буфер вообще может не
# успеть сброситься и последние строки лога потеряются. Принудительно
# включаем построчную буферизацию сразу при старте.
sys.stdout.reconfigure(line_buffering=True)
sys.stderr.reconfigure(line_buffering=True)


def _handle_sigterm(signum, frame):
    """systemd шлёт SIGTERM при `systemctl stop/restart` — по умолчанию
    Python завершается по нему немедленно, без гарантии сброса буферов
    вывода. Явно ловим сигнал, логируем и выходим кодом 0, чтобы
    systemd не считал остановку сбоем и вывод точно долетел до journald."""
    print("Получен SIGTERM, завершение работы...")
    sys.stdout.flush()
    sys.exit(0)


signal.signal(signal.SIGTERM, _handle_sigterm)


def check_config():
    """
    Тонкая обёртка вокруг workload_sources.validate_env() — вызывается через
    `monitoring-agent --check-config` на новом сервере перед включением
    systemd-службы. Вся фактическая проверка (WORKLOAD_SOURCE, METRICS_SOURCES,
    обязательные поля) живёт в workload_sources.py/metric_sources.py, рядом
    с реестрами, которые она проверяет — agent.py как оркестратор не должен
    знать про конкретные реестры источников напрямую, тот же принцип, что и
    во всём остальном коде агента.
    """
    from workload_sources import validate_env

    problems = validate_env()
    if problems:
        print("Конфигурация некорректна:")
        for p in problems:
            print(f"  - {p}")
        return 1

    print("Конфигурация корректна.")
    return 0

class MonitoringAgent:
    def __init__(self):
        self.datacenter = os.getenv('DATACENTER', 'unknown')
        self.server = os.getenv('SERVER', 'unknown')
        self.agent_name = os.getenv('AGENT_NAME', 'agent')
        self.collector_url = os.getenv('COLLECTOR_URL', 'http://monitoring-core:5000/ingest')
        self.events_url = os.getenv('EVENTS_URL', 'http://monitoring-core:5000/events')
        self.interval = int(os.getenv('INTERVAL', 10))

        # Единственная точка, где агент вообще узнаёт, ЧТО мониторит на этом
        # сервере — Docker-контейнеры или процессы ОС (WORKLOAD_SOURCE в .env).
        # Дальше он работает только через общий интерфейс WorkloadSource.
        self.workload = build_workload_source_from_env(self.datacenter, self.server)
        self.workload.connect()

    def collect_host_metrics(self):
        """
        Метрики самого сервера (не рабочих единиц на нём) — всегда через
        psutil, независимо от WORKLOAD_SOURCE. Это метрики хоста как такового,
        Docker/процессы тут вообще ни при чём.
        """
        try:
            cpu_percent = psutil.cpu_percent(interval=0.5)

            mem = psutil.virtual_memory()
            memory = {
                'used_mb': round(mem.used / 1024 / 1024, 1),
                'total_mb': round(mem.total / 1024 / 1024, 1),
                'percent': round(mem.percent, 1)
            }

            disk = psutil.disk_usage('/')
            disk_info = {
                'used_gb': round(disk.used / 1024 / 1024 / 1024, 2),
                'total_gb': round(disk.total / 1024 / 1024 / 1024, 2),
                'percent': round(disk.percent, 1)
            }

            net = psutil.net_io_counters()
            network = {
                'rx_mb': round(net.bytes_recv / 1024 / 1024, 3),
                'tx_mb': round(net.bytes_sent / 1024 / 1024, 3)
            }

            return {
                'timestamp': datetime.utcnow().isoformat(),
                'cpu_percent': cpu_percent,
                'memory': memory,
                'disk': disk_info,
                'network': network
            }
        except Exception as e:
            print(f"Не удалось собрать метрики хоста: {e}")
            return None

    def collect(self):
        containers = self.workload.enumerate()
        return {
            'timestamp': datetime.utcnow().isoformat(),
            'agent': self.agent_name,
            'datacenter': self.datacenter,
            'server': self.server,
            'containers': containers,
            'host': self.collect_host_metrics()
        }

    def watch_events(self):
        """Фоновый поток событий — только если WORKLOAD_SOURCE это поддерживает
        (сейчас: docker). Для источников без событий (process) просто не
        запускается — это не сбой, а честное ограничение источника."""
        def on_event(event):
            payload = {
                'agent': self.agent_name,
                'datacenter': self.datacenter,
                'server': self.server,
                'event': event
            }
            self.send_event(payload)

        self.workload.watch_events(on_event)

    def send_event(self, event_payload):
        try:
            resp = requests.post(self.events_url, json=event_payload, timeout=5)
            resp.raise_for_status()
            print(f"[event] {event_payload['event']['type']} -> {event_payload['event']['container']}")
        except requests.RequestException as e:
            print(f"Не удалось отправить событие: {e}")

    def send(self, data):
        try:
            resp = requests.post(self.collector_url, json=data, timeout=5)
            resp.raise_for_status()
            return True
        except requests.RequestException as e:
            print(f"Не удалось отправить данные ядру: {e}")
            return False

    def run(self):
        print(f"Агент запущен: {self.agent_name} ({self.datacenter}/{self.server})")
        print(f"Источник рабочих единиц: {self.workload.name}")
        print(f"Ядро: {self.collector_url}")

        if self.workload.supports_events():
            threading.Thread(target=self.watch_events, daemon=True).start()
        else:
            print(f"Источник '{self.workload.name}' не поддерживает события "
                  f"жизненного цикла — работаем только по периодическому опросу")

        while True:
            try:
                data = self.collect()
                ok = self.send(data)
                status = "отправлено" if ok else "ОШИБКА ОТПРАВКИ"
                print(f"[{data['timestamp']}] {status} | единиц: {len(data['containers'])}")
            except Exception as e:
                print(f"Ошибка сбора метрик: {e}")

            time.sleep(self.interval)


if __name__ == '__main__':
    if '--check-config' in sys.argv:
        sys.exit(check_config())

    agent = MonitoringAgent()
    agent.run()
