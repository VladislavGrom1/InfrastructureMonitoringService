#!/bin/sh
# Собирает бинарник агента (через agent/packaging/build.sh), кладёт его в
# контекст сборки этого образа вместе со служебными файлами и собирает
# сам образ bare-metal-server (systemd + Docker Engine + агент как служба).
set -e

cd "$(dirname "$0")"

echo "== Шаг 1: компиляция бинарника агента =="
( cd ../../agent/packaging && sh build.sh )

mkdir -p dist
cp ../../agent/packaging/dist/monitoring-agent ./dist/monitoring-agent
cp ../../agent/packaging/monitoring-agent.service ./monitoring-agent.service

echo ""
echo "== Шаг 2: сборка образа bare-metal-server =="
docker compose build

echo ""
echo "Готово. Поднять: docker compose up -d"
echo "(сеть monitoring-net должна быть создана заранее, см. корневой README)"
