"""Configuração local do notebook: servidor, máquina, token e chave da fila.

Gerada pelo TI com: python -m cliente configurar --servidor ... --maquina ... --token ...
"""

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from cryptography.fernet import Fernet


def _pasta_padrao() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Bastiao"
    return Path.home() / ".config" / "bastiao"


CAMINHO_PADRAO = Path(os.environ.get("BASTIAO_CLIENTE_CONFIG") or _pasta_padrao() / "cliente.json")

COMO_CONFIGURAR = (
    "Este notebook ainda não foi configurado.\n\n"
    "O TI precisa rodar, uma vez, com o token gerado no servidor:\n"
    "  python -m cliente configurar --servidor http://IP-DO-SERVIDOR:8080 "
    "--maquina NB-ESC-07 --token TOKEN-DA-MAQUINA\n\n"
    "O token é mostrado pelo comando registrar-maquina do servidor."
)


class ErroConfiguracaoCliente(Exception):
    pass


@dataclass(frozen=True)
class ConfiguracaoCliente:
    servidor: str
    maquina: str
    token: str
    chave_fila: str
    pasta_dados: str
    minutos_inatividade: float = 5
    intervalo_sinal_s: float = 60
    timeout_s: float = 3


def gerar(caminho: str | Path, servidor: str, maquina: str, token: str,
          pasta_dados: str | Path | None = None, minutos_inatividade: float = 5) -> ConfiguracaoCliente:
    caminho = Path(caminho)
    if caminho.exists():
        raise ErroConfiguracaoCliente(
            f"{caminho} já existe. Apague-o antes de configurar de novo "
            "(a fila pendente deste notebook seria perdida)."
        )
    if not servidor.startswith(("http://", "https://")):
        raise ErroConfiguracaoCliente("O endereço do servidor precisa começar com http:// ou https://")
    cfg = ConfiguracaoCliente(
        servidor=servidor.rstrip("/"), maquina=maquina, token=token,
        chave_fila=Fernet.generate_key().decode("ascii"),
        pasta_dados=str(Path(pasta_dados or caminho.parent / "dados").resolve()),
        minutos_inatividade=minutos_inatividade,
    )
    caminho.parent.mkdir(parents=True, exist_ok=True)
    # Só o dono lê (no Linux). No Windows, o instalador ajusta as permissões
    # da pasta (módulo 6). O cliente roda na conta do aluno, então essa
    # proteção afasta curiosos, não um administrador: a defesa principal é
    # a cadeia no servidor e o envio rápido.
    descritor = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
        json.dump(asdict(cfg), arquivo, indent=2)
    if os.name == "nt":
        _ocultar_no_windows(caminho)
    return cfg


def _ocultar_no_windows(caminho: Path) -> None:
    try:
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(caminho), 0x02)  # FILE_ATTRIBUTE_HIDDEN
    except Exception:  # noqa: BLE001 — ocultar é cortesia, não segurança
        pass


def carregar(caminho: str | Path = CAMINHO_PADRAO) -> ConfiguracaoCliente:
    caminho = Path(caminho)
    if not caminho.exists():
        raise ErroConfiguracaoCliente(COMO_CONFIGURAR)
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        cfg = ConfiguracaoCliente(**dados)
        Fernet(cfg.chave_fila.encode("ascii"))  # valida a chave
        return cfg
    except (ValueError, TypeError) as erro:
        raise ErroConfiguracaoCliente(f"Configuração {caminho} inválida: {erro}\n\n{COMO_CONFIGURAR}") from erro


def main_configurar(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="python -m cliente configurar")
    parser.add_argument("--servidor", required=True)
    parser.add_argument("--maquina", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--config", default=str(CAMINHO_PADRAO))
    parser.add_argument("--minutos-inatividade", type=float, default=5)
    args = parser.parse_args(argv)
    try:
        cfg = gerar(args.config, args.servidor, args.maquina, args.token,
                    minutos_inatividade=args.minutos_inatividade)
    except ErroConfiguracaoCliente as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1
    print(f"Configuração gravada em {args.config}. Dados locais em {cfg.pasta_dados}.")
    return 0
