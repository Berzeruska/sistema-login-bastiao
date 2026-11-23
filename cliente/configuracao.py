"""Configuração do notebook: endereço do site, número da máquina e token.

É feita uma vez, à mão, na primeira abertura (ou pelo comando `configurar`), e é
a ÚNICA coisa que fica no disco. Nenhum dado de aluno.

Antes de gravar, o site confirma: o token é aceito e o número digitado é o
número daquela máquina no painel. Sem isso, o notebook não é configurado.

O arquivo é legível (e gravável) na conta do aluno, porque o cliente roda sem
administrador: afasta erro e curiosidade, não um ataque. Quem o apagar cai na
tela de configuração, que também cobre o notebook.
"""

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .rede import LimiteDePedidos, SemRede, Servidor, TokenRecusado, e_local

MINUTOS_INATIVIDADE = 2  # sem teclado nem mouse: a tela volta e pede o PIN do mesmo aluno


def _pasta_padrao() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Bastiao"
    return Path.home() / ".config" / "bastiao"


CAMINHO_PADRAO = Path(os.environ.get("BASTIAO_CLIENTE_CONFIG") or _pasta_padrao() / "cliente.json")


class ErroConfiguracaoCliente(Exception):
    pass


@dataclass(frozen=True)
class ConfiguracaoCliente:
    servidor: str
    numero: str
    token: str
    # Daqui para baixo não vai para o arquivo: quem edita o cliente.json não muda nada disto.
    minutos_inatividade: float = MINUTOS_INATIVIDADE
    intervalo_sinal_s: float = 60
    timeout_s: float = 8


# -------------------------------------------------------------- validação

def validar_endereco(texto, permitir_local: bool = False) -> str:
    """'bastiao.exemplo' ou 'https://bastiao.exemplo/' -> 'https://bastiao.exemplo'."""
    texto = (texto if isinstance(texto, str) else "").strip()
    if texto and "://" not in texto:
        texto = "https://" + texto
    try:
        partes = urlsplit(texto)
        host, porta = partes.hostname, partes.port
    except ValueError:
        host = porta = None
        partes = None
    if partes is None or not host or re.search(r"\s", texto):
        raise ErroConfiguracaoCliente("Digite o endereço do site, ex.: https://bastiao.exemplo")
    if partes.path not in ("", "/") or partes.query or partes.fragment or partes.username is not None \
            or partes.password is not None:
        raise ErroConfiguracaoCliente("Digite só o endereço do site, sem nada depois (ex.: sem /painel).")
    if partes.scheme != "https" and not (permitir_local and partes.scheme == "http" and e_local(texto)):
        raise ErroConfiguracaoCliente("O endereço precisa começar com https://")
    nome = f"[{host}]" if ":" in host else host
    return f"{partes.scheme}://{nome}" + (f":{porta}" if porta else "")


def validar_numero(texto) -> str:
    texto = (texto if isinstance(texto, str) else "").strip()
    if not re.fullmatch(r"[A-Za-z0-9-]{1,20}", texto):
        raise ErroConfiguracaoCliente("Digite o número da máquina (o que está escrito atrás do notebook).")
    return texto


def validar_token(texto) -> str:
    texto = (texto if isinstance(texto, str) else "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,200}", texto):
        raise ErroConfiguracaoCliente("Cole o token da máquina, mostrado no painel ao registrá-la.")
    return texto


def confirmar_no_site(cfg: ConfiguracaoCliente, versao_hash: str, permitir_local: bool = False) -> None:
    """O site aceita o token, e o número é o daquela máquina?"""
    servidor = Servidor(cfg.servidor, cfg.token, versao_hash, cfg.timeout_s, permitir_local)
    try:
        resposta = servidor.pedir("GET", "/api/notebook/maquina")
    except TokenRecusado as erro:
        raise ErroConfiguracaoCliente("O site não aceitou este token. Confira ou gere outro no painel.") from erro
    except LimiteDePedidos as erro:
        raise ErroConfiguracaoCliente(f"Muitas tentativas. Aguarde {erro.segundos} s e tente de novo.") from erro
    except SemRede as erro:
        raise ErroConfiguracaoCliente("Não consegui falar com o site. Confira o endereço e a internet.") from erro
    if not resposta.ok:
        raise ErroConfiguracaoCliente(resposta.dados.get("mensagem") or "O site recusou esta máquina.")
    numero, nome = resposta.dados.get("numero"), resposta.dados.get("nome")
    if not numero:
        raise ErroConfiguracaoCliente(f"A máquina {nome} ainda não tem número no painel. Peça ao adm para pôr.")
    if numero != cfg.numero:
        raise ErroConfiguracaoCliente(f"Este token é da máquina {nome}, de número {numero}, e não {cfg.numero}.")


# ---------------------------------------------------------- gravar e ler

def gravar(caminho: str | Path, cfg: ConfiguracaoCliente) -> None:
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_name(caminho.name + ".tmp")
    temporario.unlink(missing_ok=True)
    descritor = os.open(temporario, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
        json.dump({"servidor": cfg.servidor, "numero": cfg.numero, "token": cfg.token}, arquivo, indent=2)
    os.replace(temporario, caminho)  # nunca fica pela metade


def configurar(caminho: str | Path, servidor, numero, token, versao_hash: str,
               permitir_local: bool = False) -> ConfiguracaoCliente:
    cfg = ConfiguracaoCliente(validar_endereco(servidor, permitir_local), validar_numero(numero), validar_token(token))
    confirmar_no_site(cfg, versao_hash, permitir_local)
    try:
        gravar(caminho, cfg)
    except OSError as erro:
        raise ErroConfiguracaoCliente(f"Não consegui gravar {caminho}: {erro}") from erro
    return cfg


def carregar(caminho: str | Path = CAMINHO_PADRAO, permitir_local: bool = False) -> ConfiguracaoCliente:
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
        if not isinstance(dados, dict):
            raise ValueError("não é um objeto")
    except FileNotFoundError as erro:
        raise ErroConfiguracaoCliente("Este notebook ainda não foi configurado.") from erro
    except (OSError, ValueError) as erro:
        raise ErroConfiguracaoCliente(f"A configuração deste notebook está ilegível: {erro}") from erro
    return ConfiguracaoCliente(validar_endereco(dados.get("servidor"), permitir_local),
                               validar_numero(dados.get("numero")), validar_token(dados.get("token")))


def main_configurar(argv=None) -> int:
    import argparse

    from .integridade import hash_da_versao
    parser = argparse.ArgumentParser(prog="python -m cliente configurar")
    parser.add_argument("--servidor", required=True, help="endereço do site, ex.: https://bastiao.exemplo")
    parser.add_argument("--numero", required=True, help="número escrito atrás do notebook")
    parser.add_argument("--token", required=True, help="token mostrado no painel ao registrar a máquina")
    parser.add_argument("--config", default=str(CAMINHO_PADRAO))
    parser.add_argument("--dev", action="store_true", help="aceita http://127.0.0.1 (só para desenvolvimento)")
    args = parser.parse_args(argv)
    try:
        if Path(args.config).exists():
            raise ErroConfiguracaoCliente(f"{args.config} já existe. Apague-o para configurar de novo.")
        cfg = configurar(args.config, args.servidor, args.numero, args.token, hash_da_versao(), args.dev)
    except ErroConfiguracaoCliente as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1
    print(f"Máquina nº {cfg.numero} configurada em {args.config}.")
    return 0
