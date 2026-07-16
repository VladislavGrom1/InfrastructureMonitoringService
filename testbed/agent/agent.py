import docker
import os
import time
import threading
import requests
from datetime import datetime

class MonitoringAgent:
    def __init__(self):
        self.datacenter = os.getenv('DATACENTER', 'unknown')
        self.server = os.getenv('SERVER', 'unknown')
        self.agent_name = os.getenv('AGENT_NAME', 'agent')
        self.collector_url = os.getenv('COLLECTOR_URL', 'http://monitoring-core:5000/ingest')
        self.events_url = os.getenv('EVENTS_URL', 'http://monitoring-core:5000/events')
        self.interval = int(os.getenv('INTERVAL', 10))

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

    def get_all_containers(self):
        containers = []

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
                try:
                    stats = c.stats(stream=False)
                    info['cpu_percent'] = self.calculate_cpu(stats)
                    info['memory'] = self.calculate_memory(stats)
                    info['network'] = self.calculate_network(stats)
                except Exception as e:
                    info['metrics_error'] = str(e)

            containers.append(info)

        return containers

    def collect(self):
        containers = self.get_all_containers()
        return {
            'timestamp': datetime.utcnow().isoformat(),
            'agent': self.agent_name,
            'datacenter': self.datacenter,
            'server': self.server,
            'containers': containers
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
