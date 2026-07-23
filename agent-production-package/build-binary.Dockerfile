# Сборщик бинарника агента. Не имеет отношения к обычному Dockerfile
# агента (../Dockerfile) — тот запускает agent.py через python внутри
# контейнера постоянно, этот же используется ОДИН РАЗ, чтобы получить
# самостоятельный исполняемый файл для копирования на реальный сервер.
#
# Собирать внутри Linux-контейнера принципиально: PyInstaller не умеет
# кросс-компилировать — бинарник совместим только с той ОС/архитектурой,
# на которой собран. Через Docker вы получаете гарантированно Linux x86_64
# бинарник независимо от того, что у вас на хосте (Windows/macOS/Linux).
#
# ВАЖНО про версию базового образа: PyInstaller зашивает в бинарник
# libpython, слинкованную с glibc ТОЙ системы, где идёт сборка. glibc
# обратно совместима (бинарник со старой glibc запускается на системе с
# новой), но НЕ вперёд — бинарник, собранный на более новой glibc, не
# запустится на сервере со старой ("version `GLIBC_2.38' not found").
# Именно поэтому тег закреплён на конкретном старом Debian-релизе
# (bullseye, glibc 2.31), а не на плавающем "python:3.11-slim" — тот
# со временем сам "уезжает" на всё более новый Debian и рано или поздно
# сломает совместимость с уже развёрнутыми серверами. Если ваш реальный
# парк серверов ЦОД ещё старше (например, RHEL 7/CentOS 7, glibc 2.17) —
# соберите на quay.io/pypa/manylinux2014_x86_64 вместо этого образа.
FROM python:3.11-slim-bullseye AS builder

WORKDIR /build

# PyInstaller использует objdump (пакет binutils) для анализа бинарных
# зависимостей при сборке --onefile — в urезанном python:3.11-slim его нет
# по умолчанию, без него сборка падает с "objdump is required".
RUN apt-get update && apt-get install -y --no-install-recommends binutils \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt pyinstaller

COPY agent.py metric_sources.py workload_sources.py .

# --onefile: один исполняемый файл, ничего не нужно распаковывать на сервере.
# --hidden-import: PyInstaller анализирует только прямые импорты agent.py;
# docker-py и prometheus_client подгружают часть модулей динамически
# (транспорт по unix-сокету/TCP, парсер Prometheus-формата) — без явного
# указания эти модули просто не попадут в бинарник, и он упадёт в рантайме
# с ImportError уже на реальном сервере, а не сейчас при сборке.
RUN pyinstaller --onefile --name monitoring-agent \
    --hidden-import=docker.transport.unixconn \
    --hidden-import=docker.transport.npipeconn \
    --hidden-import=docker.transport.sshconn \
    --hidden-import=prometheus_client.parser \
    --hidden-import=psutil \
    agent.py

# Финальный слой — только сам бинарник, чтобы можно было вытащить его
# наружу через docker cp без образа сборщика целиком. CMD здесь никогда
# не выполняется (build.sh делает только docker create + docker cp + docker
# rm, без docker run) — он нужен только потому, что `docker create` не
# может создать контейнер из образа FROM scratch без явной команды.
FROM scratch AS output
COPY --from=builder /build/dist/monitoring-agent /monitoring-agent
CMD ["/monitoring-agent"]
