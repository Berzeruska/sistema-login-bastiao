"""Ponto de entrada: python -m cliente [--dev] | python -m cliente configurar ...

Sem opções, é a VIGIA (vigia.py): abre a tela de login e a reabre se for
fechada. Com --tela é a tela em si; com --dev, a tela em janela comum, sem vigia.

Este módulo não importa tkinter. A tela chega pela `Interface` (interface.py):
a real (Tkinter) só é criada quando ninguém passa outra, ou seja, quando o
cliente é aberto de propósito. Os testes passam um dublê.

Nada de arquivo de log nem dado de aluno no disco: só a configuração e, na
pasta do usuário, os eventos da máquina que esperam internet (pendentes.py). No
--dev, as mensagens saem no terminal.
"""

import argparse
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

from .armazenamento import Armazenamento
from .configuracao import (CAMINHO_PADRAO, ErroConfiguracaoCliente, carregar, configurar, gravar_senha_mestra,
                           main_configurar, site_do_programa)
from .integridade import hash_para_o_site
from .navegacao import LeitorDeNavegacao
from .interface import Interface, InterfaceTk
from .nucleo import Nucleo, Sentinela, Trabalhador
from .pendentes import Pendentes, avaliar_encerramento_anterior, pasta_padrao
from .plataforma import plataforma_atual
from .rede import Servidor
from .vigia import SAIDA_AUTORIZADA, SAIDA_JA_ABERTA, Guarda, Processos, Vigia, comando, instancia_unica


def montar(cfg, dev: bool = False, caminho_config=CAMINHO_PADRAO) -> Nucleo:
    servidor = Servidor(cfg.servidor, cfg.token, hash_para_o_site, cfg.timeout_s, permitir_local=dev)
    plataforma = plataforma_atual()
    # Histórico do navegador (autorizado pelo TI em 14/12/2026): só no Windows, e não no --dev.
    navegacao = LeitorDeNavegacao(pasta_padrao(caminho_config)) if os.name == "nt" and not dev else None
    nucleo = Nucleo(cfg, servidor, Armazenamento(), plataforma, pendentes=Pendentes(pasta_padrao(caminho_config)),
                    guardar_senha_mestra=lambda mestra: gravar_senha_mestra(caminho_config, cfg, mestra),
                    navegacao=navegacao)
    plataforma.ao_desligar(nucleo.desligamento_comecou, nucleo.desligamento, nucleo.desligamento_cancelado)
    return nucleo


