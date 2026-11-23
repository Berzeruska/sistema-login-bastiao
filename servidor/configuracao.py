"""Arquivo de configuração do servidor, guardado FORA do banco e fora do git.

Contém segredos que não podem estar no SQLite: se alguém copiar só o banco
(um backup esquecido num pendrive, por exemplo), não leva junto o pepper dos
PINs nem a chave que assina os logins de professor.

É gerado uma vez, na instalação, pelo comando `python -m servidor instalar`.
ATENÇÃO: perder este arquivo invalida todos os PINs (os alunos refazem o
cadastro). Ele deve entrar na cópia de segurança, mas guardado separado do banco.
"""

import hashlib
import ipaddress
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from .limites import LIMITES_PADRAO, Limite

CAMINHO_PADRAO = os.environ.get("BASTIAO_CONFIG", "config/servidor.json")

ALVO_CONFERENCIA_PIN = 0.100  # segundos (~100 ms por conferência)

# Turnos para o filtro do painel (hora de Brasília). A manhã vem do horário
# da escola; tarde e noite são padrões a confirmar pelo TI,
# que pode corrigi-los no servidor.json sem mexer no código.
TURNOS_PADRAO = {"manha": ["07:00", "12:10"], "tarde": ["12:10", "18:00"], "noite": ["18:00", "23:00"]}
MINIMO_ITERACOES_PIN = 20_000

# Quem termina o HTTPS é um proxy na frente do Bastião (Caddy, nginx ou o da
# hospedagem). Só o que vier DELE pode dizer "o pedido chegou por https" e
# "o IP de origem é este". Padrão: um proxy na própria máquina.
PROXY_CONFIAVEL_PADRAO = "127.0.0.1"

# BURLA DO LOGIN: segundos de uso contínuo por cima da tela para marcar, e a
# tolerância (s) depois que a tela abre ou volta. Os notebooks recebem do site.
VIGIA_PADRAO = {"segundos": 5, "tolerancia": 10}
VIGIA_FAIXA = {"segundos": (3, 60), "tolerancia": (5, 120)}

# Domínios aceitos no e-mail do aluno (exatos: subdomínio não entra junto).
DOMINIOS_PADRAO = ("escola.pr.gov.br",)


class ErroConfiguracao(Exception):
    pass


@dataclass(frozen=True)
class Configuracao:
    pepper: bytes
    iteracoes_pin: int
    chave_secreta: str
    arquivo_ancora: str
    turnos: dict = None  # {"manha": ["07:00", "12:10"], ...}; None = TURNOS_PADRAO
    # True = HTTP comum, atendendo SÓ a própria máquina (127.0.0.1): demo e
    # desenvolvimento. Falso (padrão) = só HTTPS.
    modo_local: bool = False
    # IP do proxy que termina o HTTPS, ou "*" quando a porta do Bastião só é
    # alcançável pelo proxy da hospedagem.
    proxy_confiavel: str = PROXY_CONFIAVEL_PADRAO
    proxies: int = 1  # quantos proxies confiáveis em sequência
    dominios_email: tuple = None  # ("escola.pr.gov.br", ...); None = DOMINIOS_PADRAO
    vigia: dict = None  # {"segundos": 5, "tolerancia": 10}; None = VIGIA_PADRAO
    limites: dict = None  # {"maquina": Limite(30, 60), ...}; None = LIMITES_PADRAO

    def turnos_validos(self) -> dict:
        return self.turnos or TURNOS_PADRAO

    def vigia_valida(self) -> dict:
        return {**VIGIA_PADRAO, **(self.vigia or {})}

    def dominios_validos(self) -> tuple:
        return self.dominios_email or DOMINIOS_PADRAO


