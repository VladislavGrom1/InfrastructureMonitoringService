# Агент мониторинга — production-пакет (бинарник + systemd)

Всё необходимое, чтобы скомпилировать агента в один исполняемый файл и
развернуть его на реальном сервере ЦОД как systemd-службу — без Docker
вокруг самого агента (Docker нужен только чтобы этот бинарник **собрать**,
на целевом сервере он не требуется, если `WORKLOAD_SOURCE=process`).

Это не тестовый стенд — здесь нет dind, нет демо-нагрузки, нет
docker-compose. Только код, шаблоны конфигурации и инструменты сборки,
которые реально едут в прод.

## Структура пакета

```
agent-production-package/
├── README.md                        # этот файл
├── agent.py                          # оркестратор — точка входа
├── workload_sources.py               # Уровень 1: Docker или процессы ОС
├── metric_sources.py                 # Уровень 2: cAdvisor или docker stats
├── requirements.txt
├── envs/
│   ├── PRODUCTION-EXAMPLE.env        # шаблон для сервера С Docker
│   └── EXAMPLE-no-docker-server.env  # шаблон для сервера БЕЗ Docker
└── packaging/
    ├── build-binary.Dockerfile       # сборщик (Debian bullseye, glibc 2.31)
    ├── build.sh                      # запускает сборку
    ├── monitoring-agent.service      # systemd-юнит
    └── dist/                         # сюда build.sh положит бинарник (не в git)
```

## Предпосылки

- **Машина для сборки**: любой Linux/macOS/Windows с установленным Docker.
  Сама сборка идёт внутри Linux-контейнера — не важно, какая ОС снаружи.
  PyInstaller не кросс-компилирует, поэтому собирать нужно именно так, а
  не запуском `pyinstaller` напрямую на Windows/macOS.
- **Целевой сервер**: Linux с systemd. glibc сборщика (Debian bullseye,
  2.31) обратно совместима практически со всеми актуальными
  дистрибутивами (Ubuntu 20.04+, Debian 11+, RHEL 8+ и новее) — бинарник
  со старой glibc запускается на системах с новой, но не наоборот. Если
  у вас в парке есть что-то ещё более старое (RHEL 7 / CentOS 7,
  glibc 2.17) — замените базовый образ в `build-binary.Dockerfile` на
  `quay.io/pypa/manylinux2014_x86_64` (см. комментарий в самом файле).
- **Сеть**: сервер должен доставать по HTTP(S) до `COLLECTOR_URL`/`EVENTS_URL`
  ядра мониторинга. Ядро — не часть этого пакета, разворачивается отдельно.

## Шаг 1 — собрать бинарник

```bash
cd agent-production-package/packaging
sh build.sh
```

Результат — `agent-production-package/packaging/dist/monitoring-agent`,
самостоятельный исполняемый файл под Linux x86_64. Пересобирать нужно
при любом изменении `agent.py`/`workload_sources.py`/`metric_sources.py`.

## Шаг 2 — выбрать и подготовить конфигурацию сервера

Два готовых шаблона в `envs/` — разница только в `WORKLOAD_SOURCE`:

- **`PRODUCTION-EXAMPLE.env`** — сервер с Docker. Контейнеры мониторятся
  через Docker API; `METRICS_SOURCES=cadvisor,docker-stats` — сначала
  пробуем cAdvisor (если развёрнут рядом на этом же сервере), при сбое
  откатываемся на штатный `docker stats()`.
- **`EXAMPLE-no-docker-server.env`** — сервер без Docker вообще. Вместо
  контейнеров мониторятся процессы ОС по маске имени (`PROCESS_MATCH`).

Скопируйте нужный шаблон и отредактируйте под конкретный сервер:

```bash
cp envs/PRODUCTION-EXAMPLE.env my-server.env
```

Обязательно поменяйте как минимум: `DATACENTER`, `SERVER`, `AGENT_NAME`,
`COLLECTOR_URL`, `EVENTS_URL`. Для сервера с Docker и без cAdvisor рядом —
уберите `cadvisor` из `METRICS_SOURCES`, оставив только `docker-stats`.

## Шаг 3 — скопировать всё на сервер

```bash
scp packaging/dist/monitoring-agent user@server:/tmp/monitoring-agent
scp my-server.env user@server:/tmp/agent.env
scp packaging/monitoring-agent.service user@server:/tmp/monitoring-agent.service
```

## Шаг 4 — установить на сервере

```bash
ssh user@server

sudo mv /tmp/monitoring-agent /usr/local/bin/monitoring-agent
sudo chmod +x /usr/local/bin/monitoring-agent

sudo mkdir -p /etc/monitoring-agent
sudo mv /tmp/agent.env /etc/monitoring-agent/agent.env

sudo mv /tmp/monitoring-agent.service /etc/systemd/system/monitoring-agent.service
```

## Шаг 5 — проверить конфигурацию ДО включения службы

