#!/usr/bin/env bash
# Instalador do servidor do Sistema Login Bastião — Linux Mint (21.x ou 22.x).
#
# Uso, de dentro da pasta baixada do programa:
#     sudo ./instalador/instalar-servidor.sh
#
# O que faz (pode rodar de novo: não apaga banco nem configuração):
#   1. instala o que falta (Python 3.11+, venv, ufw);
#   2. cria a conta de sistema "bastiao" e copia o programa para /opt/bastiao;
#   3. cria a configuração (pepper dos PINs) e o banco, e pede a senha do adm;
#   4. cria o serviço "bastiao" (waitress), que inicia junto com o sistema;
#   5. abre a porta SÓ para a rede interna (ufw) e mostra o endereço e a
#      porta que os notebooks devem usar.
# Nada fica exposto à internet: o firewall só aceita a rede local, e o próprio
# programa recusa pedidos que não venham de endereços de rede interna.
#
# Variáveis opcionais:
#   BASTIAO_PORTA=8080        porta do servidor
#   BASTIAO_DESTINO=/opt/bastiao
#   BASTIAO_REDE=192.168.1.0/24   rede interna liberada no firewall (padrão: descobre sozinho)
#   BASTIAO_SIMULAR=1         só mostra o que faria, sem mudar nada (usado nos testes)

set -euo pipefail

PORTA="${BASTIAO_PORTA:-8080}"
DESTINO="${BASTIAO_DESTINO:-/opt/bastiao}"
SIMULAR="${BASTIAO_SIMULAR:-0}"
ORIGEM="$(cd "$(dirname "$0")/.." && pwd)"
SERVICO="/etc/systemd/system/bastiao.service"

passo() { printf '\n==> %s\n' "$*"; }
falhar() { printf '\nERRO: %s\n' "$*" >&2; exit 1; }

# Roda um comando (ou, simulando, só mostra).
executar() {
    if [ "$SIMULAR" = 1 ]; then
        printf '+ %s\n' "$*"
    else
        "$@"
    fi
}

# Grava o que vier na entrada padrão num arquivo (ou, simulando, mostra).
escrever() {
    if [ "$SIMULAR" = 1 ]; then
        printf '+ gravar %s:\n' "$1"
        sed 's/^/    /'
    else
        cat > "$1"
    fi
}

como_bastiao() { executar sudo -u bastiao -H "$@"; }

# ------------------------------------------------------------------ checagens

if [ "$SIMULAR" != 1 ] && [ "$(id -u)" -ne 0 ]; then
    falhar "rode com sudo: sudo $0"
fi
[ -f "$ORIGEM/servidor/__main__.py" ] || falhar "não achei o programa em $ORIGEM (rode de dentro da pasta baixada)"
case "$PORTA" in ''|*[!0-9]*) falhar "porta inválida: $PORTA" ;; esac

# ------------------------------------------------------- 1. o que falta no PC

passo "1/5 Instalando o que falta (Python, venv, firewall)"
PY=""
for candidato in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidato" >/dev/null 2>&1 \
        && "$candidato" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
        PY="$candidato"
        break
    fi
done
if [ -z "$PY" ]; then
    # Mint 21.x vem com Python 3.10: instala o 3.11 ao lado (o do sistema fica).
    executar apt-get update
    executar apt-get install -y python3.11 python3.11-venv
    PY=python3.11
fi
VERSAO_PY="$("$PY" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")' 2>/dev/null || echo 3.11)"
executar apt-get install -y "python${VERSAO_PY}-venv" ufw

# --------------------------------------------------- 2. conta e cópia do programa

passo "2/5 Conta de sistema 'bastiao' e cópia do programa para $DESTINO"
if [ "$SIMULAR" = 1 ] || ! id bastiao >/dev/null 2>&1; then
    executar adduser --system --group --home "$DESTINO" bastiao