def calibrar_iteracoes_pin(alvo_segundos: float = ALVO_CONFERENCIA_PIN) -> int:
    """Mede esta máquina e devolve quantas iterações cabem em ~alvo_segundos.

    Mede 3 vezes um bloco de 50 mil iterações e usa a mais rápida (a menos
    afetada por outros programas). Arredonda para baixo, de 10 em 10 mil.
    """
    amostra = 50_000
    tempos = []
    for _ in range(3):
        inicio = time.perf_counter()
        hashlib.pbkdf2_hmac("sha256", b"calibracao" * 3, b"sal-calibracao16", amostra)
        tempos.append(time.perf_counter() - inicio)
    por_iteracao = min(tempos) / amostra
    iteracoes = int(alvo_segundos / por_iteracao) // 10_000 * 10_000
    return max(iteracoes, MINIMO_ITERACOES_PIN)


def ancora_padrao() -> Path:
    """Padrão do instalar: <pasta onde o instalar rodou>/ancoras/ancoras.jsonl, absoluto."""
    return (Path.cwd() / "ancoras" / "ancoras.jsonl").resolve()


def gerar_configuracao(caminho: str | Path = CAMINHO_PADRAO, iteracoes_pin: int | None = None,
                       arquivo_ancora: str | Path | None = None, modo_local: bool = False,
                       proxy_confiavel: str = PROXY_CONFIAVEL_PADRAO, proxies: int = 1,
                       dominios_email=DOMINIOS_PADRAO) -> Configuracao:
    caminho = Path(caminho)
    # Caminho absoluto: o arquivo de âncoras fica no mesmo lugar não importa
    # de que pasta o comando seja rodado (ex.: pelo agendador de tarefas).
    arquivo_ancora = Path(arquivo_ancora).resolve() if arquivo_ancora else ancora_padrao()
    if caminho.exists():
        raise ErroConfiguracao(
            f"{caminho} já existe. Gerar de novo trocaria o pepper e invalidaria todos os PINs."
        )
    dados = {
        "pepper": secrets.token_hex(32),
        "iteracoes_pin": iteracoes_pin or calibrar_iteracoes_pin(),
        "chave_secreta": secrets.token_hex(32),
        "arquivo_ancora": str(arquivo_ancora),
        "turnos": TURNOS_PADRAO,
        "modo_local": modo_local,
        "proxy_confiavel": _validar_proxy(proxy_confiavel),
        "proxies": _validar_proxies(proxies),
        "dominios_email": list(_validar_dominios(list(dominios_email))),
    }
    caminho.parent.mkdir(parents=True, exist_ok=True)
    # Cria já com permissão só para o dono (no Windows, o chmod é ignorado
    # e o TI protege a pasta pelas permissões do sistema).
    descritor = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
        json.dump(dados, arquivo, indent=2)
    return carregar_configuracao(caminho)


