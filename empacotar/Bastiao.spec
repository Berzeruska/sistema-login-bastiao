# Receita do PyInstaller: um arquivo só, sem console e sem administrador.
#   pyinstaller empacotar/Bastiao.spec
# BASTIAO_FORMATO=pasta gera dist/Bastiao/ em vez do arquivo único: só para MEDIR
# (empacotar/medir_reabertura.py). O que vai aos notebooks é o arquivo único.
import os
import re
from pathlib import Path

raiz = Path(SPECPATH).parent
versao = re.search(r'VERSAO = "(\d+)\.(\d+)\.(\d+)"', (raiz / "cliente" / "__init__.py").read_text("utf-8")).groups()

informacoes = None
if os.name == "nt":
    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                     VarFileInfo, VarStruct, VSVersionInfo)
    numeros = tuple(int(n) for n in versao) + (0,)
    texto = ".".join(versao)
    informacoes = VSVersionInfo(
        ffi=FixedFileInfo(filevers=numeros, prodvers=numeros),
        kids=[StringFileInfo([StringTable("041604B0", [
                  StringStruct("FileDescription", "Bastião — login dos notebooks"),
                  StringStruct("FileVersion", texto), StringStruct("ProductVersion", texto),
                  StringStruct("ProductName", "Sistema Login Bastião"),
                  StringStruct("OriginalFilename", "Bastiao.exe")])]),
              VarFileInfo([VarStruct("Translation", [0x0416, 1200])])])

analise = Analysis([str(raiz / "empacotar" / "entrada.py")], pathex=[str(raiz)],
                   # carregado por nome, só no Windows: o PyInstaller não veria sozinho no Linux
                   hiddenimports=["cliente.tela"] + (["cliente.plataforma_windows"] if os.name == "nt" else []),
                   excludes=["servidor", "tests", "flask", "waitress", "pytest"])
pyz = PYZ(analise.pure)
opcoes = dict(name="Bastiao", console=False,
              upx=False,          # compactar faz o antivírus desconfiar mais
              uac_admin=False,    # nunca pede administrador
              version=informacoes)
if os.environ.get("BASTIAO_FORMATO") == "pasta":
    exe = EXE(pyz, analise.scripts, [], exclude_binaries=True, **opcoes)
    pasta = COLLECT(exe, analise.binaries, analise.datas, name="Bastiao", upx=False)
else:
    exe = EXE(pyz, analise.scripts, analise.binaries, analise.datas, **opcoes)
