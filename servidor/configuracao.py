"""Arquivo de configuração do servidor, guardado FORA do banco e fora do git.

Contém segredos que não podem estar no SQLite: se alguém copiar só o banco
(um backup esquecido num pendrive, por exemplo), não leva junto o pepper dos
PINs nem a chave que assina os logins de professor.

É gerado uma vez, na instalação, pelo comando `python -m servidor instalar`.
ATENÇÃO: perder este arquivo invalida todos os PINs (os alunos refazem o
cadastro). Ele deve entrar na cópia de segurança, mas guardado separado do banco.
"""

import hashlib
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

CAMINHO_PADRAO = os.environ.get("BASTIAO_CONFIG", "config/servidor.json")

ALVO_CONFERENCIA_PIN = 0.100  # segundos (~100 ms por conferência)

# Turnos para o filtro do painel (hora de Brasília). A manhã vem do horário
# da escola (docs/referencias); tarde e noite são padrões a confirmar pelo TI,
# que pode corrigi-los no servidor.json sem mexer no código.
TURNOS_PADRAO = {"manha": ["07:00", "12:10"], "tarde": ["12:10", "18:00"], "noite": ["18:00", "23:00"]}
MINIMO_ITERACOES_PIN = 20_000


class ErroConfiguracao(Exception):
    pass


@dataclass(frozen=True)
class Configuracao:
    pepper: bytes
    iteracoes_pin: int
    chave_secreta: str
    arquivo_ancora: str
    turnos: dict = None  # {"manha": ["07:00", "12:10"], ...}; None = TURNOS_PADRAO

    def turnos_validos(self) -> dict:
        return self.turnos or TURNOS_PADRAO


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
                       arquivo_ancora: str | Path | None = None) -> Configuracao:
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
    }
    caminho.parent.mkdir(parents=True, exist_ok=True)
    # Cria já com permissão só para o dono (no Windows, o chmod é ignorado
    # e o TI protege a pasta pelas permissões do sistema).
    descritor = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
        json.dump(dados, arquivo, indent=2)
    return carregar_configuracao(caminho)


def _validar_turnos(turnos) -> dict:
    import re
    if not isinstance(turnos, dict) or not turnos:
        raise ValueError("turnos precisa ser um objeto, ex.: {\"manha\": [\"07:00\", \"12:10\"]}")
    for nome, faixa in turnos.items():
        if (not isinstance(faixa, list) or len(faixa) != 2
                or not all(isinstance(h, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", h) for h in faixa)
                or faixa[0] >= faixa[1]):
            raise ValueError(f"turno {nome!r} inválido: use [\"HH:MM\", \"HH:MM\"], com início antes do fim")
    return turnos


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
        )
    except (ValueError, KeyError, TypeError) as erro:
        raise ErroConfiguracao(f"Arquivo de configuração {caminho} inválido: {erro}") from erro
