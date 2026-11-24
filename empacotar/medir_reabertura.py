"""Mede quanto a trava leva para voltar depois de fechada: arquivo único x pasta.

Só no GitHub Actions (Windows): trava a tela e mata processos. Não muda nada do
que é entregue; serve para decidir o formato com números.

    python empacotar/medir_reabertura.py dist/Bastiao.exe dist/Bastiao/Bastiao.exe
"""

import ctypes
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
BLOCOS = 2            # alterna os formatos, para um não se aproveitar do cache do outro
REABERTURAS = 5       # por bloco: 10 de cada formato
# A vigia freia (2 s) uma tela que cai várias vezes logo ao abrir. Fechar depressa
# demais mediria o freio, e não a reabertura.
ENTRE_REABERTURAS_S = 5.0


def resumo(tempos):
    return {"vezes": len(tempos), "menor": min(tempos), "mediana": statistics.median(tempos), "maior": max(tempos)}


def tabela(linhas) -> str:
    """Markdown, para o resumo da execução. linhas: [(nome, primeiras aberturas, reaberturas, MB)]."""
    texto = ["| Formato | Tamanho | 1ª abertura | Reabrir: menor | mediana | maior | vezes |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for nome, primeiras, tempos, mb in linhas:
        r = resumo(tempos)
        texto.append(f"| {nome} | {mb:.1f} MB | {' e '.join(f'{p:.2f} s' for p in primeiras)} | {r['menor']:.2f} s | "
                     f"{r['mediana']:.2f} s | {r['maior']:.2f} s | {r['vezes']} |")
    return "\n".join(texto)


def tamanho_mb(exe: Path) -> float:
    unico = exe.parent.name != "Bastiao"
    arquivos = [exe] if unico else [a for a in exe.parent.rglob("*") if a.is_file()]
    return sum(a.stat().st_size for a in arquivos) / 1e6


def terminar(pid: int) -> None:
    """Encerra na hora, sem o taskkill (que sozinho leva uns 0,1 s)."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    alvo = kernel.OpenProcess(1, False, pid)  # PROCESS_TERMINATE
    if not alvo or not kernel.TerminateProcess(ctypes.c_void_p(alvo), 1):
        raise SystemExit(f"não consegui encerrar o processo {pid}")
    kernel.CloseHandle(ctypes.c_void_p(alvo))


def esperar_janela(janelas, inicio, menos=None, limite=60.0) -> float:
    while time.perf_counter() - inicio < limite:
        if any(pid != menos for pid in janelas()):
            return time.perf_counter() - inicio
        time.sleep(0.005)
    raise SystemExit("a tela não voltou")


def fechar_tudo(processos) -> None:
    for _ in range(20):
        subprocess.run(["taskkill", "/F", "/T", "/IM", "Bastiao.exe"], capture_output=True)
        if not processos(None):
            return
    raise SystemExit("sobrou Bastiao.exe aberto")


def um_bloco(exe: Path):
    from empacotar.fumaca_windows import janelas, processos
    config = Path(tempfile.mkdtemp()) / "cliente.json"
    inicio = time.perf_counter()
    subprocess.Popen([str(exe), "--config", str(config)])
    try:
        primeira, tempos = esperar_janela(janelas, inicio), []
        for _ in range(REABERTURAS):
            time.sleep(ENTRE_REABERTURAS_S)
            (antiga,) = janelas()
            inicio = time.perf_counter()
            terminar(antiga)
            tempos.append(esperar_janela(janelas, inicio, menos=antiga))
            print(f"  {exe.parent.name}: {tempos[-1]:.2f} s", flush=True)
        return primeira, tempos
    finally:
        fechar_tudo(processos)


def main(arquivo_unico: Path, pasta: Path) -> None:
    import winreg
    from empacotar.fumaca_windows import CHAVE_RUN
    formatos = [("arquivo único", arquivo_unico), ("pasta", pasta)]
    medidas = {nome: ([], []) for nome, _ in formatos}
    for _ in range(BLOCOS):
        for nome, exe in formatos:
            primeira, tempos = um_bloco(exe)
            medidas[nome][0].append(primeira)
            medidas[nome][1].extend(tempos)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_RUN, 0, winreg.KEY_SET_VALUE) as chave:
            winreg.DeleteValue(chave, "BastiaoCliente")
    except OSError:
        pass
    defender = subprocess.run(["powershell", "-NoProfile", "-Command",
                               "(Get-MpComputerStatus).RealTimeProtectionEnabled"], capture_output=True, text=True)
    texto = tabela([(nome, *medidas[nome], tamanho_mb(exe)) for nome, exe in formatos])
    texto += f"\n\nProteção em tempo real do Defender: {defender.stdout.strip() or 'não informada'}"
    print(texto, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as arquivo:
            arquivo.write(texto + "\n")


if __name__ == "__main__":
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("Só roda no GitHub Actions (Windows): ele trava a tela e mata processos.")
    main(*(Path(a).resolve() for a in sys.argv[1:3]))
