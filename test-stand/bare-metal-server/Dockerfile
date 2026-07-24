FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        systemd systemd-sysv \
        docker.io \
        ca-certificates curl iproute2 \
    && apt-get clean && rm -rf /var/lib/apt/lists/*


RUN mkdir -p /etc/docker && printf '{\n  "storage-driver": "vfs"\n}\n' > /etc/docker/daemon.json

RUN systemctl mask \
        systemd-udevd.service systemd-udevd-kernel.socket \
        systemd-udevd-control.socket systemd-modules-load.service \
        systemd-firstboot.service sys-kernel-config.mount \
        systemd-remount-fs.service dev-hugepages.mount dev-mqueue.mount \
        network-online.target

COPY dist/monitoring-agent /usr/local/bin/monitoring-agent
RUN chmod +x /usr/local/bin/monitoring-agent

COPY monitoring-agent.service /etc/systemd/system/monitoring-agent.service
RUN mkdir -p /etc/monitoring-agent
COPY agent.env /etc/monitoring-agent/agent.env

COPY start-demo-workloads.sh /usr/local/bin/start-demo-workloads.sh
RUN chmod +x /usr/local/bin/start-demo-workloads.sh
COPY demo-workloads.service /etc/systemd/system/demo-workloads.service

RUN systemctl enable docker.service monitoring-agent.service demo-workloads.service

STOPSIGNAL SIGRTMIN+3

CMD ["/lib/systemd/systemd"]