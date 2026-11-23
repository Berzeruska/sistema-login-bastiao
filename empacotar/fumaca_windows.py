"""Teste de fumaça num Windows DE VERDADE: só no GitHub Actions.

Ele abre a tela de configuração em tela cheia e mata processos. Por isso se recusa
a rodar em qualquer outro lugar.

    python empacotar/fumaca_windows.py dist/Bastiao.exe
"""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
CHAVE_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def conferir(certo, texto):
    print(("  ok   " if certo else "  FALHA ") + texto, flush=True)
    if not certo:
        raise SystemExit(f"falhou: {texto}")


def esperar(condicao, segundos, texto):
    inicio = time.monotonic()
    while time.monotonic() - inicio < segundos:
        if condicao():
            return time.monotonic() - inicio
        time.sleep(0.05)
    conferir(False, f"{texto} (em {segundos} s)")


# ------------------------------------------------ a API do Windows (sem o .exe)

def api_do_windows():
    print("API do Windows", flush=True)
    from cliente import plataforma_windows as pw
    from cliente.burla import FORA, INCERTA, NA_FRENTE
    from cliente.vigia import instancia_unica
    p = pw.PlataformaWindows()
    conferir(p.segundos_ocioso() >= 0, f"segundos_ocioso: {p.segundos_ocioso():.1f}")
    conferir(isinstance(p.tela_bloqueada(), bool), f"tela_bloqueada: {p.tela_bloqueada()}")
    conferir(p.situacao_da_tela() in (FORA, INCERTA, NA_FRENTE), f"situacao_da_tela: {p.situacao_da_tela()}")

    avisos = []
    p.ao_desligar(*(lambda n=n: avisos.append(n) for n in ("comecou", "confirmou", "cancelou")))
    esperar(lambda: p._janela_oculta, 5, "janela que recebe o aviso de desligamento")
    enviar = ctypes.WinDLL("user32").SendMessageW
    enviar.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    enviar.restype = ctypes.c_ssize_t
    conferir(enviar(p._janela_oculta, pw.WM_QUERYENDSESSION, 0, 0) == 1, "nunca impede o desligamento")
    enviar(p._janela_oculta, pw.WM_ENDSESSION, 0, 0)
    enviar(p._janela_oculta, pw.WM_ENDSESSION, 1, 0)
    conferir(avisos == ["comecou", "cancelou", "confirmou"], f"avisos de desligamento: {avisos}")

    primeiro = instancia_unica("fumaca", "c.json")
    conferir(primeiro is not None and instancia_unica("fumaca", "c.json") is None, "uma instância só")

    filho = subprocess.Popen([sys.executable, "-c", "import time, sys; time.sleep(1); sys.exit(77)"])
    adotado = pw.ProcessoAdotado(filho.pid)
    conferir(adotado.codigo() is None, "processo adotado: vivo")
    filho.wait()
    conferir(adotado.codigo() == 77, "processo adotado: código de saída")


# -------------------------------------------------------------------- o .exe

def processos(exe):
    """[(pid, pid do pai, linha de comando)] dos Bastiao.exe."""
    comando = ("Get-CimInstance Win32_Process -Filter \"Name='Bastiao.exe'\" | "
               "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress")
    saida = subprocess.run(["powershell", "-NoProfile", "-Command", comando], capture_output=True, text=True).stdout
    dados = json.loads(saida) if saida.strip() else []
    dados = dados if isinstance(dados, list) else [dados]
    return [(d["ProcessId"], d["ParentProcessId"], d["CommandLine"] or "") for d in dados]


def par(exe, tela):
    """(bootloader, python) do papel pedido: o .exe de arquivo único são dois processos."""
    meus = [(pid, pai) for pid, pai, linha in processos(exe) if ("--tela" in linha) == tela]
    pids = {pid for pid, _ in meus}
    filhos = [(pai, pid) for pid, pai in meus if pai in pids]
    return filhos[0] if len(filhos) == 1 else None


def janelas():
    """Pids donos de uma janela visível do Bastião."""
    user32 = ctypes.WinDLL("user32")
    achadas = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def ver(janela, _):
        titulo = ctypes.create_unicode_buffer(200)
        user32.GetWindowTextW(wintypes.HWND(janela), titulo, 200)
        if titulo.value.startswith("Bastião") and user32.IsWindowVisible(wintypes.HWND(janela)):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(wintypes.HWND(janela), ctypes.byref(pid))
            achadas.append(pid.value)
        return True
    user32.EnumWindows(ver, 0)
    return achadas


def matar(pid):
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)


def o_executavel(exe):
    print("O .exe", flush=True)
    import winreg
    config = Path(tempfile.mkdtemp()) / "cliente.json"
    recusado = subprocess.run([exe, "configurar", "--servidor", "http://x.example", "--numero", "1", "--token",
                               "t" * 30, "--config", str(config)], timeout=60)
    conferir(recusado.returncode == 1 and not config.exists(), "configurar recusa http://")

    subprocess.Popen([exe, "--config", str(config)])
    try:
        demora = esperar(lambda: len(janelas()) == 1, 60, "a tela abre")
        print(f"       primeira abertura: {demora:.1f} s", flush=True)

        for _ in range(2):
            antiga = janelas()[0]
            matar(antiga)
            demora = esperar(lambda: janelas() and antiga not in janelas(), 30, "fechada, a tela volta")
            print(f"       voltou em {demora:.1f} s", flush=True)
            conferir(demora < 10, "volta antes de acabar a tolerância de 10 s")
        conferir(len(janelas()) == 1, "uma tela só")

        esperar(lambda: par(exe, tela=False), 15, "a vigia está no ar")
        tela = janelas()[0]
        bootloader, vigia = par(exe, tela=False)
        matar(vigia)
        matar(bootloader)
        esperar(lambda: any("--adotar" in linha for _, _, linha in processos(exe)), 30, "a tela reabre a vigia")
        time.sleep(3)
        conferir(janelas() == [tela], "a vigia nova adotou a mesma tela")
        matar(tela)
        esperar(lambda: janelas() and tela not in janelas(), 30, "e a reabre se for fechada")

        esperar(lambda: par(exe, tela=True), 15, "processos da tela")
        bootloader, _ = par(exe, tela=True)
        matar(bootloader)  # só o processo de fora do .exe de arquivo único
        time.sleep(15)
        conferir(len(janelas()) == 1, "matar só o processo de fora também se recupera, com uma tela só")

        subprocess.run([exe, "--config", str(config)], timeout=60)
        time.sleep(3)
        conferir(len(janelas()) == 1, "abrir de novo não duplica")

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_RUN) as chave:
            valor = winreg.QueryValueEx(chave, "BastiaoCliente")[0]
        conferir(Path(valor.strip('"')) == Path(exe), f"abre no logon deste usuário: {valor}")
        conferir([p.name for p in config.parent.iterdir()] == [], "nada gravado sem configurar")
    finally:
        for _ in range(20):
            subprocess.run(["taskkill", "/F", "/T", "/IM", "Bastiao.exe"], capture_output=True)
            if not processos(exe):
                break
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_RUN, 0, winreg.KEY_SET_VALUE) as chave:
                winreg.DeleteValue(chave, "BastiaoCliente")
        except OSError:
            pass


if __name__ == "__main__":
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("Só roda no GitHub Actions (Windows): ele trava a tela e mata processos.")
    api_do_windows()
    o_executavel(str(Path(sys.argv[1]).resolve()))
    print("tudo certo", flush=True)
