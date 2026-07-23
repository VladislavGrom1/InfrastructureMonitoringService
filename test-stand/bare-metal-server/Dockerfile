# "Сервер" для проверки ИМЕННО бинарник+systemd пути развёртывания агента
# (см. ../../agent/packaging/README.md) — в отличие от остального
# test-stand (dind + Docker-контейнер с агентом, см. ../docker-compose.yml).
#
# Внутри — полноценный systemd как PID 1 и свой Docker Engine (для
# собственных workload-контейнеров этого "сервера"): двойная вложенность,
# аналогичная dind в остальном test-stand, только с systemd поверх, потому
# что реальный сервер ЦОД управляется systemd, а не голым процессом.
#
# Файлы dist/monitoring-agent и monitoring-agent.service сюда кладёт
# build.sh (см. рядом) — сначала компилирует бинарник через
# agent/packaging/build.sh, потом копирует результат в этот контекст сборки.

FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        systemd systemd-sysv \
        docker.io \
        ca-certificates curl iproute2 \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# Внутренний Docker Engine этого контейнера по умолчанию тоже использует
# overlay2 — а сам контейнер зачастую уже смонтирован через overlay на
# внешнем движке (особенно на Windows/WSL2 с Docker Desktop). Overlay
# поверх overlay ядро монтировать отказывается ("failed to mount ...
# fstype: overlay ... invalid argument") — та же категория проблем
# вложенной виртуализации, что и cgroup-делегирование у dind в остальном
# test-stand. vfs — самый медленный storage-driver, зато монтируется
# всегда и не зависит от того, что использует внешний хост; для пары
# nginx и alpine-контейнеров в демо-нагрузке скорость не имеет значения.
RUN mkdir -p /etc/docker && printf '{\n  "storage-driver": "vfs"\n}\n' > /etc/docker/daemon.json

# Юниты, которые внутри контейнера без настоящего ядра под ним либо не
# нужны, либо зависают/шумят в лог — стандартный набор для запуска
# systemd в Docker. network-online.target маскируем отдельно: в этом
# контейнере нет NetworkManager/systemd-networkd, поэтому он никогда не
# станет "online" сам по себе; замаскированный unit сразу считается
# завершённым (с ошибкой), и юниты, идущие After= него (в т.ч. штатный
# monitoring-agent.service, который на реальном сервере ждёт настоящую
# сеть), не блокируются навечно.
RUN systemctl mask \
        systemd-udevd.service systemd-udevd-kernel.socket \
        systemd-udevd-control.socket systemd-modules-load.service \
        systemd-firstboot.service sys-kernel-config.mount \
        systemd-remount-fs.service dev-hugepages.mount dev-mqueue.mount \
        network-online.target

# ---- бинарник агента + его systemd-служба + конфигурация ----
# Ровно то, что попадёт на реальный сервер ЦОД по инструкции packaging/README.md.
COPY dist/monitoring-agent /usr/local/bin/monitoring-agent
RUN chmod +x /usr/local/bin/monitoring-agent

COPY monitoring-agent.service /etc/systemd/system/monitoring-agent.service
RUN mkdir -p /etc/monitoring-agent
COPY agent.env /etc/monitoring-agent/agent.env

# ---- демо-нагрузка "сервера" — то, что агент реально будет мониторить ----
# Тот же принцип, что и в ../servers/moscow-server-1/workload-compose.yml
# (nginx + генератор трафика + синусоидальная CPU/диск-нагрузка), только
# запущено через docker run из systemd-юнита, а не через docker compose —
# внутри этого образа осознанно нет compose-плагина, чтобы не тащить
# лишнюю зависимость ради одного демо-юнита.
COPY start-demo-workloads.sh /usr/local/bin/start-demo-workloads.sh
RUN chmod +x /usr/local/bin/start-demo-workloads.sh
COPY demo-workloads.service /etc/systemd/system/demo-workloads.service

RUN systemctl enable docker.service monitoring-agent.service demo-workloads.service

# systemd ожидает именно этот сигнал для штатного завершения (сам себя
# останавливает по SIGRTMIN+3, а не по SIGTERM) — иначе `docker stop`
# будет ждать полный timeout и убивать по SIGKILL.
STOPSIGNAL SIGRTMIN+3

CMD ["/lib/systemd/systemd"]