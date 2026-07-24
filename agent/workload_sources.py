import os
import time
from datetime import datetime

import psutil

from metric_sources import build_metric_source_from_env, DockerStatsSource


class WorkloadSource:
    """
    Базовый интерфейс "что мониторим на сервере".
    """

    name = "base"

    def connect(self):
        """Разовая инициализация (подключение к Docker, проверка доступности)."""
        pass

    def enumerate(self):
        """Возвращает список словарей — рабочих единиц сервера с их метриками,
        в формате, который агент дальше просто кладёт в payload как есть."""
        raise NotImplementedError

    def supports_events(self):
        return False

    def watch_events(self, on_event):
        """Вызывается в отдельном потоке, если supports_events() == True.
        on_event(event_payload_dict) — коллбэк для отправки события в ядро."""
        raise NotImplementedError


class DockerWorkloadSource(WorkloadSource):
    """
    Рабочие единицы — контейнеры Docker.
    """

    name = "docker"

    INTERESTING_ACTIONS = {'start', 'die', 'oom', 'kill', 'stop', 'restart'}

    def __init__(self, datacenter, server):
        self.datacenter = datacenter
        self.server = server
        self.docker = None
        self.metric_source = build_metric_source_from_env()

    def connect(self):
        import docker
        docker_host = os.getenv('DOCKER_HOST', 'local socket')
        print(f"Connecting to Docker at {docker_host}...")
        max_retries, delay = 60, 3
        for i in range(max_retries):
            try:
                client = docker.from_env()
                client.ping()
                print(f"Docker daemon ready (attempt {i+1})")
                self.docker = client
                return
            except Exception:
                print(f"Waiting for Docker daemon... ({i * delay}s)")
                time.sleep(delay)
        raise RuntimeError(f"Docker daemon not available after {max_retries * delay}s")

    def enumerate(self):
        containers = []
        metrics_by_name, used_source = self.metric_source.collect(self.docker)

        for c in self.docker.containers.list(all=True):
            info = {
                'id': c.short_id,
                'name': c.name,
                'image': c.image.tags[0] if c.image.tags else 'unknown',
                'status': c.status,
                'is_alive': c.status == 'running',
                'datacenter': self.datacenter,
                'server': self.server,
                'timestamp': datetime.utcnow().isoformat()
            }

            if not info['is_alive']:
                info['exit_code'] = c.attrs['State'].get('ExitCode', -1)

            if info['is_alive']:
                m = metrics_by_name.get(c.name)
                if m:
                    info['cpu_percent'] = m['cpu_percent']
                    info['memory'] = m['memory']
                    info['network'] = m['network']
                    info['metrics_source'] = used_source

                    if m.get('memory_unreliable'):
                        try:
                            stats = c.stats(stream=False)
                            info['memory'] = DockerStatsSource._memory(stats)
                            info['metrics_source'] = f"{used_source}+docker-stats(mem)"
                        except Exception:
                            pass
                else:
                    info['metrics_error'] = 'нет данных ни от одного источника метрик'

            containers.append(info)

        return containers

    def supports_events(self):
        return True

    def watch_events(self, on_event):
        print(f"Подписка на события Docker ({self.datacenter}/{self.server})...")
        while True:
            try:
                for raw_event in self.docker.events(decode=True):
                    if raw_event.get('Type') != 'container':
                        continue

                    action = raw_event.get('Action', '')
                    is_interesting = action in self.INTERESTING_ACTIONS or action.startswith('health_status')
                    if not is_interesting:
                        continue

                    attrs = raw_event.get('Actor', {}).get('Attributes', {})
                    name = attrs.get('name', raw_event.get('Actor', {}).get('ID', '')[:12])

                    on_event({
                        'type': action,
                        'container': name,
                        'exit_code': attrs.get('exitCode'),
                        'timestamp': datetime.utcnow().isoformat()
                    })
            except Exception as e:
                print(f"Поток событий прервался, переподключение через 5с: {e}")
                time.sleep(5)


