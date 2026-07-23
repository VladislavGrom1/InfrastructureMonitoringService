# bare-metal-server — тестовый стенд для пути "бинарник + systemd"

## Зачем это отдельно от остального test-stand

Остальной `test-stand/` (см. `../docker-compose.yml`) проверяет
Docker-вариант агента: `agent/Dockerfile`, обычный контейнер, python
запускается напрямую внутри него. Это НЕ проверяет то, что описано в
`../../agent/packaging/README.md` — компиляцию в один исполняемый файл и
установку его как systemd-службы на голом сервере.

`bare-metal-server/` — контейнер, который изнутри устроен как настоящий
сервер ЦОД:
- полноценный **systemd** как PID 1 (а не голый процесс python)
- свой **Docker Engine**, поднятый как `docker.service` — для собственных
  workload-контейнеров этого "сервера" (nginx, генераторы нагрузки)
- скомпилированный **бинарник** `monitoring-agent`, установленный как
  `monitoring-agent.service`, читающий `/etc/monitoring-agent/agent.env` —
  ровно то же самое, что оказалось бы на реальном сервере после
  выполнения шагов из `packaging/README.md`

Проверяет по факту: собирается ли бинарник, ставится ли служба, стартует
ли она вместе с сервером, видит ли она локальный Docker через
`/var/run/docker.sock` без `DOCKER_HOST`, и доходят ли данные до ядра.

## Структура

```
bare-metal-server/
├── Dockerfile                 # systemd + Docker Engine + агент как служба
├── build.sh                   # компилирует бинарник и собирает образ
├── monitoring-agent.service   # копия из ../../agent/packaging/ (кладёт build.sh)
├── agent.env                  # конфигурация ЭТОГО тестового "сервера"
├── demo-workloads.service     # юнит, поднимающий демо-нагрузку при старте
├── start-demo-workloads.sh    # nginx x2 + traffic-gen + load-gen через docker run
└── dist/monitoring-agent      # бинарник (кладёт build.sh, не в git)
```

## Сборка и запуск

```bash
cd test-stand/bare-metal-server
sh build.sh              # компилирует бинарник + собирает образ
docker compose up -d
```

`build.sh` делает два шага: компилирует бинарник через
`agent/packaging/build.sh` (тот же самый бинарник, что и для настоящего
сервера), копирует его вместе с `monitoring-agent.service` в этот каталог,
и уже потом собирает образ `bare-metal-server`.

Сеть `monitoring-net` должна существовать заранее (см. корневой README) и
ядро (`core/`) должно быть уже поднято — иначе агенту некуда слать данные.

## Проверка

Контейнеру нужно 20-30 секунд, чтобы systemd поднял docker.service,
demo-workloads.service и monitoring-agent.service по очереди.

```bash
# Служба агента живая?
docker exec bare-metal-server systemctl status monitoring-agent

# Живой лог — построчно, в реальном времени (см. фикс буферизации в agent.py)
docker exec bare-metal-server journalctl -u monitoring-agent -f

# Проверка конфигурации отдельно, без запуска службы
docker exec bare-metal-server monitoring-agent --check-config

# Что видит локальный Docker Engine этого "сервера"
docker exec bare-metal-server docker ps

# Дошли ли данные до ядра
curl http://localhost:5000/api/containers | grep bare-metal
```

Ожидаемо в `docker ps` внутри контейнера: `web1`, `web2`, `traffic-gen`,
`load-gen` — то же самое агент должен показать в `/api/containers` под
`datacenter=bare-metal-dc`, `server=demo-srv1`.

## Остановка / пересборка

```bash
docker compose down            # штатно останавливает через SIGRTMIN+3
docker compose up -d --build   # пересобрать после изменений в agent.py
```

При изменении кода агента (`agent/agent.py`, `metric_sources.py`,
`workload_sources.py`) обязательно заново прогнать `sh build.sh` — образ
не пересобирает бинарник сам, `docker compose build` без предварительного
`build.sh` использует то, что уже лежит в `dist/`.

## Известные ограничения этого стенда

- Двойная вложенность Docker (внешний демон → privileged-контейнер →
  свой dockerd внутри) требует `privileged: true` и доступа к cgroup —
  как и `dind`-контейнеры в остальном test-stand. На части хостов
  (особенно Windows/WSL2 с некоторыми версиями Docker Desktop) может
  потребоваться включить cgroup v1-совместимый режим — см. секцию
  "Если dind падает с ошибкой containerd/docker.pid" в корневом README,
  проблема и обходной путь те же самые.
- `cAdvisor` в этом стенде не разворачивается (см. `agent.env`) — только
  `docker-stats`, чтобы не усложнять образ ради демонстрации самого пути
  бинарник+systemd.
- `network-online.target` замаскирован в `Dockerfile` — внутри контейнера
  нет NetworkManager/systemd-networkd, и без маскировки юниты, идущие
  `After=network-online.target` (включая штатный `monitoring-agent.service`,
  рассчитанный на настоящую сеть на реальном сервере), зависли бы в
  ожидании навсегда. На реальном сервере ЦОД такой правки не нужно.
