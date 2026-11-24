# Uma "máquina limpa" com systemd, para o maquina_limpa.py. Só para teste.
ARG SISTEMA=ubuntu:24.04
FROM ${SISTEMA}
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    systemd systemd-sysv dbus ca-certificates curl iproute2 tzdata \
    python3 python3-venv caddy rsync openssh-client openssh-server
CMD ["/bin/sh", "-c", "mount -o remount,rw /sys/fs/cgroup && exec /sbin/init"]
