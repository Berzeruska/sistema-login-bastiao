"""Conversa com o servidor. Toda chamada tem timeout (3 s por padrão).

Quem chama nunca é a tela: as chamadas rodam em segundo plano (ver nucleo.py).
"""

import json
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass


class SemRede(Exception):
    """Servidor fora do alcance, lento demais ou com erro interno: tentar depois."""


class LimiteDePedidos(SemRede):
    """O servidor pediu para esperar (limite de tentativas na rede).

    É um SemRede: nada foi processado, então o item da fila fica guardado e
    sobe depois. Se contasse como recusa, o registro se perderia.
    """

    def __init__(self, mensagem: str, segundos: int):
        super().__init__(mensagem)
        self.segundos = segundos


class TokenRecusado(Exception):
    """O servidor não aceita o token desta máquina (revogada?). A fila é mantida."""


def _segundos(dados: dict) -> int:
    try:
        return min(300, max(1, int(dados.get("segundos_restantes", 60))))
    except (TypeError, ValueError):
        return 60


@dataclass
class Resposta:
    status: int
    dados: dict

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def erro(self) -> str | None:
        return None if self.ok else self.dados.get("erro")


class Servidor:
    def __init__(self, url: str, token: str, versao_hash: str, timeout: float = 3.0):
        self.url = url.rstrip("/")
        self.token = token
        self.versao_hash = versao_hash
        self.timeout = timeout

    def pedir(self, metodo: str, caminho: str, corpo: dict | None = None) -> Resposta:
        pedido = urllib.request.Request(
            self.url + caminho, method=metodo,
            data=json.dumps(corpo).encode("utf-8") if corpo is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                     "X-Versao-Cliente": self.versao_hash},
        )
        try:
            with urllib.request.urlopen(pedido, timeout=self.timeout) as resposta:
                return Resposta(resposta.status, self._ler(resposta))
        except urllib.error.HTTPError as erro:
            dados = self._ler(erro)
            if erro.code >= 500:
                raise SemRede(f"erro {erro.code} no servidor") from erro
            if erro.code == 401 and dados.get("erro") in ("token_ausente", "token_invalido", "maquina_revogada"):
                raise TokenRecusado(dados.get("mensagem", "token recusado")) from erro
            if erro.code == 429 and dados.get("erro") == "limite_de_pedidos":
                raise LimiteDePedidos(dados.get("mensagem", ""), _segundos(dados)) from erro
            return Resposta(erro.code, dados)
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as erro:
            raise SemRede(str(erro)) from erro

    @staticmethod
    def _ler(resposta) -> dict:
        try:
            dados = json.loads(resposta.read() or b"{}")
            return dados if isinstance(dados, dict) else {}
        except ValueError:
            return {}
