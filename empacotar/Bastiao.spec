# Receita do PyInstaller: uma PASTA (dist/Bastiao), sem console e sem administrador.
#   pyinstaller empacotar/Bastiao.spec
# Pasta, e não arquivo único: nada a descompactar a cada abertura, e a trava volta
# em décimos de segundo. O empacotar/zipar.py faz dela o Bastiao.zip.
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
# Fusos do Tcl: centenas de arquivos que a tela não usa (a hora vem do Python).
dados = [d for d in analise.datas if "/tzdata/" not in d[0].replace("\\", "/")]
exe = EXE(pyz, analise.scripts, [], exclude_binaries=True, name="Bastiao", console=False,
          upx=False,          # compactar faz o antivírus desconfiar mais
          uac_admin=False,    # nunca pede administrador
          version=informacoes)
pasta = COLLECT(exe, analise.binaries, dados, name="Bastiao", upx=False)
