"""O .zip do programa dos notebooks: confere antes de publicar e calcula os hashes.

Só a biblioteca padrão: o GitHub Actions usa este módulo para conferir o pacote
que acabou de gerar (empacotar/zipar.py).
"""

import hashlib
import io
import re
import stat
import zipfile
from dataclasses import dataclass

from cliente.integridade import IGNORADOS, NOME_DO_EXE, hash_da_lista

PASTA = "Bastiao"  # tudo no .zip fica dentro desta pasta
MAXIMO_ZIP = 100_000_000
MAXIMO_ABERTO = 300_000_000
MAXIMO_ARQUIVOS = 5_000
_PARTE = re.compile(r"[A-Za-z0-9_+\-.,@ ()]{1,120}")
_RESERVADOS = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.I)


class ErroPacote(Exception):
    pass


@dataclass(frozen=True)
class Pacote:
    sha256: str       # do .zip
    exe_sha256: str   # do Bastiao.exe, para o antivírus
    versao_hash: str  # o que o notebook apresenta ao site
    arquivos: int
    tamanho: int      # do .zip


def _nome_seguro(nome: str) -> bool:
    partes = nome.split("/")
    return (len(partes) >= 2 and partes[0] == PASTA
            and all(_PARTE.fullmatch(p) and not p.endswith((".", " ")) and not _RESERVADOS.fullmatch(p) for p in partes))


def conferir(conteudo: bytes) -> Pacote:
    if len(conteudo) > MAXIMO_ZIP:
        raise ErroPacote("o .zip é grande demais")
    try:
        with zipfile.ZipFile(io.BytesIO(conteudo)) as pacote:
            return _conferir(pacote, conteudo)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError, EOFError, ValueError) as erro:
        raise ErroPacote(f"não é um .zip válido ({erro})") from erro


def _conferir(pacote: zipfile.ZipFile, conteudo: bytes) -> Pacote:
    entradas = [e for e in pacote.infolist() if not e.is_dir()]
    if len(entradas) > MAXIMO_ARQUIVOS or sum(e.file_size for e in entradas) > MAXIMO_ABERTO:
        raise ErroPacote("o .zip tem arquivos demais ou fica grande demais aberto")
    vistos, itens, exe_sha256 = set(), [], ""
    for entrada in entradas:
        nome = entrada.filename
        if not _nome_seguro(nome) or nome.rpartition("/")[2].lower() in IGNORADOS:
            raise ErroPacote(f"nome não aceito no .zip: {nome!r}")
        if stat.S_ISLNK(entrada.external_attr >> 16):
            raise ErroPacote(f"atalho não aceito no .zip: {nome!r}")
        if nome.lower() in vistos:  # no Windows, um substituiria o outro
            raise ErroPacote(f"nome repetido no .zip: {nome!r}")
        vistos.add(nome.lower())
        dados = pacote.read(entrada)  # o zipfile para no tamanho declarado e confere o CRC
        hash_ = hashlib.sha256(dados).hexdigest()
        if nome == f"{PASTA}/{NOME_DO_EXE}":
            if not dados.startswith(b"MZ"):
                raise ErroPacote(f"o {NOME_DO_EXE} do .zip não é um programa do Windows")
            exe_sha256 = hash_
        itens.append((nome.partition("/")[2], hash_))
    if not exe_sha256 or not any(n.startswith("_internal/") for n, _ in itens):
        raise ErroPacote(f"o .zip precisa ter {PASTA}/{NOME_DO_EXE} e {PASTA}/_internal/")
    return Pacote(hashlib.sha256(conteudo).hexdigest(), exe_sha256, hash_da_lista(itens), len(itens), len(conteudo))
