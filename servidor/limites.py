"""Limite de tentativas na rede (rate limiting) das rotas de login.

Com o site na internet, qualquer um alcança a API. O PIN (fraco, 4 dígitos)
tem a espera de 30 s por aluno, em regras.py. A senha de professor e adm não
tem bloqueio por conta: senão, qualquer um na internet trancaria a conta alheia
errando de propósito. A defesa dela é ser forte, mais o que está aqui.

Por que não é tudo por IP: a escola inteira pode sair para a internet por um
único IP. Um limite por IP no login do aluno deixaria uma turma travar a
outra. Então:
- login e PIN do aluno: por máquina (token) e por aluno;
- por IP, com folga: só o login do painel e os pedidos com token inválido;
- senha errada: espera crescente por IP (no painel) ou por máquina (no
  desbloqueio pelo notebook: ali o IP é o da escola, e um notebook não pode
  travar o painel de quem está na mesma rede).

As contagens ficam na memória: zeram quando o servidor reinicia e valem para
UM processo (o waitress usa um só, com várias threads).
"""

import ipaddress
import math
import threading
from collections import deque
from dataclasses import dataclass
from datetime import timedelta

MAXIMO_DE_CHAVES = 20_000  # teto de memória, mesmo sob ataque


@dataclass(frozen=True)
class Limite:
    pedidos: int
    segundos: int


# Valores padrão; o servidor.json pode trocar (campo "limites").
LIMITES_PADRAO = {
    "maquina": Limite(30, 60),         # login, PIN e desbloqueio, por notebook
    "aluno": Limite(20, 60),           # login e cadastro de PIN, por aluno
    "painel_ip": Limite(60, 60),       # login do painel e da API de professor, por IP
    "token_invalido_ip": Limite(120, 60),  # pedidos com token de máquina recusado, por IP
    "configurar_ip": Limite(20, 60),   # notebook se cadastrando pelo número, por IP (a escola é um IP só)
}


def chave_de_ip(endereco: str | None) -> str:
    """No IPv6, quem tem um endereço costuma ter o bloco /64 inteiro: conta o bloco."""
    try:
        ip = ipaddress.ip_address((endereco or "").split("%")[0])
    except ValueError:
        return "desconhecido"
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


class Limitador:
    """Janela deslizante: guarda a hora dos últimos pedidos de cada chave."""

    def __init__(self, limites: dict[str, Limite] | None = None, maximo_de_chaves: int = MAXIMO_DE_CHAVES):
        self.limites = {**LIMITES_PADRAO, **(limites or {})}
        self.maximo_de_chaves = maximo_de_chaves
        self._pedidos: dict[tuple[str, str], deque] = {}
        self._trava = threading.Lock()

    def contar(self, nome: str, chave: str, agora) -> int:
        """Conta um pedido. Devolve 0 se pode seguir, ou quantos segundos esperar.

        Pedido recusado não entra na conta: quem espera o prazo sempre volta.
        """
        limite = self.limites[nome]
        with self._trava:
            fila = self._pedidos.pop((nome, chave), None)
            if fila is None:
                fila = deque()
                if len(self._pedidos) >= self.maximo_de_chaves:
                    # O dict mantém a ordem de uso: sai a chave parada há mais tempo.
                    del self._pedidos[next(iter(self._pedidos))]
            self._pedidos[(nome, chave)] = fila  # volta para o fim: usada agora
            inicio_da_janela = agora - timedelta(seconds=limite.segundos)
            while fila and fila[0] <= inicio_da_janela:
                fila.popleft()
            if len(fila) >= limite.pedidos:
                return max(1, math.ceil((fila[0] - inicio_da_janela).total_seconds()))
            fila.append(agora)
            return 0


ERROS_SEM_ESPERA = 10
ESPERA_MAXIMA_S = 30  # baixa de propósito: o IP pode ser o da escola inteira
ESQUECE_ERROS_APOS = timedelta(minutes=15)


class EsperaCrescente:
    """Depois de 10 senhas erradas seguidas da mesma origem: 1, 2, 4, 8, 16, 30 s.

    A tentativa é contada ANTES de conferir a senha e desfeita se ela estiver
    certa: 100 pedidos ao mesmo tempo não passam todos antes do primeiro erro.
    Nunca bloqueia: passada a espera, a senha certa entra.
    """

    def __init__(self, maximo_de_chaves: int = MAXIMO_DE_CHAVES):
        self.maximo_de_chaves = maximo_de_chaves
        self._erros: dict[str, tuple[int, object]] = {}  # chave -> (erros, hora do último)
        self._trava = threading.Lock()

    def tentar(self, chave: str, agora) -> int:
        """0 = pode conferir a senha; senão, quantos segundos esperar."""
        with self._trava:
            erros, ultimo = self._erros.pop(chave, (0, agora))
            if agora - ultimo >= ESQUECE_ERROS_APOS:
                erros = 0
            espera = min(ESPERA_MAXIMA_S, 2 ** min(erros - ERROS_SEM_ESPERA, 10)) if erros >= ERROS_SEM_ESPERA else 0
            falta = math.ceil(espera - (agora - ultimo).total_seconds())
            if espera and falta > 0:
                self._erros[chave] = (erros, ultimo)  # recusada: não conta como erro
                return falta
            if len(self._erros) >= self.maximo_de_chaves:
                del self._erros[next(iter(self._erros))]
            self._erros[chave] = (erros + 1, agora)
            return 0

    def acertou(self, chave: str) -> None:
        with self._trava:
            self._erros.pop(chave, None)