fi
executar mkdir -p "$DESTINO"
# Copia o programa sem tocar em config/, dados/ nem ancoras/ (reinstalar não apaga nada).
executar tar -C "$ORIGEM" --exclude=./config --exclude=./dados --exclude=./ancoras --exclude=./demo \
    --exclude=./.venv --exclude=./.git --exclude='__pycache__' --exclude=./tests -cf "/tmp/bastiao-instalacao.tar" .
executar tar -C "$DESTINO" -xf /tmp/bastiao-instalacao.tar
executar rm -f /tmp/bastiao-instalacao.tar
executar chown -R bastiao:bastiao "$DESTINO"
como_bastiao "$PY" -m venv "$DESTINO/.venv"
como_bastiao "$DESTINO/.venv/bin/pip" install --quiet -r "$DESTINO/requirements.txt"

BASTIAO_PY="$DESTINO/.venv/bin/python"
servidor() { executar sudo -u bastiao -H sh -c "cd '$DESTINO' && '$BASTIAO_PY' -m servidor $*"; }

# ----------------------------------------------- 3. configuração, banco e adm

passo "3/5 Configuração, banco e senha do adm"
if [ "$SIMULAR" = 1 ] || [ ! -f "$DESTINO/config/servidor.json" ]; then
    servidor instalar
    echo "IMPORTANTE: copie $DESTINO/config/servidor.json para um pendrive guardado (ver INSTALACAO.md, seção 3)."
else
    echo "Configuração já existe ($DESTINO/config/servidor.json): mantida."
fi
servidor iniciar-banco
echo "Escolha a senha do adm (mínimo 12 caracteres). É ela que entra no painel, com o usuário 'adm'."
servidor criar-adm --se-nao-existir

# ------------------------------------------------ 4. serviço que inicia sozinho

passo "4/5 Serviço 'bastiao' (waitress), iniciando junto com o sistema"
escrever "$SERVICO" <<UNIDADE
[Unit]
Description=Sistema Login Bastiao (servidor e painel, só rede interna)
After=network-online.target
Wants=network-online.target

[Service]
User=bastiao
WorkingDirectory=$DESTINO
ExecStart=$BASTIAO_PY -m servidor rodar --host 0.0.0.0 --porta $PORTA
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIDADE
executar systemctl daemon-reload
executar systemctl enable --now bastiao
executar systemctl restart bastiao

# ------------------------------------------------ 5. firewall: só a rede interna

passo "5/5 Firewall: porta $PORTA aberta só para a rede interna"
REDE="${BASTIAO_REDE:-}"
if [ -z "$REDE" ]; then
    INTERFACE="$(ip -o -4 route show default 2>/dev/null | awk '{print $5; exit}')"
    [ -n "$INTERFACE" ] || falhar "não achei a rede local. Conecte o PC à rede da escola e rode de novo."
    CIDR="$(ip -o -4 addr show dev "$INTERFACE" | awk '{print $4; exit}')"
    REDE="$("$PY" -c 'import ipaddress, sys; print(ipaddress.ip_network(sys.argv[1], strict=False))' "$CIDR")"
fi
# Recusa abrir a porta para qualquer faixa que não seja de rede interna.
"$PY" -c 'import ipaddress, sys
rede = ipaddress.ip_network(sys.argv[1], strict=False)
sys.exit(0 if rede.is_private and not rede.is_loopback else 1)' "$REDE" \
    || falhar "$REDE não é uma rede interna. O Bastião não pode ficar exposto à internet."
executar ufw default deny incoming
executar ufw default allow outgoing
executar ufw allow from "$REDE" to any port "$PORTA" proto tcp comment "Bastiao (rede interna)"
executar ufw --force enable

# --------------------------------------------------------------- endereço

passo "Pronto. O servidor está esperando os notebooks na rede interna ($REDE)."
if [ "$SIMULAR" = 1 ]; then
    servidor mostrar-endereco --porta "$PORTA"
else
    sudo -u bastiao -H sh -c "cd '$DESTINO' && '$BASTIAO_PY' -m servidor mostrar-endereco --porta $PORTA" \
        || echo "Descubra o IP com: hostname -I   (porta $PORTA)"
fi
echo "Ver se está no ar: systemctl status bastiao"
