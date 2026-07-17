import docker
import os
import time
import threading
import requests
import psutil
from datetime import datetime
from prometheus_client.parser import text_string_to_metric_families

class MonitoringAgent:
    def __init__(self):
        self.datacenter = os.getenv('DATACENTER', 'unknown')
        self.server = os.getenv('SERVER', 'unknown')
        self.agent_name = os.getenv('AGENT_NAME', 'agent')
        self.collector_url = os.getenv('COLLECTOR_URL', 'http://monitoring-core:5000/ingest')
        self.events_url = os.getenv('EVENTS_URL', 'http://monitoring-core:5000/events')
        self.interval = int(os.getenv('INTERVAL', 10))

        # Если задан — метрики читаем из cAdvisor вместо docker stats().
        # cAdvisor отдаёт накопленные секунды CPU, а не готовый процент —
        # поэтому храним предыдущий замер на контейнер, чтобы считать разницу.
        self.cadvisor_url = os.getenv('CADVISOR_URL', '').strip()
        self._cadvisor_prev = {}

        # Ждём готовности демона Docker
        self.docker = self._wait_for_docker()

    def _wait_for_docker(self, max_retries=60, delay=3):
        """Ждём, пока демон Docker ответит"""
        docker_host = os.getenv('DOCKER_HOST', 'local socket')
        print(f"Connecting to Docker at {docker_host}...")
        for i in range(max_retries):
            try:
                client = docker.from_env()
                client.ping()
                print(f"Docker daemon ready (attempt {i+1})")
                return client
            except Exception:
                print(f"Waiting for Docker daemon... ({i * delay}s)")
                time.sleep(delay)
        raise RuntimeError(f"Docker daemon not available after {max_retries * delay}s")

    def calculate_cpu(self, stats):
        try:
            cpu_delta = stats['cpu_stats']['cpu_usage']['total_usage'] - \
                        stats['precpu_stats']['cpu_usage']['total_usage']
            system_delta = stats['cpu_stats']['system_cpu_usage'] - \
                           stats['precpu_stats']['system_cpu_usage']
            if system_delta > 0 and cpu_delta > 0:
                cores = stats['cpu_stats'].get('online_cpus', 1)
                return round((cpu_delta / system_delta) * cores * 100, 1)
        except Exception:
            pass
        return 0.0

    def calculate_memory(self, stats):
        try:
            usage = stats['memory_stats']['usage']
            limit = stats['memory_stats']['limit']
            if limit > 0:
                return {
                    'usage_mb': round(usage / 1024 / 1024, 1),
                    'limit_mb': round(limit / 1024 / 1024, 1),
                    'percent': round((usage / limit) * 100, 1)
                }
        except Exception:
            pass
        return {'usage_mb': 0, 'limit_mb': 0, 'percent': 0}

    def calculate_network(self, stats):
        """
        Суммарный объём трафика контейнера по всем сетевым интерфейсам.
        Это честная метрика "нагрузки" — сколько контейнер передал/принял.
        Кто был на другом конце соединения, Docker API не знает — для этого
        нужен захват пакетов, который мы сознательно не делаем (см. чат).
        """
        rx = tx = 0.0
        for iface in stats.get('networks', {}).values():
            rx += iface.get('rx_bytes', 0)
            tx += iface.get('tx_bytes', 0)
        return {
            'rx_mb': round(rx / 1024 / 1024, 3),
            'tx_mb': round(tx / 1024 / 1024, 3)
        }

    def fetch_cadvisor_metrics(self):
        """
        Один HTTP-запрос к cAdvisor даёт метрики по ВСЕМ контейнерам сервера
        сразу — в отличие от docker stats(), который дёргается отдельно на
        каждый контейнер. Возвращает None, если cAdvisor выключен или
        недоступен — тогда get_all_containers() откатится на docker stats().
        """
        if not self.cadvisor_url:
            return None
        try:
            resp = requests.get(self.cadvisor_url, timeout=5)
            resp.raise_for_status()
        except requests.RequestException as e:
            print(f"cAdvisor недоступен, использую docker stats: {e}")
            return None

        per_container = {}

        def bucket(name):
            return per_container.setdefault(name, {
                'cpu_seconds': 0.0, 'mem_bytes': 0.0, 'mem_limit': 0.0,
                'rx_bytes': 0.0, 'tx_bytes': 0.0
            })

        wanted = {
            'container_cpu_usage_seconds_total',
            'container_memory_usage_bytes',
            'container_spec_memory_limit_bytes',
            'container_network_receive_bytes_total',
            'container_network_transmit_bytes_total',
        }

        try:
            for family in text_string_to_metric_families(resp.text):
                # ВАЖНО: фильтруем по sample.name, а не по family.name.
                # prometheus_client.parser обрезает суффикс "_total" у counter-метрик
                # в family.name (рассчитано на метрики, созданные через
                # prometheus_client.Counter() — библиотека сама добавляет "_total"
                # при экспорте и убирает при разборе, чтобы сгруппировать
                # _sum/_count/_bucket в одно семейство). cAdvisor эту библиотеку не
                # использует и отдаёт "_total" как часть имени метрики — при фильтрации
                # по family.name все counter-метрики (cpu, network) молча
                # отбрасывались, т.к. их обрезанные имена не совпадали ни с чем в
                # wanted. gauge-метрики (memory) суффикса не имеют, поэтому только
                # они и доходили — отсюда cpu_percent и rx/tx были всегда 0.
                for sample in family.samples:
                    if sample.name not in wanted:
                        continue
                    name = sample.labels.get('name')
                    if not name:
                        continue  # системные cgroups без привязки к контейнеру — пропускаем
                    b = bucket(name)
                    if sample.name == 'container_cpu_usage_seconds_total':
                        b['cpu_seconds'] += sample.value
                    elif sample.name == 'container_memory_usage_bytes':
                        b['mem_bytes'] = sample.value
                    elif sample.name == 'container_spec_memory_limit_bytes':
                        b['mem_limit'] = sample.value
                    elif sample.name == 'container_network_receive_bytes_total':
                        b['rx_bytes'] += sample.value
                    elif sample.name == 'container_network_transmit_bytes_total':
                        b['tx_bytes'] += sample.value
        except Exception as e:
            print(f"Не удалось разобрать ответ cAdvisor: {e}")
            return None

        return per_container

    def compute_metrics_from_cadvisor(self, name, raw):
        """cAdvisor отдаёт накопленные секунды CPU — процент считаем сами
        по разнице с предыдущим опросом (как docker делает внутри stats())."""
        now = time.time()
        cpu_percent = 0.0

        prev = self._cadvisor_prev.get(name)
        if prev:
            prev_time, prev_cpu = prev
            dt = now - prev_time
            if dt > 0:
                cpu_percent = round((raw['cpu_seconds'] - prev_cpu) / dt * 100, 1)
        self._cadvisor_prev[name] = (now, raw['cpu_seconds'])

        memory = {'usage_mb': round(raw['mem_bytes'] / 1024 / 1024, 1), 'limit_mb': 0.0, 'percent': 0.0}
        # Лимит памяти у "безлимитных" контейнеров — огромное число (2^63-ish),
        # процент в этом случае посчитать нельзя и не нужно.
        if 0 < raw['mem_limit'] < 1e15:
            memory['limit_mb'] = round(raw['mem_limit'] / 1024 / 1024, 1)
            memory['percent'] = round(raw['mem_bytes'] / raw['mem_limit'] * 100, 1)

        network = {
            'rx_mb': round(raw['rx_bytes'] / 1024 / 1024, 3),
            'tx_mb': round(raw['tx_bytes'] / 1024 / 1024, 3)
        }

        return cpu_percent, memory, network

    def get_all_containers(self):
        containers = []

        # Один запрос на всех, а не по одному на контейнер — так метрики
        # получают и через cAdvisor, и через прежний docker stats().
        cadvisor_snapshot = self.fetch_cadvisor_metrics()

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
                raw = cadvisor_snapshot.get(c.name) if cadvisor_snapshot else None
                if raw:
                    cpu_percent, memory, network = self.compute_metrics_from_cadvisor(c.name, raw)
                    info['cpu_percent'] = cpu_percent
                    info['memory'] = memory
                    info['network'] = network
                    info['metrics_source'] = 'cadvisor'
                else:
                    try:
                        stats = c.stats(stream=False)
                        info['cpu_percent'] = self.calculate_cpu(stats)
                        info['memory'] = self.calculate_memory(stats)
                        info['network'] = self.calculate_network(stats)
                        info['metrics_source'] = 'docker-stats'
                    except Exception as e:
                        info['metrics_error'] = str(e)

            containers.append(info)

        return containers

    def collect_host_metrics(self):
        """
        Метрики самого сервера, а не контейнеров на нём. Всё остальное в
        агенте смотрит только внутрь dockerd и слепо к состоянию хоста —
        а именно на хосте чаще всего случаются реальные инциденты: кончилось
        место на диске, память съедена процессами вне Docker и т.п.
        psutil читает это напрямую из /proc — без дополнительных процессов
        или сетевых вызовов, как и остальной сбор метрик в этом агенте.
        """
        try:
            # interval=0.5 — короткая блокирующая пауза для честного замера
            # (psutil сравнивает загрузку CPU до/после), а не для warm-up,
            # как с CPU контейнеров, которым сначала нужна отправная точка.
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

            # Как и в calculate_network() для контейнеров — суммарные счётчики
            # с момента загрузки хоста, а не мгновенная скорость. Скорость
            # при необходимости считается на стороне ядра/дашборда по дельте.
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
        containers = self.get_all_containers()
        return {
            'timestamp': datetime.utcnow().isoformat(),
            'agent': self.agent_name,
            'datacenter': self.datacenter,
            'server': self.server,
            'containers': containers,
            'host': self.collect_host_metrics()
        }

    # Действия, которые нас реально интересуют. Docker events сыплет
    # ещё десяток шумных типов (exec_create, exec_start и т.п.) —
    # их отбрасываем, иначе ядро захлебнётся мусором.
    INTERESTING_ACTIONS = {'start', 'die', 'oom', 'kill', 'stop', 'restart'}

    def watch_events(self):
        """
        Слушает поток событий демона Docker в отдельном потоке — не мешает
        основному циклу сбора метрик. Как только контейнер упал/убит по OOM/
        перезапустился — сообщение уходит в ядро сразу, а не через 10 секунд.
        """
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

                    event_payload = {
                        'agent': self.agent_name,
                        'datacenter': self.datacenter,
                        'server': self.server,
                        'event': {
                            'type': action,
                            'container': name,
                            'exit_code': attrs.get('exitCode'),
                            'timestamp': datetime.utcnow().isoformat()
                        }
                    }
                    self.send_event(event_payload)
            except Exception as e:
                # Поток событий Docker может оборваться (демон перезапустился,
                # сеть моргнула) — не даём агенту упасть, просто переподключаемся.
                print(f"Поток событий прервался, переподключение через 5с: {e}")
                time.sleep(5)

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
        print(f"DOCKER_HOST: {os.getenv('DOCKER_HOST', 'локальный сокет')}")
        print(f"Ядро: {self.collector_url}")

        # События — в фоновом потоке, не блокируют цикл сбора метрик ниже
        threading.Thread(target=self.watch_events, daemon=True).start()

        while True:
            try:
                data = self.collect()
                ok = self.send(data)
                status = "отправлено" if ok else "ОШИБКА ОТПРАВКИ"
                print(f"[{data['timestamp']}] {status} | контейнеров: {len(data['containers'])}")
            except Exception as e:
                print(f"Ошибка сбора метрик: {e}")

            time.sleep(self.interval)


if __name__ == '__main__':
    agent = MonitoringAgent()
    agent.run()