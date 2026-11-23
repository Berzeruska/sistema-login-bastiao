"""Ponto de entrada: python -m cliente [--dev] | python -m cliente configurar ...

Este módulo não importa tkinter. A tela chega pela `Interface` (interface.py):
a real (Tkinter) só é criada quando ninguém passa outra, ou seja, quando o
cliente é aberto de propósito. Os testes passam um dublê.

Nada de arquivo de log: no disco do notebook fica só a configuração. No --dev,
as mensagens saem no terminal.
"""

import argparse
import logging
import sys
import threading

from .armazenamento import Armazenamento
from .configuracao import CAMINHO_PADRAO, ErroConfiguracaoCliente, carregar, configurar, main_configurar
from .integridade import hash_da_versao
from .interface import Interface, InterfaceTk
from .nucleo import Nucleo, Trabalhador
from .plataforma import plataforma_atual
from .rede import Servidor


def montar(cfg, dev: bool = False) -> Nucleo:
    servidor = Servidor(cfg.servidor, cfg.token, hash_da_versao(), cfg.timeout_s, permitir_local=dev)
    plataforma = plataforma_atual()
    nucleo = Nucleo(cfg, servidor, Armazenamento(), plataforma)
    plataforma.ao_desligar(nucleo.desligamento)
    return nucleo


def _carregar_ou_configurar(caminho, interface: Interface, dev: bool):
    """Sem número configurado o notebook não valida ninguém: pede a configuração."""
    try:
        return carregar(caminho, permitir_local=dev)
    except ErroConfiguracaoCliente as erro:
        motivo = str(erro)

    def tentar(servidor: str, numero: str, token: str) -> str:
        try:
            configurar(caminho, servidor, numero, token, hash_da_versao(), permitir_local=dev)
        except ErroConfiguracaoCliente as erro:
            return str(erro)
        return ""

    return carregar(caminho, permitir_local=dev) if interface.configurar(motivo, tentar, dev) else None


def main(argv=None, interface: Interface | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "configurar":
        return main_configurar(argv[1:])
    parser = argparse.ArgumentParser(prog="python -m cliente")
    parser.add_argument("--config", default=str(CAMINHO_PADRAO))
    parser.add_argument("--dev", action="store_true", help="janela comum, que fecha, e aceita http://127.0.0.1 (só para desenvolvimento)")
    args = parser.parse_args(argv)
    interface = interface or InterfaceTk()
    if args.dev:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    else:
        logging.getLogger("bastiao").addHandler(logging.NullHandler())
    cfg = _carregar_ou_configurar(args.config, interface, args.dev)
    if cfg is None:
        return 1

    nucleo = montar(cfg, args.dev)
    nucleo.vigiar_burla = not args.dev  # no --dev não há trava, logo não há burla
    trabalhador = Trabalhador(nucleo)

    def comecar():
        nucleo.iniciar()
        trabalhador.start()

    threading.Thread(target=comecar, daemon=True).start()  # a tela abre sem esperar a rede
    try:
        interface.rodar(nucleo, dev=args.dev)
    finally:
        trabalhador.parar.set()
    return 0
