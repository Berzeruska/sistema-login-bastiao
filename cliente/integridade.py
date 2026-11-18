"""Hash da versão do cliente: a "impressão digital" dos arquivos instalados.

O cliente manda este hash ao servidor a cada conexão. O adm registra no
servidor o hash da versão oficial (registrar-versao-cliente). Arquivo
alterado, ou cliente que não apresenta hash, deixa a máquina suspeita.
"""

import hashlib
import sys
from pathlib import Path

PASTA_DO_CLIENTE = Path(__file__).resolve().parent


def hash_da_versao(pasta: str | Path | None = None) -> str:
    """SHA-256 sobre (caminho relativo, hash) de cada .py do cliente.

    No .exe gerado pelo PyInstaller (módulo 6), os .py ficam dentro do
    executável; aí o hash é o do próprio .exe.
    """
    if pasta is None and getattr(sys, "frozen", False):
        return hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest()
    pasta = Path(pasta or PASTA_DO_CLIENTE)
    resumo = hashlib.sha256()
    for arquivo in sorted(pasta.rglob("*.py")):
        if "__pycache__" in arquivo.parts:
            continue
        relativo = arquivo.relative_to(pasta).as_posix()
        conteudo = hashlib.sha256(arquivo.read_bytes()).hexdigest()
        resumo.update(f"{relativo}\0{conteudo}\n".encode("utf-8"))
    return resumo.hexdigest()
