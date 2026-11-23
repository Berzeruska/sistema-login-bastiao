"""Processos de verdade para testar a vigia, sem janela nenhuma.

Usado por test_online_etapa5.py. A "tela" aqui só anota o pid e dorme.
Uso: python vigia_de_mentira.py --config <arquivo> [--tela --vigia-pid N] [--adotar N]
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cliente import vigia  # noqa: E402

vigia.comando = lambda argumentos: [sys.executable, str(Path(__file__).resolve()), *argumentos]

parser = argparse.ArgumentParser()
parser.add_argument("--config", required=True)
parser.add_argument("--tela", action="store_true")
parser.add_argument("--vigia-pid", type=int)
parser.add_argument("--adotar", type=int)
args = parser.parse_args()


def anotar(papel):
    import os
    with open(args.config + ".log", "a") as arquivo:
        arquivo.write(f"{papel} {os.getpid()}\n")


lugar = vigia.instancia_unica("tela" if args.tela else "vigia", args.config)
if lugar is None:
    sys.exit(vigia.SAIDA_JA_ABERTA if args.tela else 0)
if args.tela:
    vigia.Guarda(vigia.Processos(), args.config, args.vigia_pid).start()
    anotar("tela")
    while not Path(args.config + ".fechar").exists():  # o "adm" mandou fechar
        time.sleep(0.05)
        if not Path(args.config).exists():
            sys.exit(1)  # o teste acabou: não deixar processo para trás
    sys.exit(vigia.SAIDA_AUTORIZADA)
anotar("vigia")


class VigiaDoTeste(vigia.Vigia):
    def _tentar_abrir(self):
        if not Path(self.config).exists():
            sys.exit(0)
        return super()._tentar_abrir()


sys.exit(VigiaDoTeste(vigia.Processos(), args.config).rodar(args.adotar))
