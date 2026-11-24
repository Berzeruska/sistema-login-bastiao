"""Faz o Bastiao.zip que vai para o painel, e confere com a mesma conta do site.

    python empacotar/zipar.py dist/Bastiao dist/Bastiao.zip
"""

import os
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cliente.integridade import arquivos_instalados, hash_da_pasta  # noqa: E402
from servidor.pacote import PASTA, conferir  # noqa: E402

DATA_FIXA = (2026, 1, 1, 0, 0, 0)  # os mesmos arquivos dão o mesmo .zip


def zipar(pasta: Path, saida: Path):
    arquivos = sorted((a.relative_to(pasta).as_posix(), a) for a in arquivos_instalados(pasta))
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as pacote:
        for relativo, arquivo in arquivos:
            entrada = zipfile.ZipInfo(f"{PASTA}/{relativo}", DATA_FIXA)
            entrada.compress_type, entrada.create_system = zipfile.ZIP_DEFLATED, 0
            pacote.writestr(entrada, arquivo.read_bytes())
    conferido = conferir(saida.read_bytes())
    if conferido.versao_hash != hash_da_pasta(pasta):
        raise SystemExit("o hash do .zip não é o da pasta")
    return conferido


def main(pasta: str, saida: str) -> None:
    p = zipar(Path(pasta), Path(saida))
    Path(saida + ".sha256").write_text(f"{p.sha256}  Bastiao.zip\n{p.exe_sha256}  Bastiao/Bastiao.exe\n", "ascii")
    texto = (f"- Bastiao.zip: `{p.sha256}` ({p.tamanho / 1e6:.1f} MB, {p.arquivos} arquivos)\n"
             f"- Bastiao.exe: `{p.exe_sha256}`\n- versão (pasta inteira): `{p.versao_hash}`\n")
    print(texto)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as resumo:
            resumo.write(texto)


if __name__ == "__main__":
    main(*sys.argv[1:3])
