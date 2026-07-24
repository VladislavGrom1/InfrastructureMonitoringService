<div align="center">
  <h1>Infrastructure Monitoring Service</h1>
  <p><em>Сервис мониторинга и визуализации состояния ИТ-инфраструктуры учебного проекта</em></p>
</div>

```
Сервер ЦОД 1 ──agent──┐
Сервер ЦОД 2 ──agent──┼──HTTP──▶  core (Flask + SQLite)  ──▶  дашборд / API
Сервер ЦОД N ──agent──┘
```

## Содержание

- [Три части проекта](#три-части-проекта)
- [Структура репозитория](#структура-репозитория)
- [Быстрый старт: ядро](#быстрый-старт-ядро)
- [Тестовый стенд №1 — Docker-агенты в нескольких «ЦОД»](#тестовый-стенд-1--docker-агенты-в-нескольких-цод)
- [Тестовый стенд №2 — bare-metal (бинарник + systemd)](#тестовый-стенд-2--bare-metal-бинарник--systemd)
- [Компиляция бинарника агента](#компиляция-бинарника-агента)
- [Развёртывание агента на реальном сервере ЦОД](#развёртывание-агента-на-реальном-сервере-цод)
- [Конфигурация агента (.env)](#конфигурация-агента-env)
- [API ядра](#api-ядра)

## Три части проекта

Каждая часть — самостоятельный жизненный цикл, разворачивается и
обновляется независимо от остальных:

| Часть | Путь | Что это |
|---|---|---|
| **Ядро** | `core/` | Веб-сервис: приём метрик (`/ingest`, `/events`), SQLite, REST API, дашборд. Разворачивается один раз и живёт своей жизнью. |
| **Агент** | `agent/`, `agent-production-package/` | Код, который физически ставится на каждый сервер ЦОД: как Docker-контейнер (для тестового стенда/серверов с Docker) или как скомпилированный бинарник + systemd-служба (реальный сервер). |
| **Тестовые стенды** | `test-stand/` | Имитация нескольких серверов в нескольких ЦОД на одной машине — только для разработки и демонстрации. В реальном развёртывании этой части не существует вообще: `agent/` живёт сам по себе на настоящих серверах. |

Ядро и агенты (в любом варианте — Docker или бинарник) связывает только
сеть/URL (`COLLECTOR_URL`, `EVENTS_URL`) — так же, как в реальности ядро и
серверы ЦОД связаны сетевым адресом, а не общим docker-compose файлом или
общим репозиторием.

## Структура репозитория

```
InfrastructureMonitoringService/
├── core/                              # ЯДРО — поднимается независимо
│   ├── docker-compose.yml
│   ├── data/                          # том SQLite (не в git)
│   └── app/
│       ├── app.py                     # /ingest, /events, /api/*, дашборд
│       ├── db.py                      # SQLite: containers, metrics, events, hosts, алерты
│       ├── static/dashboard.html
│       ├── requirements.txt
│       └── Dockerfile
│
├── agent/                             # Код агента для Docker-варианта
│   │                                  # (используется тестовым стендом №1)
│   ├── agent.py                       # оркестратор: собирает, отправляет, слушает события
│   ├── workload_sources.py            # Уровень 1: Docker или процессы ОС
│   ├── metric_sources.py              # Уровень 2: cAdvisor / docker stats
│   ├── requirements.txt
│   ├── Dockerfile                     # для запуска агента как обычного контейнера
│   ├── envs/                          # .env-шаблоны и фикстуры
│   │   ├── moscow-server-*.env, piter-server-*.env   # для тестового стенда №1
│   │   ├── PRODUCTION-EXAMPLE.env                    # шаблон: реальный сервер с Docker
│   │   └── EXAMPLE-no-docker-server.env              # шаблон: реальный сервер без Docker
│   └── packaging/                     # сборка бинарника (используется тестовым стендом №2)
│       ├── build-binary.Dockerfile    # сборщик — Debian bullseye, glibc 2.31
│       ├── build.sh                   # запускает сборку → packaging/dist/
│       ├── monitoring-agent.service   # systemd-юнит
│       └── agent.env.example
│
├── agent-production-package/          # Самодостаточный пакет для продакшна —
│   │                                  # можно скопировать из репозитория отдельно,
│   │                                  # без остальных частей проекта
│   ├── agent.py / workload_sources.py / metric_sources.py
│   ├── requirements.txt
│   ├── build-binary.Dockerfile, build.sh, monitoring-agent.service
│   ├── PRODUCTION-EXAMPLE.env, EXAMPLE-no-docker-server.env
│   └── README.md                      # подробности этого пакета
│
├── test-stand/                        # ТЕСТОВЫЙ СТЕНД — независимый проект
│   ├── docker-compose.yml             # стенд №1: 4 dind-«сервера» в 2 «ЦОД»
│   ├── agent-envs/*.env               # .env фикстуры стенда №1 (с DOCKER_HOST на dind)
│   ├── servers/*/workload-compose.yml # нагрузка «внутри» каждого dind-сервера
│   └── bare-metal-server/             # стенд №2: один «настоящий» сервер
│       ├── Dockerfile                 # systemd + Docker Engine + агент-служба
│       ├── build.sh, docker-compose.yml
│       ├── agent.env, monitoring-agent.service, demo-workloads.service
│       └── dist/monitoring-agent      # бинарник (кладёт build.sh)
│
└── dev-shell.ps1                      # Linux-shell для .sh-скриптов на Windows без WSL
```

## Быстрый старт: ядро

Ядро нужно поднять один раз — оба тестовых стенда и все реальные агенты
шлют данные именно в него.

```bash
# 1. Общая внешняя сеть — один раз на машине
docker network create monitoring-net

# 2. Поднять ядро
cd core
docker compose up -d --build

# 3. Проверка
curl http://localhost:5000/health
# {"status": "alive"}
```

Дашборд — **http://localhost:5000**: сводка по ЦОД, активные алерты,
таблица контейнеров/процессов (клик открывает графики), сводные графики,
лента событий.

Конфигурация ядра — `core/.env` (создать при необходимости):
```
PORT=5000
RETENTION_DAYS=7
```

## Тестовый стенд №1 — Docker-агенты в нескольких «ЦОД»

Проверяет обычный (не бинарный) путь агента: `agent/Dockerfile`, python
запускается напрямую внутри контейнера. Имитирует 2 ЦОД по 2 сервера в
каждом через **Docker-in-Docker (dind)** — каждый «сервер» получает
изолированный собственный Docker Engine, а не просто помечается лейблом.

```bash
cd test-stand
docker compose up -d --build
```

Поднимутся:
- 4 dind-контейнера (`moscow-srv1-dind` … `piter-srv2-dind`) — по одному
  «серверу» в каждом из 2 ЦОД;
- демо-нагрузка внутри каждого (nginx/postgres/api/worker + traffic-gen +
  cAdvisor) — через сервисы `*-deploy`;
- 4 агента (образ собирается из `../agent`), каждый видит только свой dind
  (`DOCKER_HOST`, заданный в `agent-envs/*.env`) и раз в `INTERVAL` секунд
  шлёт данные в ядро.

Дайте стенду 20–30 секунд подняться полностью, затем проверьте:

```bash
# Лог одного из агентов
docker logs -f moscow-srv1-agent
# Агент запущен: moscow-srv1-agent (moscow/server-1)
# Источник рабочих единиц: docker
# Ядро: http://monitoring-core:5000/ingest
# [2026-07-14T12:00:00] отправлено | единиц: 4

# Данные дошли до ядра?
curl http://localhost:5000/debug/last
curl http://localhost:5000/api/containers
```

**Проверка изоляции серверов** — dind реально изолирует «серверы» друг от
друга, а не просто имитирует это лейблами:
```bash
docker exec moscow-srv1-dind docker ps    # только web1, web2, traffic-gen, cadvisor
docker exec moscow-srv2-dind docker ps    # только db1, cadvisor
```

**Проверка событий и переживания перезапуска dind** — у боевых сервисов
стоит `restart: unless-stopped`, демон сам возвращает их к жизни после
рестарта:
```bash
docker stop piter-srv1-dind
docker start piter-srv1-dind
sleep 5
docker exec piter-srv1-dind docker ps    # api1 уже здесь сам
```
`dead-worker2` (`piter-server-2`) — исключение специально, без
restart-политики, демонстрирует алерт «контейнер недоступен».

**Если dind падает с ошибкой `containerd`/`docker.pid`** — резкое убийство
`dind` оставляет зависшие pid-файлы. Текущий `command` в dind-сервисах сам
чистит их перед стартом, но на старых томах может понадобиться:
```bash
docker compose down -v
docker compose up -d --build
```

Остановка:
```bash
docker compose down            # штатно, через graceful stop
```

## Тестовый стенд №2 — bare-metal (бинарник + systemd)

Стенд №1 **не проверяет** путь «бинарник + systemd» — компиляцию агента в
один исполняемый файл и его установку как службы на голом сервере. Для
этого отдельный стенд `test-stand/bare-metal-server/`: контейнер,
устроенный изнутри как настоящий сервер ЦОД —

- полноценный **systemd** как PID 1 (а не голый процесс python);
- собственный **Docker Engine**, поднятый как `docker.service` — для
  демо-нагрузки этого «сервера»;
- скомпилированный **бинарник** `monitoring-agent`, установленный как
  `monitoring-agent.service`, читающий `/etc/monitoring-agent/agent.env` —
  ровно то, что окажется на реальном сервере после шагов из раздела
  [«Развёртывание на реальном сервере ЦОД»](#развёртывание-агента-на-реальном-сервере-цод).

Проверяет по факту: собирается ли бинарник, ставится ли служба, стартует
ли она вместе с сервером, видит ли локальный Docker через
`/var/run/docker.sock` без `DOCKER_HOST`, доходят ли данные до ядра.

Требует поднятого ядра и созданной сети `monitoring-net` (см. «Быстрый
старт: ядро»).

```bash
cd test-stand/bare-metal-server
sh build.sh              # компилирует бинарник + собирает образ
docker compose up -d
```

`build.sh` делает два шага: компилирует бинарник тем же `agent/packaging/build.sh`,
что и для настоящего сервера, копирует его вместе с `monitoring-agent.service`
в эту папку, и уже потом собирает образ `bare-metal-server`.

Контейнеру нужно 20–30 секунд, чтобы systemd поднял `docker.service`,
`demo-workloads.service` и `monitoring-agent.service` по очереди.

```bash
# Служба агента живая?
docker exec bare-metal-server systemctl status monitoring-agent

# Живой лог в реальном времени
docker exec bare-metal-server journalctl -u monitoring-agent -f

# Проверка конфигурации без запуска службы
docker exec bare-metal-server monitoring-agent --check-config

# Что видит локальный Docker Engine этого «сервера»
docker exec bare-metal-server docker ps

# Дошли ли данные до ядра
curl http://localhost:5000/api/containers | grep bare-metal
```

Ожидаемо в `docker ps` внутри контейнера: `web1`, `web2`, `traffic-gen`,
`load-gen` — то же самое агент должен показать в `/api/containers` под
`datacenter=bare-metal-dc`, `server=demo-srv1`.

```bash
docker compose down            # штатно останавливает через SIGRTMIN+3
docker compose up -d --build   # пересобрать после изменений в agent.py
```

При изменении кода агента обязательно заново прогнать `sh build.sh` —
`docker compose build` без предварительного `build.sh` использует то, что
уже лежит в `dist/`.

**Известные ограничения стенда:**
- Двойная вложенность Docker (внешний демон → privileged-контейнер →
  свой dockerd внутри) требует `privileged: true` и доступа к cgroup —
  как и `dind` в стенде №1. На части хостов (Windows/WSL2 с некоторыми
  версиями Docker Desktop) может понадобиться cgroup v1-совместимый режим
  — та же проблема и обходной путь, что и для dind выше.
- `cAdvisor` в этом стенде не разворачивается — только `docker-stats`,
  чтобы не усложнять образ ради демонстрации самого пути бинарник+systemd.
- `network-online.target` замаскирован в `Dockerfile` — внутри контейнера
  нет NetworkManager/systemd-networkd. На реальном сервере ЦОД такой
  правки не требуется.

## Компиляция бинарника агента

Для реального сервера ЦОД агент разворачивается **не как Docker-контейнер**,
а как самостоятельный бинарник под systemd — так он не зависит от Docker,
за которым следит: если демон Docker на сервере упадёт целиком,
контейнеризованный агент упал бы вместе с ним и не смог бы об этом
сообщить, а системный процесс продолжит работать (при
`WORKLOAD_SOURCE=docker` он честно залогирует ошибки сбора данных и сам
восстановится, как только Docker поднимется обратно; при
`WORKLOAD_SOURCE=process` Docker вообще не требуется).

Инструменты сборки лежат в двух местах с одинаковым содержимым и назначением:
- `agent/packaging/` — используется тестовым стендом №2;
- `agent-production-package/` — самодостаточная копия, которую можно
  забрать из репозитория отдельно, без остального проекта, и увезти на
  сборочную машину.

Для реального развёртывания удобнее `agent-production-package/` — берите
эту папку целиком.

### Предпосылки

- **Машина для сборки**: любой Linux/macOS/Windows с установленным
  Docker. Сама сборка идёт внутри Linux-контейнера — ОС снаружи не важна.
  PyInstaller не кросс-компилирует, поэтому собирать нужно именно так, а
  не запуском `pyinstaller` напрямую на Windows/macOS.
- **Целевой сервер**: Linux с systemd. Сборщик закреплён на
  `python:3.11-slim-bullseye` (glibc 2.31) — она обратно совместима
  практически со всеми актуальными дистрибутивами (Ubuntu 20.04+,
  Debian 11+, RHEL 8+ и новее): бинарник со старой glibc запускается на
  системе с новой, но не наоборот. Если в парке есть что-то ещё старше
  (RHEL 7/CentOS 7, glibc 2.17) — замените базовый образ в
  `build-binary.Dockerfile` на `quay.io/pypa/manylinux2014_x86_64` (см.
  комментарий в самом файле).

### Шаг 1 — собрать

```bash
cd agent-production-package
sh build.sh
```

(либо `cd agent/packaging && sh build.sh` — эквивалентно)

`build.sh` сам собирает Linux-контейнер по `build-binary.Dockerfile`
(PyInstaller `--onefile`), вытаскивает готовый файл и кладёт его в
`dist/monitoring-agent` — самостоятельный исполняемый файл под Linux x86_64,
не требующий системного Python на целевом сервере.

Пересобирать нужно при любом изменении `agent.py` / `workload_sources.py` /
`metric_sources.py`.

### На Windows без WSL/Git Bash

`dev-shell.ps1` в корне проекта открывает Linux-оболочку с Docker CLI
внутри, говорящую с тем же движком Docker Desktop, что и обычный `docker`
из PowerShell (Docker-outside-of-Docker — контейнер не поднимает свой
демон, а монтирует хостовый `docker.sock`). Внутри неё `.sh`-скрипты
запускаются как есть:

```powershell
.\dev-shell.ps1
```
```sh
cd agent-production-package && sh build.sh
exit
```

## Развёртывание агента на реальном сервере ЦОД

Требования к сети: сервер должен доставать по HTTP(S) до
`COLLECTOR_URL`/`EVENTS_URL` ядра мониторинга. Ядро — не часть этого
пакета, разворачивается отдельно (см. «Быстрый старт: ядро»).

### Шаг 1 — выбрать и подготовить конфигурацию сервера

Два готовых шаблона — разница только в `WORKLOAD_SOURCE`:

- **`PRODUCTION-EXAMPLE.env`** — сервер с Docker. Контейнеры мониторятся
  через Docker API; `METRICS_SOURCES=cadvisor,docker-stats` — сначала
  cAdvisor (если развёрнут рядом на этом же сервере), при сбое откат на
  штатный `docker stats()`.
- **`EXAMPLE-no-docker-server.env`** — сервер без Docker вообще. Вместо
  контейнеров мониторятся процессы ОС по маске имени (`PROCESS_MATCH`).

```bash
cp agent-production-package/PRODUCTION-EXAMPLE.env my-server.env
```

Обязательно поменяйте минимум: `DATACENTER`, `SERVER`, `AGENT_NAME`,
`COLLECTOR_URL`, `EVENTS_URL`. Для сервера с Docker, но без cAdvisor рядом
— уберите `cadvisor` из `METRICS_SOURCES`, оставив только `docker-stats`.

### Шаг 2 — скопировать всё на сервер

```bash
scp agent-production-package/dist/monitoring-agent user@server:/tmp/monitoring-agent
scp my-server.env user@server:/tmp/agent.env
scp agent-production-package/monitoring-agent.service user@server:/tmp/monitoring-agent.service
```

### Шаг 3 — установить

```bash
ssh user@server

sudo mv /tmp/monitoring-agent /usr/local/bin/monitoring-agent
sudo chmod +x /usr/local/bin/monitoring-agent

sudo mkdir -p /etc/monitoring-agent
sudo mv /tmp/agent.env /etc/monitoring-agent/agent.env

sudo mv /tmp/monitoring-agent.service /etc/systemd/system/monitoring-agent.service
```

### Шаг 4 — проверить конфигурацию ДО включения службы

Опечатка вроде `WORKLOAD_SOURCE=dcoker` без явной проверки тихо
откатится на значение по умолчанию с предупреждением, легко теряющимся
среди `journalctl`. Проверка не подключается ни к Docker, ни к ядру:

```bash
sudo sh -c 'set -a; . /etc/monitoring-agent/agent.env; set +a; /usr/local/bin/monitoring-agent --check-config'
```

Ожидаемый вывод при корректном конфиге — `Конфигурация корректна.`, код
выхода `0`. При ошибке — список конкретных проблем и код выхода `1`,
удобно встраивать в CI/deploy-скрипт как gate перед `enable`.

### Шаг 5 — включить службу

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now monitoring-agent
```

### Шаг 6 — проверить, что всё работает

```bash
systemctl status monitoring-agent
journalctl -u monitoring-agent -f
```

Ожидаемый лог:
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

### Обновление агента на сервере

Пересборка бинарника не требует переустановки службы — только замену
файла и рестарт:
```bash
# на машине сборки
cd agent-production-package && sh build.sh

# на сервере
scp dist/monitoring-agent user@server:/tmp/monitoring-agent
ssh user@server 'sudo systemctl stop monitoring-agent && \
  sudo mv /tmp/monitoring-agent /usr/local/bin/monitoring-agent && \
  sudo chmod +x /usr/local/bin/monitoring-agent && \
  sudo systemctl start monitoring-agent'
```

Изменение конфигурации (не кода) — пересборка не нужна:
```bash
ssh user@server sudo nano /etc/monitoring-agent/agent.env
ssh user@server sudo systemctl restart monitoring-agent
```

### Добавление нового сервера в мониторинг

1. Скопировать `PRODUCTION-EXAMPLE.env` (или `EXAMPLE-no-docker-server.env`).
2. Поменять `DATACENTER`/`SERVER`/`AGENT_NAME`.
3. Повторить шаги 2–6. Ни строчки кода менять не нужно — весь выбор
   поведения агента живёт в `.env`.

### О безопасности

- `agent.env` не содержит секретов в текущих шаблонах, но если добавите
  туда токен авторизации к ядру — держите права `600` и владельца root
  на файл (`chmod 600 /etc/monitoring-agent/agent.env`).
- `monitoring-agent.service` уже включает `NoNewPrivileges=true`. Если
  `WORKLOAD_SOURCE=process` (Docker не используется вовсе) — можно
  дополнительно запускать агента от непривилегированного пользователя
  через `User=`/`Group=` в юните; при `WORKLOAD_SOURCE=docker` доступ к
  `docker.sock`, как правило, требует либо root, либо членства в группе
  `docker`.
- `COLLECTOR_URL`/`EVENTS_URL` в реальном ЦОД должны быть `https://`, а
  не `http://` — в тестовых стендах это `http`, потому что трафик не
  выходит за пределы Docker-сети.

## Конфигурация агента (.env)

Оба варианта запуска (Docker-контейнер и бинарник под systemd) читают
одинаковый набор переменных функцией `os.getenv()` — формат `.env`
идентичен независимо от того, пришли переменные через `env_file:` в
docker-compose или через `EnvironmentFile=` в systemd.

```
DATACENTER=moscow                # обязательное
SERVER=server-1                  # обязательное
AGENT_NAME=moscow-srv1-agent     # обязательное
WORKLOAD_SOURCE=docker           # docker | process
DOCKER_HOST=tcp://...:2375       # только для тестового стенда №1 (dind); пусто на реальном сервере
METRICS_SOURCES=cadvisor,docker-stats   # только для WORKLOAD_SOURCE=docker
CADVISOR_URL=http://localhost:8080/metrics
PROCESS_MATCH=nginx,postgres     # только для WORKLOAD_SOURCE=process
COLLECTOR_URL=http://monitoring-core:5000/ingest   # обязательное
EVENTS_URL=http://monitoring-core:5000/events
INTERVAL=10
```

### Уровень 1 — `WORKLOAD_SOURCE`: что вообще мониторим на сервере

- `docker` (по умолчанию) — контейнеры через Docker API.
- `process` — обычные процессы ОС через `psutil`, для серверов ЦОД без
  Docker вообще.

Реализация — `agent/workload_sources.py`: `DockerWorkloadSource` и
`ProcessWorkloadSource` за общим интерфейсом `WorkloadSource`. Новый
runtime (containerd напрямую, CRI-O) — один класс и одна строка в
`WORKLOAD_SOURCE_REGISTRY`.

### Уровень 2 — `METRICS_SOURCES`: чем собирать метрики (только для `docker`)

Порядок через запятую — порядок попыток, `docker-stats` всегда доступен
как последний рубеж. Реализация — `agent/metric_sources.py`,
`METRIC_SOURCE_REGISTRY` + `build_metric_source_from_env()`.

Оба уровня настраиваются независимо и только через `.env` — код
`agent.py` не меняется вообще.

### Проверка конфигурации без запуска

```bash
monitoring-agent --check-config
```
Проверяет `WORKLOAD_SOURCE`, `METRICS_SOURCES` и обязательные поля без
подключения к Docker или ядру.

## API ядра

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/ingest` | приём снапшота метрик от агента |
| POST | `/events` | приём события жизненного цикла (start/die/oom/kill/restart) |
| GET | `/health` | health-check |
| GET | `/debug/last` | последние снапшоты, дошедшие до ядра (без БД) |
| GET | `/api/containers` | последнее известное состояние всех контейнеров/процессов |
| GET | `/api/alerts` | активные алерты (пороги CPU/RAM, недоступность), считаются на лету |
| GET | `/api/events` | последние события жизненного цикла |
| GET | `/api/metrics/<datacenter>/<server>/<name>?minutes=30` | история метрик конкретного контейнера |
| GET | `/api/hosts` | последнее известное состояние серверов (CPU/память/диск хоста) |
| GET | `/api/host-metrics/<datacenter>/<server>?minutes=30` | история метрик хоста |
| GET | `/` | дашборд |

Примеры:
```bash
curl http://localhost:5000/api/containers
curl http://localhost:5000/api/alerts
curl "http://localhost:5000/api/metrics/moscow/server-1/moscow-srv1-web1-1?minutes=30"

# Заглянуть в саму БД
docker exec monitoring-core sqlite3 /app/data/monitoring.db \
  "SELECT name, cpu_percent, network_rx_mb FROM metrics m JOIN containers c ON c.key = m.container_key ORDER BY m.id DESC LIMIT 10;"
```
