#!/bin/sh
# Roda o maquina_limpa.py num contêiner descartável com systemd.
#   implantar/teste/no_docker.sh [ubuntu:24.04 | debian:12]
set -eu
sistema=${1:-ubuntu:24.04}
raiz=$(cd "$(dirname "$0")/../.." && pwd)
imagem=bastiao-maquina-limpa:$(echo "$sistema" | tr ':' '-')
nome=bastiao-maquina-limpa-$$
docker build -q --build-arg "SISTEMA=$sistema" -t "$imagem" "$raiz/implantar/teste" >/dev/null
trap 'docker rm -f "$nome" >/dev/null 2>&1' EXIT
# SYS_ADMIN é para o systemd; nenhuma pasta nem porta desta máquina é entregue ao contêiner.
docker run -d --name "$nome" --cgroupns=private --tmpfs /run --cap-add SYS_ADMIN \
    --security-opt apparmor=unconfined --security-opt seccomp=unconfined "$imagem" >/dev/null
(cd "$raiz" && tar -c --exclude=__pycache__ servidor cliente implantar dados_exemplo requirements-servidor.txt) |
    docker exec -i "$nome" sh -c 'mkdir -p /root/origem && tar -x -C /root/origem'
docker exec "$nome" sh -c 'for i in $(seq 60); do systemctl is-system-running 2>/dev/null | grep -qE "running|degraded" && break; sleep 0.5; done'
docker exec -e BASTIAO_MAQUINA_DESCARTAVEL=sim "$nome" python3 /root/origem/implantar/teste/maquina_limpa.py
