"""Teste de fumaça num Windows DE VERDADE: só no GitHub Actions.

Ele abre a tela de configuração em tela cheia e mata processos. Por isso se recusa
a rodar em qualquer outro lugar.

    python empacotar/fumaca_windows.py dist/Bastiao.zip

Ele extrai o .zip e testa o que sai dele: o mesmo arquivo que vai aos notebooks.
"""

import ctypes
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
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
    from datetime import datetime, timedelta, timezone
    boot = p.hora_do_boot()
    conferir(boot is not None and boot < datetime.now(timezone.utc), f"hora do boot: {boot}")
    lido = p.desligamento_inesperado_desde(datetime.now(timezone.utc) - timedelta(days=30))
    conferir(lido in (True, False), f"lê os eventos 41/6008 do Windows: {lido}")
    historico_do_navegador()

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


def historico_do_navegador():
    """Lê um histórico do Edge falso, com o arquivo travado como o navegador aberto trava."""
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from cliente import navegacao as nv
    agora = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as pasta:
        perfil = Path(pasta) / "Microsoft" / "Edge" / "User Data" / "Default"
        perfil.mkdir(parents=True)
        fonte = nv.Fonte("edge", perfil / "History")
        con = sqlite3.connect(fonte.caminho)
        con.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT)")
        con.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER)")
        con.execute("INSERT INTO urls VALUES (1, 'https://fumaca.example/', 'Fumaça')")
        con.execute("INSERT INTO visits VALUES (1, 1, ?)", (fonte.bruto_de(agora),))
        con.commit()
        con.execute("PRAGMA locking_mode = EXCLUSIVE")  # o Edge aberto segura o arquivo assim
        con.execute("BEGIN EXCLUSIVE")
        antigo = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = pasta
        try:
            fontes = nv.fontes_padrao()
        finally:
            os.environ["LOCALAPPDATA"] = antigo or ""
        conferir(fonte in fontes, "acha o histórico do Edge na pasta do usuário")
        leitor = nv.LeitorDeNavegacao(Path(pasta) / "Bastiao", fontes=lambda: [fonte],
                                      relogio=lambda: agora - timedelta(hours=1))
        visitas = nv.para_envio(leitor.novas())
        conferir([v["url"] for v in visitas] == ["https://fumaca.example/"],
                 f"lê o histórico com o navegador aberto: {visitas}")
        con.rollback()
        con.close()
    reais = nv.LeitorDeNavegacao(None, relogio=lambda: agora - timedelta(days=1)).novas()
    conferir(isinstance(reais, list), f"históricos reais desta conta: {len(nv.fontes_padrao())} arquivo(s), sem erro")


# -------------------------------------------------------------------- o .exe

def processos(exe):
    """[(pid, pid do pai, linha de comando)] dos Bastiao.exe."""
    comando = ("Get-CimInstance Win32_Process -Filter \"Name='Bastiao.exe'\" | "
               "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress")
    saida = subprocess.run(["powershell", "-NoProfile", "-Command", comando], capture_output=True, text=True).stdout
    dados = json.loads(saida) if saida.strip() else []
    dados = dados if isinstance(dados, list) else [dados]
    return [(d["ProcessId"], d["ParentProcessId"], d["CommandLine"] or "") for d in dados]


def do_papel(exe, tela):
    """O pid do papel pedido, se houver exatamente um (no formato de pasta, um processo cada)."""
    meus = [pid for pid, _, linha in processos(exe) if ("--tela" in linha) == tela]
    return meus[0] if len(meus) == 1 else None


def janelas(titulo="Bastião"):
    """Pids donos de uma janela visível do Bastião."""
    user32 = ctypes.WinDLL("user32")
    achadas = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def ver(janela, _):
        texto = ctypes.create_unicode_buffer(200)
        user32.GetWindowTextW(wintypes.HWND(janela), texto, 200)
        if texto.value.startswith(titulo) and user32.IsWindowVisible(wintypes.HWND(janela)):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(wintypes.HWND(janela), ctypes.byref(pid))
            achadas.append(pid.value)
        return True
    user32.EnumWindows(ver, 0)
    return achadas


def fechar_tudo(exe):
    for _ in range(20):
        subprocess.run(["taskkill", "/F", "/T", "/IM", "Bastiao.exe"], capture_output=True)
        if not processos(exe):
            return
    conferir(False, "sobrou Bastiao.exe aberto")


def notebook_configurado():
    """Um cliente.json válido, de um site que não responde: abre a tela de login, como no dia a dia."""
    config = Path(tempfile.mkdtemp()) / "cliente.json"
    config.write_text(json.dumps({"servidor": "https://127.0.0.1:1", "numero": "01", "token": "t" * 30}))
    return config


def matar(pid):
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)


