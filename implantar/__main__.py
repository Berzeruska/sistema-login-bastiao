"""python3 -m implantar <comando> --conf /etc/bastiao/implantacao.conf

conferir   só lê a configuração e diz se ela serve
gerar      escreve os arquivos numa pasta, para o TI ler antes (não instala nada)
instalar   instala ou atualiza (precisa de root); pode ser repetido
"""

import argparse
import contextlib
import grp
import json
import os
import pwd
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import modelos
from .conf import CAMINHO, PROIBIDAS, Conf, ErroConf, dentro, ler

ORIGEM = Path(__file__).resolve().parent.parent
PARTES = ("servidor", "cliente", "implantar")  # o que é trocado a cada atualização
MARCA_DA_PASTA = ".programa-do-bastiao"


class ErroInstalacao(Exception):
    pass


def rodar(*comando, **opcoes):
    r = subprocess.run([str(c) for c in comando], capture_output=True, text=True, stdin=subprocess.DEVNULL, **opcoes)
    if r.returncode != 0:
        raise ErroInstalacao(f"falhou: {' '.join(map(str, comando))}\n{(r.stderr or r.stdout).strip()[-800:]}")
    return r.stdout


def passo(texto):
    print(f"- {texto}", flush=True)


# ------------------------------------------------------- conferências antes de mexer

def conferir_arquivo_conf(caminho: Path) -> None:
    """O conf decide o que o root instala: só o root pode escrever nele."""
    if not CAMINHO.fullmatch(str(caminho)) or any(dentro(str(caminho), p) for p in PROIBIDAS):
        raise ErroInstalacao(f"ponha o arquivo em /etc/bastiao/ (está em {caminho})")
    for alvo in (caminho, caminho.parent):
        info = alvo.stat()
        if info.st_uid != 0 or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise ErroInstalacao(f"{alvo} precisa ser do root, sem escrita para mais ninguém")


def conferir_maquina(conf: Conf, substituir_caddyfile: bool) -> None:
    if os.geteuid() != 0:
        raise ErroInstalacao("rode com sudo")
    if sys.version_info < (3, 11):
        raise ErroInstalacao("precisa de Python 3.11 ou superior")
    faltam = [p for p in ("caddy", "systemctl", "runuser", "useradd") + (("rsync", "ssh") if conf.tem_remoto() else ())
              if not shutil.which(p)]
    if faltam:
        raise ErroInstalacao(f"faltam programas: {', '.join(faltam)} (veja o guia: apt install)")
    programa = Path(conf.pasta_programa)
    if programa.exists() and any(programa.iterdir()) and not (programa / MARCA_DA_PASTA).exists():
        raise ErroInstalacao(f"{programa} já tem outra coisa dentro: escolha outra PASTA_PROGRAMA")
    if ORIGEM == programa.resolve():
        raise ErroInstalacao("rode a partir da cópia nova do programa, e não da instalada")
    if Path(conf.banco).exists() and not Path(conf.arquivo_servidor_json).exists():
        raise ErroInstalacao(f"há um banco em {conf.banco}, mas falta {conf.arquivo_servidor_json}. Devolva a cópia "
                             "dele: gerar outro invalidaria todos os PINs.")
    caddy = Path(conf.arquivo_caddy)
    if caddy.exists() and modelos.MARCA not in caddy.read_text(encoding="utf-8") and not substituir_caddyfile:
        raise ErroInstalacao(f"{caddy} já existe e não é do Bastião. Se este VPS é só dele, repita com "
                             "--substituir-caddyfile (o atual fica guardado ao lado).")


# ------------------------------------------------------------------ passos