class ProcessWorkloadSource(WorkloadSource):
    """
    Рабочие единицы — обычные процессы ОС, без Docker вообще.
    """

    name = "process"

    def __init__(self, datacenter, server):
        self.datacenter = datacenter
        self.server = server
        patterns = os.getenv('PROCESS_MATCH', '')
        self.patterns = [p.strip() for p in patterns.split(',') if p.strip()]
        if not self.patterns:
            print("[ProcessWorkloadSource] PROCESS_MATCH не задан — "
                  "ни один процесс не будет отслеживаться")

    def connect(self):
        pass  # psutil не требует подключения

    def _matches(self, proc_name, cmdline):
        haystack = (proc_name + ' ' + ' '.join(cmdline)).lower()
        return any(p.lower() in haystack for p in self.patterns)

    def enumerate(self):
        units = []
        seen_names = set()

        for proc in psutil.process_iter(['pid', 'name', 'cmdline', 'status']):
            try:
                info = proc.info
                if not self._matches(info['name'] or '', info['cmdline'] or []):
                    continue

                name = info['name']
                if name in seen_names:
                    name = f"{name}-{info['pid']}"
                seen_names.add(name)

                with proc.oneshot():
                    cpu_percent = proc.cpu_percent(interval=None)
                    mem = proc.memory_info()

                units.append({
                    'id': str(info['pid']),
                    'name': name,
                    'image': 'process',
                    'status': info['status'],
                    'is_alive': proc.is_running(),
                    'datacenter': self.datacenter,
                    'server': self.server,
                    'timestamp': datetime.utcnow().isoformat(),
                    'cpu_percent': round(cpu_percent, 1),
                    'memory': {
                        'usage_mb': round(mem.rss / 1024 / 1024, 1),
                        'limit_mb': 0,
                        'percent': 0
                    },

                    'network': {'rx_mb': 0, 'tx_mb': 0},
                    'metrics_source': 'psutil'
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        return units

    def supports_events(self):
        return False


# Реестр верхнего уровня: какие "среды" сервера агент умеет распознавать.
WORKLOAD_SOURCE_REGISTRY = {
    'docker': DockerWorkloadSource,
    'process': ProcessWorkloadSource,
}


def build_workload_source_from_env(datacenter, server):
    name = os.getenv('WORKLOAD_SOURCE', 'docker').strip()
    cls = WORKLOAD_SOURCE_REGISTRY.get(name)
    if cls is None:
        print(f"[workload_sources] неизвестный WORKLOAD_SOURCE '{name}', "
              f"использую 'docker'. Доступные: {list(WORKLOAD_SOURCE_REGISTRY)}")
        cls = DockerWorkloadSource
    return cls(datacenter, server)


def validate_env():
    """
    Строгая проверка всей конфигурации агента перед запуском — то, что
    вызывается через `monitoring-agent --check-config` на новом сервере
    до включения systemd-службы. Проверяет оба уровня (WORKLOAD_SOURCE,
    METRICS_SOURCES) и обязательные поля, без побочных эффектов — не
    подключается ни к Docker, ни к ядру.
    """
    from metric_sources import validate_metrics_sources_env

    problems = []

    for field in ('DATACENTER', 'SERVER', 'AGENT_NAME', 'COLLECTOR_URL'):
        if not os.getenv(field, '').strip():
            problems.append(f"{field} не задан")

    interval_raw = os.getenv('INTERVAL', '10').strip()
    try:
        if int(interval_raw) <= 0:
            problems.append(f"INTERVAL должен быть положительным целым числом, получено '{interval_raw}'")
    except ValueError:
        problems.append(f"INTERVAL должен быть целым числом, получено '{interval_raw}'")

    workload_name = os.getenv('WORKLOAD_SOURCE', 'docker').strip()
    if workload_name not in WORKLOAD_SOURCE_REGISTRY:
        problems.append(f"WORKLOAD_SOURCE: неизвестное значение '{workload_name}'. "
                         f"Доступные: {list(WORKLOAD_SOURCE_REGISTRY)}")
    elif workload_name == 'process' and not os.getenv('PROCESS_MATCH', '').strip():
        problems.append("WORKLOAD_SOURCE=process, но PROCESS_MATCH не задан — "
                         "ни один процесс не будет отслеживаться")
    elif workload_name == 'docker':
        problems.extend(validate_metrics_sources_env())

    return problems