def _carregar_ou_configurar(caminho, interface: Interface, dev: bool):
    """Sem número configurado o notebook não valida ninguém: pede a configuração."""
    try:
        return carregar(caminho, permitir_local=dev)
    except ErroConfiguracaoCliente as erro:
        motivo = str(erro)

    def tentar(numero: str) -> str:
        try:
            configurar(caminho, site_do_programa(), numero, hash_para_o_site, permitir_local=dev)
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
    parser.add_argument("--dev", action="store_true",
                        help="janela comum, que fecha, e aceita http://127.0.0.1 (só para desenvolvimento)")
    for opcao, tipo in (("--vigia-pid", int), ("--adotar", int)):  # uso interno
        parser.add_argument(opcao, type=tipo, help=argparse.SUPPRESS)
    parser.add_argument("--tela", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not args.dev and interface is None and not pode_travar():
        print("A trava só roda em notebooks Windows. Para ver a tela aqui, use --dev.", file=sys.stderr)
        return 2
    if not args.dev and not args.tela:
        return rodar_vigia(args)
    return rodar_tela(args, interface or InterfaceTk())


def pode_travar() -> bool:
    """Fora do Windows a trava não liga nem por engano: com a vigia reabrindo a
    tela, prenderia a máquina de quem está desenvolvendo."""
    return os.name == "nt"


def conferir_encerramento_anterior(pendentes: Pendentes, plataforma, adotando: bool) -> str | None:
    """A vigia começando. Se a marca "rodando" ficou do Bastião anterior, ele não
    terminou direito: guarda a ocorrência (sobe quando houver internet). A vigia
    reaberta pela tela (--adotar) não confere: ali só ela tinha caído, e relançar
    nunca é ocorrência. Depois, marca de novo."""
    tipo = None
    if not adotando:
        marca = pendentes.marca()
        tipo = avaliar_encerramento_anterior(marca, plataforma.hora_do_boot(),
                                             plataforma.desligamento_inesperado_desde)
        if tipo is not None:
            from datetime import datetime, timezone
            pendentes.adicionar(tipo, datetime.now(timezone.utc).replace(microsecond=0),
                                {"marca_desde": str(marca.get("desde"))})
    pendentes.marcar_rodando()
    return tipo


def rodar_vigia(args) -> int:
    lugar = instancia_unica("vigia", args.config)
    if lugar is None:
        return 0  # já há uma vigia: abrir o programa de novo não faz nada
    plataforma = plataforma_atual()
    vigia = Vigia(Processos(), args.config)
    pendentes = Pendentes(pasta_padrao(args.config))

    def windows_desligando():
        vigia.desligamento_comecou()
        pendentes.limpar_rodando()  # terminou direito: o Windows está saindo (desligar, reiniciar, sair)

    plataforma.ao_desligar(vigia.desligamento_comecou, windows_desligando, vigia.desligamento_cancelado)
    # Em segundo plano: ler o registro de eventos do Windows pode levar uns segundos.
    conferencia = threading.Thread(target=conferir_encerramento_anterior,
                                   args=(pendentes, plataforma, bool(args.adotar)), daemon=True)
    conferencia.start()
    if getattr(sys, "frozen", False):
        try:
            plataforma.configurar_inicio_automatico(subprocess.list2cmdline(comando([])))
        except OSError:
            pass  # sem permissão para o registro: a trava funciona, só não abre sozinha no próximo logon
        # Em segundo plano, para não atrasar a tela.
        threading.Thread(target=plataforma.segurar_arquivos, args=(Path(sys.executable).parent,), daemon=True).start()
    try:
        codigo = vigia.rodar(args.adotar)
        conferencia.join(timeout=30)  # senão ela poderia marcar "rodando" depois de limpo
        pendentes.limpar_rodando()  # saída autorizada (senha mestra ou bloqueio desligado)
        return codigo
    finally:
        del lugar


def rodar_tela(args, interface: Interface) -> int:
    lugar = None if args.dev else instancia_unica("tela", args.config)
    if lugar is None and not args.dev:
        return SAIDA_JA_ABERTA
    if args.dev:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    else:
        logging.getLogger("bastiao").addHandler(logging.NullHandler())
    nucleos: list[Nucleo] = []  # ainda não existe durante a configuração
    if args.vigia_pid:
        Guarda(Processos(), args.config, args.vigia_pid,
               desligando=lambda: bool(nucleos) and nucleos[0].desligando()).start()
    cfg = _carregar_ou_configurar(args.config, interface, args.dev)
    if cfg is None:
        return 1

    nucleo = montar(cfg, args.dev, args.config)
    nucleo.vigiar_burla = not args.dev  # no --dev não há trava, logo não há burla
    nucleos.append(nucleo)
    trabalhador, sentinela = Trabalhador(nucleo), Sentinela(nucleo)

    def comecar():
        nucleo.iniciar()
        trabalhador.start()

    sentinela.start()  # não espera a rede
    threading.Thread(target=comecar, daemon=True).start()  # a tela abre sem esperar a rede
    try:
        interface.rodar(nucleo, dev=args.dev)
    finally:
        trabalhador.parar.set()
        sentinela.parar.set()
    if nucleo.precisa_reconfigurar():
        Path(args.config).unlink(missing_ok=True)  # na próxima abertura, pede o número de novo
    return SAIDA_AUTORIZADA if nucleo.saida_autorizada else 0
