"""Configuração do notebook: endereço do site, número da máquina e token.

Na primeira abertura, quem instala digita só o NÚMERO escrito atrás do
notebook. O endereço do site já vem no programa (SITE_DO_PROGRAMA), e o token o
site devolve na hora (POST /api/notebook/configurar). Depois, o site manda a
IMPRESSÃO da senha mestra desta máquina (senha_mestra.py), que também fica
aqui. Nenhum dado de aluno. (Os eventos da máquina guardados sem internet ficam
em pendentes.py, na pasta do usuário.)

O arquivo é legível (e gravável) na conta do aluno, porque o cliente roda sem
administrador: afasta erro e curiosidade, não um ataque. Quem o apagar cai na
tela de configuração, que também cobre o notebook.
"""

import json
import os
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

from . import senha_mestra
from .rede import LimiteDePedidos, SemRede, Servidor, TokenRecusado, e_local

# O site da escola. Vem dentro do programa: ninguém digita endereço no notebook.
# BASTIAO_SITE troca (testes e servidor de teste).
SITE_DO_PROGRAMA = "https://bastiaologincesp.pythonanywhere.com"

MINUTOS_INATIVIDADE = 5  # sem teclado nem mouse: a tela volta e pede o PIN do mesmo aluno
MINUTOS_MAXIMOS_DE_SESSAO = 50  # depois disso, login completo de novo (pode ser o mesmo aluno)


def _pasta_padrao() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Bastiao"
    return Path.home() / ".config" / "bastiao"


CAMINHO_PADRAO = Path(os.environ.get("BASTIAO_CLIENTE_CONFIG") or _pasta_padrao() / "cliente.json")


class ErroConfiguracaoCliente(Exception):
    pass


def site_do_programa() -> str:
    return os.environ.get("BASTIAO_SITE") or SITE_DO_PROGRAMA


@dataclass(frozen=True)
class ConfiguracaoCliente:
    servidor: str
    numero: str
    token: str
    senha_mestra: dict | None = None  # {"geracao": n, "impressao": "pbkdf2_sha256$..."}; nunca a senha
    # Daqui para baixo não vai para o arquivo: quem edita o cliente.json não muda nada disto.
    minutos_inatividade: float = MINUTOS_INATIVIDADE
    minutos_maximos_de_sessao: float = MINUTOS_MAXIMOS_DE_SESSAO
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


def pedir_token_ao_site(servidor: str, numero: str, versao_hash, timeout: float = 8,
                        permitir_local: bool = False) -> str:
    """O notebook se apresenta pelo número; o site cadastra (ou reconhece) e devolve o token."""
    site = Servidor(servidor, "", versao_hash, timeout, permitir_local)
    try:
        resposta = site.pedir("POST", "/api/notebook/configurar", {"numero": numero})
    except LimiteDePedidos as erro:
        raise ErroConfiguracaoCliente(f"Muitas tentativas. Aguarde {erro.segundos} s e tente de novo.") from erro
    except (SemRede, TokenRecusado) as erro:
        raise ErroConfiguracaoCliente("Não consegui falar com o site. Confira a internet (Wi-Fi) e tente de novo."
                                      ) from erro
    if not resposta.ok:
        raise ErroConfiguracaoCliente(resposta.dados.get("mensagem") or "O site recusou este número.")
    try:
        return validar_token(resposta.dados.get("token"))
    except ErroConfiguracaoCliente as erro:
        raise ErroConfiguracaoCliente("Resposta estranha do site. Tente de novo.") from erro


# ---------------------------------------------------------- gravar e ler

def gravar(caminho: str | Path, cfg: ConfiguracaoCliente) -> None:
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_name(caminho.name + ".tmp")
    temporario.unlink(missing_ok=True)
    descritor = os.open(temporario, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
        dados = {"servidor": cfg.servidor, "numero": cfg.numero, "token": cfg.token}
        if cfg.senha_mestra is not None:
            dados["senha_mestra"] = cfg.senha_mestra
        json.dump(dados, arquivo, indent=2)
    os.replace(temporario, caminho)  # nunca fica pela metade


def configurar(caminho: str | Path, servidor, numero, versao_hash,
               permitir_local: bool = False) -> ConfiguracaoCliente:
    servidor, numero = validar_endereco(servidor, permitir_local), validar_numero(numero).upper()
    token = pedir_token_ao_site(servidor, numero, versao_hash, permitir_local=permitir_local)
    cfg = ConfiguracaoCliente(servidor, numero, token)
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
    mestra = dados.get("senha_mestra")
    return ConfiguracaoCliente(validar_endereco(dados.get("servidor"), permitir_local),
                               validar_numero(dados.get("numero")), validar_token(dados.get("token")),
                               mestra if senha_mestra.impressao_valida(mestra) else None)


def gravar_senha_mestra(caminho: str | Path, cfg: ConfiguracaoCliente, mestra: dict) -> bool:
    """Guarda a impressão nova. False = não conseguiu gravar (ex.: o cliente.json é
    de outro usuário do Windows): vale só na memória, até fechar."""
    try:
        gravar(caminho, replace(cfg, senha_mestra=mestra))
    except OSError:
        return False
    return True


def main_configurar(argv=None) -> int:
    import argparse

    from .integridade import hash_para_o_site
    parser = argparse.ArgumentParser(prog="python -m cliente configurar")
    parser.add_argument("--servidor", default=None, help="endereço do site (padrão: o que vem no programa)")
    parser.add_argument("--numero", required=True, help="número escrito atrás do notebook")
    parser.add_argument("--config", default=str(CAMINHO_PADRAO))
    parser.add_argument("--dev", action="store_true", help="aceita http://127.0.0.1 (só para desenvolvimento)")
    args = parser.parse_args(argv)
    try:
        if Path(args.config).exists():
            raise ErroConfiguracaoCliente(f"{args.config} já existe. Apague-o para configurar de novo.")
        cfg = configurar(args.config, args.servidor or site_do_programa(), args.numero, hash_para_o_site, args.dev)
    except ErroConfiguracaoCliente as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1
    print(f"Máquina nº {cfg.numero} configurada em {args.config}.")
    return 0