def hash_que_o_exe_apresenta(exe):
    """O X-Versao-Cliente que o .exe manda a um site de mentira, nesta máquina."""
    recebidos = []

    class Site(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # o notebook se configura pelo número e recebe o token
            recebidos.append(self.headers.get("X-Versao-Cliente"))
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            corpo = json.dumps({"nome": "NB-01", "token": "t" * 43}).encode()
            self.send_response(201)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def log_message(self, *_):
            pass
    site = http.server.HTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    config = Path(tempfile.mkdtemp()) / "cliente.json"
    inicio = time.perf_counter()
    r = subprocess.run([exe, "configurar", "--dev", "--servidor", f"http://127.0.0.1:{site.server_port}", "--numero",
                        "01", "--config", str(config)], timeout=60)
    print(f"       configurar (com o hash da pasta): {time.perf_counter() - inicio:.2f} s", flush=True)
    site.shutdown()
    conferir(r.returncode == 0 and len(recebidos) == 1, "configurar conversa com o site")
    return recebidos[0]


def negado(acao):
    try:
        acao()
        return False
    except PermissionError:
        return True


def o_executavel(exe):
    print("O programa", flush=True)
    import shutil
    import winreg
    local = Path(os.environ["LOCALAPPDATA"]) / "Bastiao"  # eventos da máquina (pendentes.py)
    shutil.rmtree(local, ignore_errors=True)
    vazio = Path(tempfile.mkdtemp()) / "cliente.json"
    recusado = subprocess.run([exe, "configurar", "--servidor", "http://x.example", "--numero", "1",
                               "--config", str(vazio)], timeout=60)
    conferir(recusado.returncode == 1 and not vazio.exists(), "configurar recusa http://")

    config = notebook_configurado()
    antes = config.read_bytes()
    try:
        subprocess.Popen([exe, "--config", str(vazio)])
        esperar(lambda: janelas("Bastião — configuração"), 60, "sem configuração, a tela de configuração abre")
        fechar_tudo(exe)
        conferir(not vazio.exists(), "nada gravado sem configurar")

        subprocess.Popen([exe, "--config", str(config)])
        demora = esperar(lambda: len(janelas("Bastião — identificação")) == 1, 60, "a tela de login abre")
        print(f"       primeira abertura: {demora:.1f} s", flush=True)

        for _ in range(2):
            antiga = janelas()[0]
            matar(antiga)
            demora = esperar(lambda: janelas() and antiga not in janelas(), 30, "fechada, a tela volta")
            print(f"       voltou em {demora:.1f} s", flush=True)
            conferir(demora < 10, "volta antes de acabar a tolerância de 10 s")
        conferir(len(janelas()) == 1 and len(processos(exe)) == 2, "uma tela só, dois processos no total")

        def arquivos_presos():
            time.sleep(2)  # a vigia os segura em segundo plano
            pasta = Path(exe).parent
            alvos = [pasta / "_internal" / "base_library.zip", *sorted(pasta.rglob("*.tcl"))[:1], Path(exe)]
            for alvo in alvos:
                conferir(negado(alvo.unlink), f"não dá para apagar {alvo.name} com a trava aberta")
                conferir(negado(lambda: alvo.open("r+b").close()), f"nem alterar {alvo.name}")
            conferir(negado(lambda: pasta.rename(pasta.with_name("x"))), "nem renomear a pasta")
        arquivos_presos()

        tela = janelas()[0]
        matar(do_papel(exe, tela=False))
        esperar(lambda: any("--adotar" in linha for _, _, linha in processos(exe)), 30, "a tela reabre a vigia")
        time.sleep(3)
        conferir(janelas() == [tela], "a vigia nova adotou a mesma tela")
        arquivos_presos()
        matar(tela)
        esperar(lambda: janelas() and tela not in janelas(), 30, "e a reabre se for fechada")

        subprocess.run([exe, "--config", str(config)], timeout=60)
        time.sleep(3)
        conferir(len(janelas()) == 1 and len(processos(exe)) == 2, "abrir de novo não duplica")

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_RUN) as chave:
            valor = winreg.QueryValueEx(chave, "BastiaoCliente")[0]
        conferir(Path(valor.strip('"')) == Path(exe), f"abre no logon deste usuário: {valor}")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Serialize") as chave:
            atraso = winreg.QueryValueEx(chave, "StartupDelayInMSec")[0]
        conferir(atraso == 0, f"sem o atraso de ~10 s do Windows no logon: {atraso}")
        conferir([p.name for p in config.parent.iterdir()] == ["cliente.json"] and config.read_bytes() == antes,
                 "na pasta da configuração, só o cliente.json, intacto")
        conferir((local / "rodando.json").exists(), "a vigia marca que está rodando")

        # Morto à força com o Windows ligado: na próxima abertura, "fechado à força" espera a internet.
        fechar_tudo(exe)
        subprocess.Popen([exe, "--config", str(config)])
        esperar(lambda: len(janelas("Bastião — identificação")) == 1, 60, "abre de novo")

        def tipos():
            itens = [json.loads(a.read_text(encoding="utf-8")) for a in (local / "pendentes").glob("*.json")]
            return [i["tipo"] for i in itens]
        esperar(lambda: "fechado_a_forca" in tipos(), 30, "morto à força: fica o caso \"fechado à força\"")
        textos = "".join(a.read_text(encoding="utf-8") for a in (local / "pendentes").glob("*.json"))
        conferir("@" not in textos and "turma" not in textos, f"sem dado de aluno: {tipos()}")
    finally:
        fechar_tudo(exe)
        shutil.rmtree(local, ignore_errors=True)
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_RUN, 0, winreg.KEY_SET_VALUE) as chave:
                winreg.DeleteValue(chave, "BastiaoCliente")
        except OSError:
            pass


def o_pacote(zip_):
    """Extrai o .zip como no notebook e confere que site e notebook fazem a mesma conta."""
    print("O pacote", flush=True)
    from servidor.pacote import conferir as conferir_pacote
    oficial = conferir_pacote(Path(zip_).read_bytes())
    destino = Path(tempfile.mkdtemp()).resolve()  # sem o nome curto (RUNNER~1)
    with zipfile.ZipFile(zip_) as pacote:
        pacote.extractall(destino)
    exe = destino / "Bastiao" / "Bastiao.exe"
    conferir(hash_que_o_exe_apresenta(str(exe)) == oficial.versao_hash, "o .exe apresenta o hash que o site registra")
    return str(exe)


if __name__ == "__main__":
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("Só roda no GitHub Actions (Windows): ele trava a tela e mata processos.")
    api_do_windows()
    o_executavel(o_pacote(Path(sys.argv[1]).resolve()))
    print("tudo certo", flush=True)
