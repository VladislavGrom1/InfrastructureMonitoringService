"""
Источники метрик контейнеров — реализация паттерна "адаптер".

Задание требует "простой настройки источников данных" — это означает,
что агент не должен быть жёстко привязан к одному конкретному способу
получения метрик. Docker API, cAdvisor, будущий containerd-клиент или
что угодно ещё — для агента это должно быть взаимозаменяемым модулем
за одним и тем же интерфейсом.

Все источники соблюдают контракт:
  - collect(docker_client) -> dict[container_name, RawMetrics] | None
  - RawMetrics: {'cpu_percent': float, 'memory': dict, 'network': dict}
  - None означает "источник недоступен сейчас" — тогда агент откатывается
    на следующий источник в цепочке (см. FallbackMetricSource).

Чтобы добавить новый источник (например, под другой container runtime):
  1. Отнаследоваться от MetricSource и реализовать collect().
  2. Зарегистрировать имя в metric_source_from_env().
Больше нигде в agent.py ничего менять не нужно.
"""

import time
import requests
from prometheus_client.parser import text_string_to_metric_families


class MetricSource:
    """Базовый интерфейс источника метрик контейнеров одного сервера."""

    #: Имя, которое попадёт в info['metrics_source'] — видно в БД/дашборде,
    #: откуда реально пришли данные по каждому контейнеру.
    name = "base"

    def collect(self, docker_client):
        """
        Возвращает {container_name: {'cpu_percent', 'memory', 'network'}}
        или None, если источник сейчас недоступен/не даёт годных данных.
        Не бросает исключения наружу — сама решает, что считать сбоем.
        """
        raise NotImplementedError


class DockerStatsSource(MetricSource):
    """
    Базовый источник — всегда доступен, если доступен сам Docker API.
    Дёргает docker stats() отдельно на каждый контейнер: медленнее, чем
    cAdvisor одним запросом, зато не требует ничего сверх Docker Engine.
    Годится как источник по умолчанию и как последний узел отката в цепочке.
    """

    name = "docker-stats"

    def collect(self, docker_client):
        result = {}
        for c in docker_client.containers.list(all=True):
            if c.status != 'running':
                continue
            try:
                stats = c.stats(stream=False)
            except Exception:
                continue
            result[c.name] = {
                'cpu_percent': self._cpu(stats),
                'memory': self._memory(stats),
                'network': self._network(stats),
            }
        return result

    @staticmethod
    def _cpu(stats):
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

    @staticmethod
    def _memory(stats):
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

    @staticmethod
    def _network(stats):
        rx = tx = 0.0
        for iface in stats.get('networks', {}).values():
            rx += iface.get('rx_bytes', 0)
            tx += iface.get('tx_bytes', 0)
        return {'rx_mb': round(rx / 1024 / 1024, 3), 'tx_mb': round(tx / 1024 / 1024, 3)}


class CadvisorSource(MetricSource):
    """
    Один HTTP-запрос даёт метрики по ВСЕМ контейнерам сервера сразу —
    быстрее, чем DockerStatsSource, но требует отдельно поднятого cAdvisor
    рядом с агентом на этом же сервере (см. CADVISOR_URL в .env).
    """

    name = "cadvisor"

    _WANTED = {
        'container_cpu_usage_seconds_total',
        'container_memory_usage_bytes',
        'container_spec_memory_limit_bytes',
        'container_network_receive_bytes_total',
        'container_network_transmit_bytes_total',
    }

    def __init__(self, url):
        self.url = url
        self._prev_cpu = {}  # cAdvisor отдаёт накопленные секунды, не готовый процент

    def collect(self, docker_client):
        raw = self._fetch_raw()
        if raw is None:
            return None

        result = {}
        now = time.time()
        for name, r in raw.items():
            # В некоторых окружениях (вложенный dind поверх WSL2/Windows,
            # где делегирование cgroup v2 контроллеров неполное) cAdvisor
            # физически не может прочитать память контейнера и всегда
            # отдаёт по ней 0 — при этом CPU и сеть у него читаются честно
            # через отдельные, не завязанные на memory-контроллер, файлы.
            # Раньше здесь браковался результат целиком из-за нулевой
            # памяти — правильнее взять то, что реально работает, и
            # оставить недостающее (память) для докрутки через docker
            # stats() в get_all_containers().
            if r['cpu_seconds'] <= 0 and r['rx_bytes'] <= 0 and r['tx_bytes'] <= 0:
                continue  # от cAdvisor вообще ничего полезного не пришло
            result[name] = self._compute(name, r, now)

        return result if result else None

    def _fetch_raw(self):
        try:
            resp = requests.get(self.url, timeout=5)
            resp.raise_for_status()
        except requests.RequestException as e:
            print(f"cAdvisor недоступен: {e}")
            return None

        per_container = {}

        def bucket(name):
            return per_container.setdefault(name, {
                'cpu_seconds': 0.0, 'mem_bytes': 0.0, 'mem_limit': 0.0,
                'rx_bytes': 0.0, 'tx_bytes': 0.0
            })

        try:
            for family in text_string_to_metric_families(resp.text):
                # Фильтруем по sample.name, а не family.name — parser обрезает
                # суффикс "_total" у counter-метрик в family.name, а cAdvisor
                # его не использует так, как ожидает prometheus_client.
                for sample in family.samples:
                    if sample.name not in self._WANTED:
                        continue
                    name = sample.labels.get('name')
                    if not name:
                        continue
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

    def _compute(self, name, raw, now):
        cpu_percent = 0.0
        prev = self._prev_cpu.get(name)
        if prev:
            prev_time, prev_cpu = prev
            dt = now - prev_time
            if dt > 0:
                cpu_percent = round((raw['cpu_seconds'] - prev_cpu) / dt * 100, 1)
        self._prev_cpu[name] = (now, raw['cpu_seconds'])

        memory = {'usage_mb': round(raw['mem_bytes'] / 1024 / 1024, 1), 'limit_mb': 0.0, 'percent': 0.0}
        if 0 < raw['mem_limit'] < 1e15:  # "безлимитный" контейнер отдаёт ~2^63 — процент не считаем
            memory['limit_mb'] = round(raw['mem_limit'] / 1024 / 1024, 1)
            memory['percent'] = round(raw['mem_bytes'] / raw['mem_limit'] * 100, 1)

        network = {
            'rx_mb': round(raw['rx_bytes'] / 1024 / 1024, 3),
            'tx_mb': round(raw['tx_bytes'] / 1024 / 1024, 3)
        }

        result = {'cpu_percent': cpu_percent, 'memory': memory, 'network': network}
        # Сигнал агенту: память отсюда не читается (cgroup v2 не даёт доступа
        # в этом окружении) — пусть добирает её через docker stats().
        if raw['mem_bytes'] <= 0:
            result['memory_unreliable'] = True
        return result


