"""Backup diário: banco e âncora, cada um para o seu destino fora do servidor.

    python -m implantar.backup --conf /etc/bastiao/implantacao.conf

- Nunca sobrescreve nem apaga uma cópia anterior; a âncora também vai datada
  (um servidor adulterado não troca a cópia boa).
- O servidor.json (pepper) NÃO entra: a cópia dele é outra, à parte.
- Se a cadeia estiver quebrada, a cópia é feita assim mesmo (é a prova), a âncora
  não é gravada, e o comando termina com erro.

Saída: 0 = tudo certo; 1 = algo não foi copiado; 2 = copiado, mas a cadeia tem problema.
"""

import argparse
import contextlib
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from servidor import cadeia
from servidor.banco import FUSO_TELA, ErroBanco, agora_utc, conectar, copiar_banco, para_texto

from .conf import Conf, Destino, ErroConf, ler


class ErroBackup(Exception):
    pass


def _sha256(caminho: Path) -> str:
    with caminho.open("rb") as arquivo:
        return hashlib.file_digest(arquivo, "sha256").hexdigest()


def _enviar_para_pasta(origem: Path, destino: Destino, conf: Conf) -> None:
    pasta = Path(destino.pasta)
    if not pasta.is_dir():  # não cria: a pasta que falta costuma ser um disco que não montou
        raise ErroBackup(f"{pasta} não existe (o disco de backup está montado?)")
    if not conf.backup_mesmo_disco and pasta.stat().st_dev == Path(conf.pasta_dados).stat().st_dev:
        raise ErroBackup(f"{pasta} está no mesmo disco dos dados (o disco de backup está montado?)")
    final = pasta / origem.name
    if final.exists():
        raise ErroBackup(f"{final} já existe; nada foi sobrescrito")
    parcial = pasta / f".{origem.name}.parcial"
    descritor = os.open(parcial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descritor, "wb") as saida, origem.open("rb") as entrada:
            shutil.copyfileobj(entrada, saida)
            saida.flush()
            os.fsync(saida.fileno())
        os.rename(parcial, final)
    except BaseException:
        with contextlib.suppress(OSError):
            parcial.unlink()  # só o pedaço que ESTE backup começou
        raise
    if _sha256(final) != _sha256(origem):
        raise ErroBackup(f"{final} saiu diferente do original")


def comandos_rsync(origem: Path, destino: Destino, conf: Conf) -> tuple[list, list]:
    """(enviar, conferir). Conferir não escreve nada: lista o que estiver diferente."""
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=20"]
    if conf.backup_chave_ssh:
        ssh += ["-i", conf.backup_chave_ssh, "-o", "IdentitiesOnly=yes"]
    base = ["rsync", "--times", "-e", shlex.join(ssh)]
    alvo = [str(origem), f"{destino.maquina}:{destino.pasta}/"]
    return ([*base, "--ignore-existing", "--chmod=F600", *alvo],
            [*base, "--checksum", "--dry-run", "--itemize-changes", *alvo])


def _enviar_por_rsync(origem: Path, destino: Destino, conf: Conf) -> None:
    for passo, comando in zip(("enviar", "conferir"), comandos_rsync(origem, destino, conf)):
        try:
            r = subprocess.run(comando, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=1500)
        except (OSError, subprocess.TimeoutExpired) as erro:
            raise ErroBackup(f"{destino}: {erro}") from erro
        if r.returncode != 0:
            raise ErroBackup(f"{destino}: falhou ao {passo}: {r.stderr.strip()[-300:]}")
    if r.stdout.strip():
        raise ErroBackup(f"{destino}: a cópia de {origem.name} saiu diferente do original")


def enviar(origem: Path, destino: Destino, conf: Conf) -> None:
    try:
        (_enviar_por_rsync if destino.maquina else _enviar_para_pasta)(origem, destino, conf)
    except OSError as erro:
        raise ErroBackup(f"{destino}: {erro}") from erro


def fazer(conf: Conf, agora=None, enviar=enviar, avisar=print) -> int:
    if not conf.tem_backup:
        raise ErroConf("BACKUP_BANCO e BACKUP_ANCORA estão vazios: não há para onde copiar")
    if not Path(conf.banco).exists():  # conectar() criaria um banco vazio
        raise ErroBackup(f"o banco {conf.banco} não existe")
    agora = agora or agora_utc()
    marca = agora.astimezone(FUSO_TELA).strftime("%Y-%m-%d-%H%M%S")
    falhas, alertas = [], []
    # Área de trabalho: some no fim. O original continua no lugar dele.
    with tempfile.TemporaryDirectory(prefix=".backup-", dir=conf.pasta_dados) as trabalho:
        trabalho = Path(trabalho)
        con = conectar(conf.banco)
        try:
            try:
                cadeia.gravar_ancora(con, conf.arquivo_ancora, para_texto(agora))
            except ValueError as erro:
                alertas.append(f"{erro} Rode verificar-cadeia para ver onde.")
            copia = copiar_banco(con, trabalho / f"bastiao-{marca}.sqlite3", agora)
        finally:
            con.close()
        con = conectar(copia)
        try:
            if not alertas and cadeia.verificar_tudo(con, conf.arquivo_ancora):
                alertas.append("A cadeia não confere na cópia do banco.")
        finally:
            con.close()

        remessas = [(copia, conf.backup_banco)]
        if Path(conf.arquivo_ancora).exists():
            copia_ancora = trabalho / f"ancoras-{marca}.jsonl"
            shutil.copyfile(conf.arquivo_ancora, copia_ancora)
            remessas.append((copia_ancora, conf.backup_ancora))
        for origem, destino in remessas:  # a falha de um destino não impede o outro
            try:
                enviar(origem, destino, conf)
                avisar(f"Copiado e conferido: {origem.name} -> {destino}")
            except ErroBackup as erro:
                falhas.append(str(erro))
    for texto in falhas:
        avisar(f"FALHA NO BACKUP: {texto}")
    for texto in alertas:
        avisar(f"ATENÇÃO, CADEIA: {texto}")
    return 1 if falhas else 2 if alertas else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m implantar.backup")
    parser.add_argument("--conf", required=True)
    args = parser.parse_args(argv)
    try:
        return fazer(ler(args.conf))
    except (ErroConf, ErroBackup, ErroBanco, OSError) as erro:
        print(f"FALHA NO BACKUP: {erro}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
