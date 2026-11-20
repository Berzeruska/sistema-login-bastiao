"""Ponto de entrada: python -m cliente [--dev] | python -m cliente configurar ...

Este módulo não importa tkinter. A tela chega pela `Interface` (interface.py):
a real (Tkinter) só é criada quando ninguém passa outra, ou seja, quando o
cliente é aberto de propósito. Os testes passam um dublê.
"""

import argparse
import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .armazenamento import Armazenamento
from .configuracao import CAMINHO_PADRAO, ErroConfiguracaoCliente, carregar, main_configurar
from .integridade import hash_da_versao
from .interface import Interface, InterfaceTk
from .nucleo import Nucleo, Trabalhador
from .plataforma import plataforma_atual
from .rede import Servidor


def montar(cfg) -> Nucleo:
    servidor = Servidor(cfg.servidor, cfg.token, hash_da_versao(), cfg.timeout_s)
    armazenamento = Armazenamento(cfg.pasta_dados, cfg.chave_fila)
    plataforma = plataforma_atual()
    nucleo = Nucleo(cfg, servidor, armazenamento, plataforma)
    plataforma.ao_desligar(nucleo.desligamento)
    return nucleo


def main(argv=None, interface: Interface | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "configurar":
        return main_configurar(argv[1:])
    parser = argparse.ArgumentParser(prog="python -m cliente")
    parser.add_argument("--config", default=str(CAMINHO_PADRAO))
    parser.add_argument("--dev", action="store_true", help="janela comum, que fecha (só para desenvolvimento)")
    args = parser.parse_args(argv)
    interface = interface or InterfaceTk()
    try:
        cfg = carregar(args.config)
    except ErroConfiguracaoCliente as erro:
        print(erro, file=sys.stderr)
        interface.mostrar_erro(str(erro))
        return 1

    Path(cfg.pasta_dados).mkdir(parents=True, exist_ok=True)
    manipulador = RotatingFileHandler(Path(cfg.pasta_dados) / "cliente.log", maxBytes=200_000, backupCount=2,
                                      encoding="utf-8")
    manipulador.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.getLogger("bastiao").addHandler(manipulador)
    logging.getLogger("bastiao").setLevel(logging.INFO)

    nucleo = montar(cfg)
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
        logging.getLogger("bastiao").removeHandler(manipulador)
        manipulador.close()
    return 0