def _validar_turnos(turnos) -> dict:
    if not isinstance(turnos, dict) or not turnos:
        raise ValueError("turnos precisa ser um objeto, ex.: {\"manha\": [\"07:00\", \"12:10\"]}")
    for nome, faixa in turnos.items():
        if (not isinstance(faixa, list) or len(faixa) != 2
                or not all(isinstance(h, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", h) for h in faixa)
                or faixa[0] >= faixa[1]):
            raise ValueError(f"turno {nome!r} inválido: use [\"HH:MM\", \"HH:MM\"], com início antes do fim")
    return turnos


def _validar_proxy(endereco) -> str:
    if endereco == "*":
        return endereco
    try:
        if not isinstance(endereco, str):  # ip_address(5) viraria 0.0.0.5
            raise ValueError("não é texto")
        return str(ipaddress.ip_address(endereco))
    except ValueError as erro:
        raise ErroConfiguracao(f"proxy_confiavel inválido: {endereco!r} (use um IP, ou \"*\")") from erro


def _validar_proxies(proxies) -> int:
    if type(proxies) is not int or not 1 <= proxies <= 5:
        raise ErroConfiguracao(f"proxies inválido: {proxies!r} (use um número de 1 a 5)")
    return proxies


def _validar_modo_local(valor) -> bool:
    # Exige true/false de verdade: "false" entre aspas não pode virar True.
    if type(valor) is not bool:
        raise ErroConfiguracao(f"modo_local inválido: {valor!r} (use true ou false)")
    return valor


def _validar_dominios(dominios) -> tuple:
    """["escola.pr.gov.br", ...]: pelo menos um; sem "@" e em minúsculas."""
    if not isinstance(dominios, list) or not dominios:
        raise ErroConfiguracao('dominios_email precisa ser uma lista, ex.: ["escola.pr.gov.br"]')
    limpos = []
    for dominio in dominios:
        limpo = dominio.strip().lower().removeprefix("@") if isinstance(dominio, str) else ""
        if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", limpo):
            raise ErroConfiguracao(f"domínio de e-mail inválido: {dominio!r}")
        if limpo not in limpos:
            limpos.append(limpo)
    return tuple(limpos)


def _validar_vigia(vigia) -> dict | None:
    if vigia is None:
        return None
    if not isinstance(vigia, dict) or not set(vigia) <= set(VIGIA_FAIXA):
        raise ErroConfiguracao('vigia inválida: use {"segundos": 5, "tolerancia": 10}')
    for nome, valor in vigia.items():
        minimo, maximo = VIGIA_FAIXA[nome]
        if type(valor) is not int or not minimo <= valor <= maximo:
            raise ErroConfiguracao(f"vigia.{nome} inválido: use um número de {minimo} a {maximo}")
    return vigia


def _validar_limites(limites) -> dict | None:
    """No arquivo: {"maquina": [30, 60]} = 30 pedidos a cada 60 segundos."""
    if limites is None:
        return None
    if not isinstance(limites, dict):
        raise ValueError("limites precisa ser um objeto, ex.: {\"maquina\": [30, 60]}")
    for nome, valor in limites.items():
        if nome not in LIMITES_PADRAO:
            raise ValueError(f"limite desconhecido: {nome!r}")
        if not isinstance(valor, list) or len(valor) != 2 or not all(type(n) is int and n > 0 for n in valor):
            raise ValueError(f"limite {nome!r} inválido: use [pedidos, segundos]")
    return {nome: Limite(*valor) for nome, valor in limites.items()}


def carregar_configuracao(caminho: str | Path = CAMINHO_PADRAO) -> Configuracao:
    caminho = Path(caminho)
    if not caminho.exists():
        raise ErroConfiguracao(
            f"Arquivo de configuração {caminho} não encontrado. "
            "Rode 'python -m servidor instalar' uma vez para gerá-lo."
        )
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        if not Path(dados["arquivo_ancora"]).is_absolute():
            raise ValueError(f"arquivo_ancora precisa ser um caminho absoluto (está {dados['arquivo_ancora']!r})")
        return Configuracao(
            pepper=bytes.fromhex(dados["pepper"]),
            iteracoes_pin=int(dados["iteracoes_pin"]),
            chave_secreta=str(dados["chave_secreta"]),
            arquivo_ancora=str(dados["arquivo_ancora"]),
            turnos=_validar_turnos(dados.get("turnos", TURNOS_PADRAO)),
            modo_local=_validar_modo_local(dados.get("modo_local", False)),
            proxy_confiavel=_validar_proxy(dados.get("proxy_confiavel", PROXY_CONFIAVEL_PADRAO)),
            proxies=_validar_proxies(dados.get("proxies", 1)),
            dominios_email=_validar_dominios(dados.get("dominios_email", list(DOMINIOS_PADRAO))),
            vigia=_validar_vigia(dados.get("vigia")),
            limites=_validar_limites(dados.get("limites")),
        )
    except (ValueError, KeyError, TypeError) as erro:
        raise ErroConfiguracao(f"Arquivo de configuração {caminho} inválido: {erro}") from erro