def escrever(caminho, texto: str, modo: int) -> None:
    """Troca de uma vez: nunca fica um arquivo pela metade."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    provisorio = caminho.with_name(f".{caminho.name}.novo")
    provisorio.write_text(texto, encoding="utf-8")
    provisorio.chmod(modo)
    os.replace(provisorio, caminho)


def criar_usuario(conf: Conf) -> None:
    try:
        pwd.getpwnam(conf.usuario)
    except KeyError:
        passo(f"cria o usuário {conf.usuario}, sem login")
        rodar("useradd", "--system", "--user-group", "--home-dir", conf.pasta_dados, "--no-create-home",
              "--shell", "/usr/sbin/nologin", conf.usuario)


def pasta_do_servico(conf: Conf, pasta: Path) -> None:
    """Só assume uma pasta nova, vazia ou que já é do serviço: nunca muda o dono de uma alheia."""
    dono, grupo = pwd.getpwnam(conf.usuario).pw_uid, grp.getgrnam(conf.usuario).gr_gid
    if pasta.exists() and pasta.stat().st_uid != dono and any(a.name != "lost+found" for a in pasta.iterdir()):
        raise ErroInstalacao(f"{pasta} já existe, tem coisas dentro e não é do usuário {conf.usuario}")
    pasta.mkdir(parents=True, exist_ok=True)
    os.chown(pasta, dono, grupo)
    pasta.chmod(0o700)


def criar_pastas(conf: Conf, arquivo_conf: Path) -> None:
    grupo = grp.getgrnam(conf.usuario).gr_gid
    for pasta in (Path(conf.pasta_dados), Path(conf.arquivo_ancora).parent):
        pasta_do_servico(conf, pasta)
    Path(conf.arquivo_servidor_json).parent.mkdir(parents=True, exist_ok=True)
    os.chown(arquivo_conf, 0, grupo)
    arquivo_conf.chmod(0o640)
    try:
        rodar("runuser", "-u", conf.usuario, "--", "test", "-r", arquivo_conf)
    except ErroInstalacao as erro:
        raise ErroInstalacao(f"o usuário {conf.usuario} não consegue ler {arquivo_conf}: confira a pasta") from erro


def preparar_python(conf: Conf) -> None:
    """Antes de parar o serviço: se faltar internet aqui, o site continua no ar."""
    programa = Path(conf.pasta_programa)
    programa.mkdir(parents=True, exist_ok=True)
    (programa / MARCA_DA_PASTA).touch()
    if not (programa / ".venv" / "bin" / "pip").exists():
        rodar(sys.executable, "-m", "venv", "--clear", programa / ".venv")
    rodar(programa / ".venv" / "bin" / "pip", "install", "--quiet", "--disable-pip-version-check",
          "-r", ORIGEM / "requirements-servidor.txt")


def copiar_programa(conf: Conf) -> None:
    passo(f"programa em {conf.pasta_programa} (do root: o serviço não altera o próprio código)")
    programa = Path(conf.pasta_programa)
    for parte in PARTES:
        if (programa / parte).exists():
            shutil.rmtree(programa / parte)
        shutil.copytree(ORIGEM / parte, programa / parte, ignore=shutil.ignore_patterns("__pycache__", "teste"))
        for caminho in (programa / parte, *(programa / parte).rglob("*")):
            os.chown(caminho, 0, 0, follow_symlinks=False)
            caminho.chmod(0o755 if caminho.is_dir() else 0o644)
    programa.chmod(0o755)


def criar_servidor_json(conf: Conf) -> None:
    destino = Path(conf.arquivo_servidor_json)
    grupo = grp.getgrnam(conf.usuario).gr_gid
    if not destino.exists():
        passo(f"gera {destino} (pepper novo; calibra o PIN nesta máquina)")
        with tempfile.TemporaryDirectory(dir=destino.parent) as pasta:
            gerado = Path(pasta) / "servidor.json"
            # Banco na memória: quem cria o de verdade é o serviço, com o usuário dele.
            rodar(Path(conf.pasta_programa) / ".venv/bin/python", "-m", "servidor", "--banco", ":memory:", "--config",
                  gerado, "instalar", "--arquivo-ancora", conf.arquivo_ancora, cwd=conf.pasta_programa, umask=0o077)
            os.rename(gerado, destino)
    if (ancora := json.loads(destino.read_text(encoding="utf-8")).get("arquivo_ancora")) != conf.arquivo_ancora:
        print(f"  AVISO: em {destino}, arquivo_ancora é {ancora!r}; o backup usa {conf.arquivo_ancora!r}. Iguale os dois.")
    os.chown(destino, 0, grupo)  # o serviço lê, mas não altera
    destino.chmod(0o640)


def validar_caddyfile(conf: Conf) -> None:
    with tempfile.TemporaryDirectory() as pasta:
        novo = Path(pasta) / "Caddyfile"
        novo.write_text(modelos.caddyfile(conf), encoding="utf-8")
        rodar("caddy", "validate", "--adapter", "caddyfile", "--config", novo)


def escrever_gerados(conf: Conf, arquivo_conf: Path) -> None:
    caddy = Path(conf.arquivo_caddy)
    if caddy.exists() and modelos.MARCA not in caddy.read_text(encoding="utf-8"):
        guardado = caddy.with_name(f"{caddy.name}.antes-do-bastiao-{time.strftime('%Y%m%d%H%M%S')}")
        shutil.copy2(caddy, guardado)
        passo(f"Caddyfile anterior guardado em {guardado}")
    for caminho, (texto, modo) in modelos.gerar(conf, str(arquivo_conf)).items():
        escrever(caminho, texto, modo)
    passo("Caddyfile e serviços escritos")


def responde(conf: Conf) -> bool:
    """No ar e recusando HTTP comum (403), como deve ser."""
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{conf.porta}/painel/login", timeout=3)
        raise ErroInstalacao("o Bastião aceitou um pedido sem HTTPS: confira modo_local no servidor.json")
    except urllib.error.HTTPError as erro:
        return erro.code == 403
    except OSError:
        return False


def ligar(conf: Conf) -> None:
    rodar("systemctl", "daemon-reload")
    rodar("systemctl", "enable", "--quiet", "bastiao.service")
    rodar("systemctl", "restart", "bastiao.service")
    for _ in range(40):
        if responde(conf):
            break
        time.sleep(0.5)
    else:
        with contextlib.suppress(ErroInstalacao):
            print(rodar("journalctl", "-u", "bastiao", "-n", "15", "--no-pager"))
        raise ErroInstalacao("o serviço não respondeu em 20 segundos (registro acima)")
    passo(f"serviço no ar em 127.0.0.1:{conf.porta}, recusando pedido sem HTTPS")
    rodar("systemctl", "enable", "--quiet", "caddy")
    rodar("systemctl", "reload-or-restart", "caddy")
    passo(f"Caddy atendendo https://{conf.dominio}/painel/")
    if conf.tem_backup:
        rodar("systemctl", "enable", "--quiet", "bastiao-backup.timer")
        rodar("systemctl", "restart", "bastiao-backup.timer")
        passo(f"backup diário às {conf.backup_hora} (Brasília): {conf.backup_banco} e {conf.backup_ancora}")
        print("  Rode já o primeiro: sudo systemctl start bastiao-backup && journalctl -u bastiao-backup -n 5")
        return
    for unidade in ("bastiao-backup.timer", "bastiao-backup.service"):
        if (Path(modelos.SYSTEMD) / unidade).exists():
            rodar("systemctl", "disable", "--now", "--quiet", unidade)
            (Path(modelos.SYSTEMD) / unidade).unlink()
    rodar("systemctl", "daemon-reload")
    print("  ATENÇÃO: SEM BACKUP. Preencha BACKUP_BANCO e BACKUP_ANCORA e rode de novo, antes de qualquer dado real.")


def instalar(conf: Conf, arquivo_conf: Path, substituir_caddyfile: bool) -> None:
    conferir_maquina(conf, substituir_caddyfile)
    conferir_arquivo_conf(arquivo_conf)
    os.umask(0o022)
    criar_usuario(conf)
    criar_pastas(conf, arquivo_conf)
    preparar_python(conf)
    validar_caddyfile(conf)
    # Daqui para a frente o serviço fica parado por alguns segundos.
    subprocess.run(["systemctl", "stop", "bastiao.service"], capture_output=True)
    copiar_programa(conf)
    criar_servidor_json(conf)
    escrever_gerados(conf, arquivo_conf)
    ligar(conf)
    print(f"\nPronto. Na primeira vez: sudo {conf.pasta_programa}/bastiao criar-adm")
    print(f"Copie {conf.arquivo_servidor_json} para dois lugares fora daqui, separados do backup do banco.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m implantar", description="Implantação do Bastião num VPS")
    sub = parser.add_subparsers(dest="comando", required=True)
    for nome, ajuda in (("conferir", "só confere a configuração"), ("gerar", "escreve os arquivos numa pasta"),
                        ("instalar", "instala ou atualiza (root)")):
        p = sub.add_parser(nome, help=ajuda)
        p.add_argument("--conf", required=True, help="o implantacao.conf preenchido")
        if nome == "gerar":
            p.add_argument("--saida", required=True, help="pasta nova, para leitura")
        if nome == "instalar":
            p.add_argument("--substituir-caddyfile", action="store_true", help="troca um Caddyfile que não é do Bastião")
    args = parser.parse_args(argv)
    arquivo_conf = Path(args.conf).resolve()
    try:
        conf = ler(arquivo_conf)
        if args.comando == "conferir":
            print(f"Configuração válida para {conf.dominio}."
                  + ("" if conf.tem_backup else " ATENÇÃO: sem destino de backup."))
        elif args.comando == "gerar":
            for caminho, (texto, modo) in modelos.gerar(conf, str(arquivo_conf)).items():
                escrever(Path(args.saida) / caminho.lstrip("/"), texto, modo)
            print(f"Arquivos em {args.saida}. Nada foi instalado.")
        else:
            instalar(conf, arquivo_conf, args.substituir_caddyfile)
        return 0
    except (ErroConf, ErroInstalacao, OSError) as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