Опечатка вроде `WORKLOAD_SOURCE=dcoker` без явной проверки тихо
откатится на значение по умолчанию с предупреждением, легко теряющимся
среди `journalctl`. Проверка не подключается ни к Docker, ни к ядру:

```bash
sudo sh -c 'set -a; . /etc/monitoring-agent/agent.env; set +a; /usr/local/bin/monitoring-agent --check-config'
```

Ожидаемый вывод при корректном конфиге — `Конфигурация корректна.`,
код выхода `0`. При ошибке — список конкретных проблем и код выхода `1`,
такой вызов удобно встроить в CI/deploy-скрипт как gate перед `enable`.

## Шаг 6 — включить службу

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now monitoring-agent
```

## Шаг 7 — проверить, что всё работает

```bash
systemctl status monitoring-agent
journalctl -u monitoring-agent -f
```

В логе должно быть видно (буферизация вывода и обработчик `SIGTERM`
настроены явно в `agent.py` — строки долетают до `journalctl -f` в
реальном времени, а не оседают в буфере):

```
Агент запущен: <AGENT_NAME> (<DATACENTER>/<SERVER>)
Источник рабочих единиц: docker
Ядро: https://monitoring.company.ru/ingest
[...] отправлено | единиц: N
```

Со стороны ядра — что данные реально дошли:

```bash
curl https://monitoring.company.ru/api/containers | grep <SERVER>
```

## Обновление агента на сервере

Пересборка бинарника не требует переустановки службы — только замену
файла и рестарт:

```bash
# на машине сборки
cd packaging && sh build.sh

# на сервере
scp dist/monitoring-agent user@server:/tmp/monitoring-agent
ssh user@server 'sudo systemctl stop monitoring-agent && \
  sudo mv /tmp/monitoring-agent /usr/local/bin/monitoring-agent && \
  sudo chmod +x /usr/local/bin/monitoring-agent && \
  sudo systemctl start monitoring-agent'
```

Изменение конфигурации (не кода) — ещё проще, пересборка не нужна:

```bash
ssh user@server sudo nano /etc/monitoring-agent/agent.env
ssh user@server sudo systemctl restart monitoring-agent
```

## Добавление нового сервера в мониторинг

1. Скопировать `envs/PRODUCTION-EXAMPLE.env` (или `EXAMPLE-no-docker-server.env`).
2. Поменять `DATACENTER`/`SERVER`/`AGENT_NAME`.
3. Повторить шаги 3–7. Ни строчки кода менять не нужно — весь выбор
   поведения агента живёт в `.env`.

## Диагностика

**Служба падает сразу после старта с ошибкой вида
`version 'GLIBC_2.XX' not found`** — бинарник собран на более новой glibc,
чем на сервере (glibc обратно совместима, но не вперёд). Пересоберите на
машине с Docker, используя именно `build-binary.Dockerfile` из этого
пакета (образ там жёстко закреплён на Debian bullseye) — не подменяйте
базовый образ на что-то более новое или плавающий тег вроде
`python:3.11-slim` без указания релиза.

**`systemctl status` показывает `activating (auto-restart)` в цикле** —
почти всегда `--check-config` (шаг 5) уже указал бы на причину. Если
конфигурация проходит проверку, а служба всё равно не стартует — смотрите
полный вывод `journalctl -u monitoring-agent -n 50` без `-f`.

**Агент запущен, но `единиц: 0` в логе** — при `WORKLOAD_SOURCE=docker`
проверьте, что сервис-аккаунт, под которым работает systemd (по
умолчанию root), реально видит `/var/run/docker.sock`. При
`WORKLOAD_SOURCE=process` — что `PROCESS_MATCH` действительно матчит
имена/командные строки нужных процессов (`ps aux | grep <часть имени>`
на самом сервере).

**Демон Docker на сервере упал целиком** — ради устойчивости именно к
этому сценарию бинарник и разворачивается как systemd-служба, а не
Docker-контейнер: агент не падает вместе с демоном, честно логирует
ошибки сбора данных в цикле и сам восстанавливается, как только Docker
поднимется обратно — без вмешательства и без перезапуска самой службы
агента.

## О безопасности

- `agent.env` не содержит секретов в текущих шаблонах, но если
  добавите туда токен авторизации к ядру — держите права `600` и
  владельца root на файл (`chmod 600 /etc/monitoring-agent/agent.env`).
- `monitoring-agent.service` уже включает `NoNewPrivileges=true`.
  Если на сервере `WORKLOAD_SOURCE=process` (Docker не используется
  вовсе) — можно дополнительно запускать агента от отдельного
  непривилегированного пользователя вместо root через `User=`/`Group=`
  в юните; при `WORKLOAD_SOURCE=docker` доступ к `docker.sock`, как
  правило, требует либо root, либо членства в группе `docker`.
- `COLLECTOR_URL`/`EVENTS_URL` в реальном ЦОД должны быть `https://`,
  а не `http://` — в тестовом стенде это `http`, потому что трафик не
  выходит за пределы Docker-сети, на реальной сети между серверами и
  ядром это уже не так.
