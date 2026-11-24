"""Mede quanto a trava leva para voltar depois de fechada (notebook já configurado).

Só no GitHub Actions (Windows): trava a tela e mata processos. Não muda nada do
que é entregue. A comparação que levou ao formato de pasta está no CLAUDE.md.

    python empacotar/medir_reabertura.py dist/Bastiao/Bastiao.exe
"""

import ctypes
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
BLOCOS = 2
REABERTURAS = 5       # por bloco: 10 ao todo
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
    return sum(a.stat().st_size for a in exe.parent.rglob("*") if a.is_file()) / 1e6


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


def um_bloco(exe: Path):
    from empacotar.fumaca_windows import fechar_tudo, janelas, notebook_configurado
    config = notebook_configurado()
    inicio = time.perf_counter()
    subprocess.Popen([str(exe), "--config", str(config)])
    try:
        primeira, tempos = esperar_janela(janelas, inicio), []
        for _ in range(REABERTURAS):
            time.sleep(ENTRE_REABERTURAS_S)
            (antiga,) = janelas("Bastião — identificação")
            inicio = time.perf_counter()
            terminar(antiga)
            tempos.append(esperar_janela(janelas, inicio, menos=antiga))
            print(f"  {tempos[-1]:.2f} s", flush=True)
        return primeira, tempos
    finally:
        fechar_tudo(None)


def main(exe: Path) -> None:
    import winreg
    from empacotar.fumaca_windows import CHAVE_RUN
    primeiras, tempos = [], []
    for _ in range(BLOCOS):
        primeira, do_bloco = um_bloco(exe)
        primeiras.append(primeira)
        tempos.extend(do_bloco)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_RUN, 0, winreg.KEY_SET_VALUE) as chave:
            winreg.DeleteValue(chave, "BastiaoCliente")
    except OSError:
        pass
    defender = subprocess.run(["powershell", "-NoProfile", "-Command",
                               "(Get-MpComputerStatus).RealTimeProtectionEnabled"], capture_output=True, text=True)
    texto = tabela([("pasta", primeiras, tempos, tamanho_mb(exe))])
    texto += f"\n\nProteção em tempo real do Defender: {defender.stdout.strip() or 'não informada'}"
    print(texto, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as arquivo:
            arquivo.write(texto + "\n")


if __name__ == "__main__":
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("Só roda no GitHub Actions (Windows): ele trava a tela e mata processos.")
    main(Path(sys.argv[1]).resolve())
