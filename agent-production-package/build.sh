#!/bin/sh
# Собирает Linux-бинарник агента и вытаскивает его в agent/packaging/dist/.
# Запускать из папки agent/packaging/:
#   sh build.sh
# На Windows — из Git Bash/WSL, или замените на build.ps1 при необходимости.

set -e

cd "$(dirname "$0")"

docker build -f build-binary.Dockerfile -t monitoring-agent-builder ..

mkdir -p dist
CONTAINER_ID=$(docker create monitoring-agent-builder /monitoring-agent)
docker cp "$CONTAINER_ID:/monitoring-agent" ./dist/monitoring-agent
docker rm "$CONTAINER_ID" > /dev/null

chmod +x ./dist/monitoring-agent

echo ""
echo "Готово: agent/packaging/dist/monitoring-agent"
echo "Скопируйте его вместе с agent.env и monitoring-agent.service на сервер."
