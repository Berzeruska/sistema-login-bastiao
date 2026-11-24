"""Hash da versão do cliente: a "impressão digital" dos arquivos instalados.

O cliente manda este hash ao servidor a cada conexão. O servidor conhece o da
versão publicada (publicar-cliente). Arquivo alterado, a mais ou a menos, ou
cliente que não apresenta hash, deixa a máquina suspeita.
"""

import hashlib
import sys
import time
from pathlib import Path

PASTA_DO_CLIENTE = Path(__file__).resolve().parent
NOME_DO_EXE = "Bastiao.exe"
# O Windows cria estes sozinho (ícone, miniaturas); não são programa.
IGNORADOS = {"desktop.ini", "thumbs.db"}


def hash_da_lista(itens) -> str:
    """SHA-256 sobre [(caminho relativo com "/", SHA-256 do conteúdo)], em ordem.

    O servidor faz a mesma conta sobre o .zip publicado (servidor/pacote.py)."""
    resumo = hashlib.sha256()
    for relativo, conteudo in sorted(itens):
        resumo.update(f"{relativo}\0{conteudo}\n".encode("utf-8"))
    return resumo.hexdigest()


def arquivos_instalados(pasta: Path) -> list[Path]:
    return [a for a in pasta.rglob("*") if a.is_file() and a.name.lower() not in IGNORADOS]


def hash_da_pasta(pasta: str | Path) -> str:
    """O programa empacotado: TODO arquivo da pasta conta, inclusive um a mais
    (uma .dll posta ao lado do .exe seria carregada por ele)."""
    pasta = Path(pasta)
    return hash_da_lista((a.relative_to(pasta).as_posix(), hashlib.sha256(a.read_bytes()).hexdigest())
                         for a in arquivos_instalados(pasta))


def hash_da_versao(pasta: str | Path | None = None) -> str:
    """No notebook, o hash da pasta do programa; no código-fonte, o de cada .py.
    Uma pasta com o Bastiao.exe dentro também é o programa empacotado."""
    if pasta is None and getattr(sys, "frozen", False):
        return hash_da_pasta(Path(sys.executable).parent)
    pasta = Path(pasta or PASTA_DO_CLIENTE)
    if (pasta / NOME_DO_EXE).is_file():
        return hash_da_pasta(pasta)
    return hash_da_lista((a.relative_to(pasta).as_posix(), hashlib.sha256(a.read_bytes()).hexdigest())
                         for a in pasta.rglob("*.py") if "__pycache__" not in a.parts)


def hash_para_o_site(tentativas: int = 3, dormir=time.sleep) -> str:
    """Nunca levanta erro. Um arquivo preso (antivírus lendo) ganha nova tentativa;
    se não der, "" = não apresenta hash, e o site trata a máquina como suspeita."""
    for restam in range(tentativas - 1, -1, -1):
        try:
            return hash_da_versao()
        except OSError:
            if restam:
                dormir(0.5)
    return ""