class FallbackMetricSource(MetricSource):
    """
    Пробует источники по очереди и берёт результат первого, который
    вернул хоть что-то. Реализует ту самую "простую настройку источников" —
    порядок и состав цепочки задаются один раз при создании агента,
    остальной код агента о выборе источника не знает вообще ничего.
    """

    def __init__(self, sources):
        self.sources = sources
        self.name = "+".join(s.name for s in sources)

    def collect(self, docker_client):
        for source in self.sources:
            result = source.collect(docker_client)
            if result:
                return result, source.name
        return {}, None


def metric_source_from_env(cadvisor_url: str):
    """
    Оставлен для обратной совместимости — оборачивает build_metric_source
    с поведением по умолчанию (cadvisor первым, если задан URL, иначе только
    docker-stats). Новый код должен использовать build_metric_source(names)
    напрямую с явным списком из METRICS_SOURCES.
    """
    names = ['cadvisor', 'docker-stats'] if cadvisor_url else ['docker-stats']
    return build_metric_source(names, cadvisor_url=cadvisor_url)


# Реестр: единственное место, которое знает про конкретные классы.
# Добавление нового источника метрик — это одна строка здесь и один класс
# выше, без изменений где-либо ещё.
METRIC_SOURCE_REGISTRY = {
    'docker-stats': lambda cadvisor_url: DockerStatsSource(),
    'cadvisor': lambda cadvisor_url: CadvisorSource(cadvisor_url) if cadvisor_url else None,
}


def build_metric_source(names: list, cadvisor_url: str = None):
    """
    Строит цепочку источников метрик по явному, упорядоченному списку имён —
    это и есть "простая настройка источников данных" из задания: пользователь
    сам решает, что и в каком порядке пробовать, через переменную окружения
    METRICS_SOURCES, без единой правки кода.

    Пример: METRICS_SOURCES=cadvisor,docker-stats — сначала cAdvisor, при
    сбое откат на docker stats(). METRICS_SOURCES=docker-stats — только
    штатный Docker API, cAdvisor вообще не используется.
    """
    sources = []
    for name in names:
        name = name.strip()
        builder = METRIC_SOURCE_REGISTRY.get(name)
        if builder is None:
            print(f"[metric_sources] неизвестный источник метрик '{name}', пропускаю. "
                  f"Доступные: {list(METRIC_SOURCE_REGISTRY)}")
            continue
        instance = builder(cadvisor_url)
        if instance is None:
            print(f"[metric_sources] источник '{name}' запрошен, но не может быть "
                  f"создан (например, cadvisor без CADVISOR_URL) — пропускаю")
            continue
        sources.append(instance)

    if not sources:
        print("[metric_sources] ни один источник метрик не сконфигурирован, "
              "использую docker-stats по умолчанию")
        sources = [DockerStatsSource()]

    return FallbackMetricSource(sources)


def build_metric_source_from_env():
    """Читает METRICS_SOURCES и CADVISOR_URL из окружения агента."""
    import os
    raw = os.getenv('METRICS_SOURCES', '').strip()
    cadvisor_url = os.getenv('CADVISOR_URL', '').strip() or None
    names = [n for n in raw.split(',') if n.strip()] if raw else ['docker-stats']
    return build_metric_source(names, cadvisor_url=cadvisor_url)


def validate_metrics_sources_env():
    """
    Строгая проверка METRICS_SOURCES без побочных эффектов — не создаёт
    никаких реальных источников, только сверяет имена с реестром. Нужна
    для режима `agent.py --check-config`: на реальном сервере, запущенном
    через systemd, опечатка в .env иначе тихо откатится на значение по
    умолчанию с предупреждением, легко теряющимся в journalctl.

    Возвращает список строк-проблем; пустой список = конфигурация корректна.
    """
    import os
    problems = []
    raw = os.getenv('METRICS_SOURCES', '').strip()
    cadvisor_url = os.getenv('CADVISOR_URL', '').strip() or None
    names = [n.strip() for n in raw.split(',') if n.strip()] if raw else ['docker-stats']

    for name in names:
        if name not in METRIC_SOURCE_REGISTRY:
            problems.append(f"METRICS_SOURCES: неизвестный источник '{name}'. "
                             f"Доступные: {list(METRIC_SOURCE_REGISTRY)}")
        elif name == 'cadvisor' and not cadvisor_url:
            problems.append("METRICS_SOURCES включает 'cadvisor', но CADVISOR_URL не задан")

    return problems
