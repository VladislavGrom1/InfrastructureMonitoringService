# Сборщик бинарника агента. 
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

RUN apt-get update && apt-get install -y --no-install-recommends binutils \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt pyinstaller

COPY agent.py metric_sources.py workload_sources.py .

RUN pyinstaller --onefile --name monitoring-agent \
    --hidden-import=docker.transport.unixconn \
    --hidden-import=docker.transport.npipeconn \
    --hidden-import=docker.transport.sshconn \
    --hidden-import=prometheus_client.parser \
    --hidden-import=psutil \
    agent.py

FROM scratch AS output
COPY --from=builder /build/dist/monitoring-agent /monitoring-agent
CMD ["/monitoring-agent"]
