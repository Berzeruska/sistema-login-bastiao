"""Conversa com o site. Só HTTPS, e toda chamada tem timeout.

Quem chama nunca é a tela: as chamadas rodam em segundo plano (ver nucleo.py).

Só vale como resposta o que o próprio Bastião responde (um objeto JSON). Uma
página de manutenção da hospedagem ou do portal do Wi-Fi conta como "sem rede":
não libera a tela e não descarta registro da fila.
"""

import http.client
import ipaddress
import json
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit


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


def e_local(url: str) -> bool:
    """O endereço é o desta própria máquina? (só para desenvolvimento e testes)"""
    host = urlsplit(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    """Um redirecionamento levaria o token e o PIN a outro endereço: recusa."""

    def redirect_request(self, *args, **kwargs):
        return None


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
    def __init__(self, url: str, token: str, versao_hash, timeout: float = 8.0, permitir_local: bool = False):
        if not url.startswith("https://") and not (permitir_local and url.startswith("http://") and e_local(url)):
            raise ValueError("o endereço do site precisa ser https://")
        self.url = url.rstrip("/")
        self.token = token
        # Texto, ou uma função: assim o hash da pasta é calculado aqui, em segundo
        # plano, no primeiro pedido, e não atrasa a abertura da tela.
        self._versao = versao_hash
        self._trava_da_versao = threading.Lock()
        self.timeout = timeout
        # O contexto TLS padrão confere o certificado e o nome do site.
        self._abridor = urllib.request.build_opener(_SemRedirecionar)

    @property
    def versao_hash(self) -> str:
        with self._trava_da_versao:
            if callable(self._versao):
                valor = self._versao()
                if not valor:  # não conseguiu ler: tenta de novo no próximo pedido
                    return ""
                self._versao = valor
            return self._versao

    def pedir(self, metodo: str, caminho: str, corpo: dict | None = None) -> Resposta:
        pedido = urllib.request.Request(
            self.url + caminho, method=metodo,
            data=json.dumps(corpo).encode("utf-8") if corpo is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                     "X-Versao-Cliente": self.versao_hash},
        )
        try:
            try:
                with self._abridor.open(pedido, timeout=self.timeout) as resposta:
                    status, dados = resposta.status, self._ler(resposta)
            except urllib.error.HTTPError as erro:
                with erro:
                    status, dados = erro.code, self._ler(erro)
        except (OSError, http.client.HTTPException) as erro:  # inclui URLError, timeout e certificado inválido
            raise SemRede(str(erro)) from erro
        if status >= 500 or 300 <= status < 400 or dados is None:
            raise SemRede(f"resposta {status} que não é do Bastião")
        if status == 401 and dados.get("erro") in ("token_ausente", "token_invalido", "maquina_revogada"):
            raise TokenRecusado(dados.get("mensagem", "token recusado"))
        if status == 429 and dados.get("erro") == "limite_de_pedidos":
            raise LimiteDePedidos(dados.get("mensagem", ""), _segundos(dados))
        return Resposta(status, dados)

    @staticmethod
    def _ler(resposta) -> dict | None:
        """O objeto JSON da resposta, ou None se não for um."""
        try:
            dados = json.loads(resposta.read())
        except ValueError:
            return None
        return dados if isinstance(dados, dict) else None
