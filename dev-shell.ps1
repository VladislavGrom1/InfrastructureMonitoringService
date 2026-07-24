# Открывает Linux-оболочку (sh) с Docker CLI внутри
#
# Нужен, чтобы запускать существующие .sh-скрипты (agent/packaging/build.sh,
# test-stand/bare-metal-server/build.sh)
#
# Запуск:  .\dev-shell.ps1
# Внутри:  cd agent/packaging && sh build.sh
#          cd ../../test-stand/bare-metal-server && sh build.sh

docker run --rm -it `
  -v /var/run/docker.sock:/var/run/docker.sock `
  -v "${PWD}:/work" `
  -w /work `
  docker:27-cli sh -c "apk add --no-cache docker-cli-compose >/dev/null 2>&1; sh"
