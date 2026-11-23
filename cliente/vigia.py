"""A trava que relança sozinha, sem administrador.

São dois processos do mesmo programa, que se vigiam:
- a TELA (a trava em si);
- a VIGIA, sem janela, que abre a tela e a reabre se ela for fechada.
Se a vigia for fechada, a tela abre outra, que adota a tela já aberta.

Relançar é NORMAL e nunca gera ocorrência nenhuma. A vigia só para quando o adm
fecha o Bastião (depois da senha, conferida no site) ou quando o Windows desliga.

Limite honesto: sem administrador, quem fecha os dois ao mesmo tempo (por
exemplo, "Finalizar árvore de processos") passa até o próximo logon.
"""

import hashlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

SAIDA_AUTORIZADA = 77  # o adm fechou: não relançar
SAIDA_JA_ABERTA = 78   # já havia outra tela aberta

INTERVALO_S = 0.2
MORREU_CEDO_S = 2.0        # tela que cai logo depois de abrir...
QUEDAS_ANTES_DE_FREAR = 5  # ...várias vezes seguidas: algo está errado com ela,
FREIO_S = 2.0              # então respira entre as tentativas (mas nunca desiste)
VALIDADE_DO_DESLIGAMENTO_S = 60  # um desligamento que não se conclui deixa de valer


# ---------------------------------------------------------------- processos

def comando(argumentos: list[str]) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, *argumentos]
    return [sys.executable, "-m", "cliente", *argumentos]


def exe_de_arquivo_unico() -> bool:
    """No .exe de arquivo único são dois processos: o de fora, que descompacta, e
    o Python. No formato de pasta (ou no código-fonte) é um só."""
    pasta = getattr(sys, "_MEIPASS", None)
    return bool(getattr(sys, "frozen", False) and pasta
                and not Path(pasta).is_relative_to(Path(sys.executable).parent))


class _Filho:
    def __init__(self, popen: subprocess.Popen):
        self._popen, self.pid = popen, popen.pid

    def codigo(self) -> int | None:
        """None = vivo; senão, o código de saída."""
        return self._popen.poll()


class _AdotadoPosix:
    """Só para desenvolvimento e testes no Linux (o Windows usa um handle)."""

    def __init__(self, pid: int):
        self.pid = pid

    def codigo(self) -> int | None:
        try:
            os.kill(self.pid, 0)
            estado = Path(f"/proc/{self.pid}/stat").read_text().rpartition(")")[2].split()[0]
            return 1 if estado == "Z" else None
        except (OSError, IndexError):
            return 1


class Processos:
    """Abrir e acompanhar processos. Os testes usam um dublê."""

    def iniciar(self, argumentos: list[str]) -> _Filho:
        # O .exe de arquivo único do PyInstaller herdaria o ambiente do pai e
        # usaria a pasta temporária dele; isto o faz começar do zero.
        ambiente = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
        opcoes = {}
        if os.name == "nt":
            opcoes["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            opcoes["start_new_session"] = True
        if not getattr(sys, "frozen", False):
            opcoes["cwd"] = str(Path(__file__).resolve().parent.parent)
        return _Filho(subprocess.Popen(comando(argumentos), env=ambiente, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **opcoes))

    def adotar(self, pid: int):
        if os.name == "nt":
            from .plataforma_windows import ProcessoAdotado
            return ProcessoAdotado(pid)
        return _AdotadoPosix(pid)


def instancia_unica(papel: str, config: str):
    """Um só processo de cada papel por usuário. None = já existe outro.

    Guarde o valor devolvido: enquanto ele existir, o lugar é deste processo.
    Nada vai para o disco.
    """
    marca = hashlib.sha256(os.path.abspath(config).encode()).hexdigest()[:16]
    nome = f"Bastiao-{papel}-{marca}"
    if os.name == "nt":
        from .plataforma_windows import criar_mutex
        return criar_mutex(nome)
    import socket
    lugar = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        lugar.bind(f"\0{nome}-{os.getuid()}")
    except OSError:
        lugar.close()
        return None
    return lugar


# -------------------------------------------------------------------- vigia

class Vigia:
    def __init__(self, processos, config: str, meu_pid: int | None = None, relogio=time.monotonic, dormir=time.sleep):
        self.processos, self.config = processos, config
        self.meu_pid = meu_pid if meu_pid is not None else os.getpid()
        self.relogio, self.dormir = relogio, dormir
        self._desligando_desde: float | None = None
        self.relancamentos = 0

    # ---- avisos do Windows
    def desligamento_comecou(self) -> None:
        self._desligando_desde = self.relogio()

    def desligamento_cancelado(self) -> None:
        self._desligando_desde = None

    def desligando(self) -> bool:
        return (self._desligando_desde is not None
                and self.relogio() - self._desligando_desde < VALIDADE_DO_DESLIGAMENTO_S)

    # ---- laço
    def _abrir_tela(self):
        return self.processos.iniciar(["--tela", "--config", self.config, "--vigia-pid", str(self.meu_pid)])

    def _tentar_abrir(self):
        while True:
            try:
                return self._abrir_tela()
            except OSError:  # sem memória, antivírus segurando o arquivo...: insiste
                self.dormir(FREIO_S)

    def rodar(self, adotar: int | None = None) -> int:
        tela = self.processos.adotar(adotar) if adotar else self._tentar_abrir()
        aberta_em, quedas_seguidas = self.relogio(), 0
        while True:
            codigo = tela.codigo()
            if codigo is None:
                self.dormir(INTERVALO_S)
                continue
            if codigo == SAIDA_AUTORIZADA:
                return 0
            if self.desligando():
                self.dormir(INTERVALO_S)  # o Windows está fechando tudo: não reabre
                continue
            quedas_seguidas = quedas_seguidas + 1 if self.relogio() - aberta_em < MORREU_CEDO_S else 0
            if codigo == SAIDA_JA_ABERTA or quedas_seguidas >= QUEDAS_ANTES_DE_FREAR:
                self.dormir(FREIO_S)
            tela = self._tentar_abrir()
            aberta_em = self.relogio()
            self.relancamentos += 1


class Guarda(threading.Thread):
    """Dentro da tela: se a vigia sumir, abre outra, que adota esta tela."""

    ESPERA_ENTRE_VIGIAS_S = 5.0
    sair = staticmethod(os._exit)

    def __init__(self, processos, config: str, vigia_pid: int, desligando=lambda: False, meu_pid: int | None = None,
                 relogio=time.monotonic, pid_de_fora: int | None = None):
        super().__init__(name="bastiao-guarda", daemon=True)
        self.processos, self.config, self.desligando, self.relogio = processos, config, desligando, relogio
        self.meu_pid = meu_pid if meu_pid is not None else os.getpid()
        self.parar = threading.Event()
        self._vigia = processos.adotar(vigia_pid)
        self._ultima: float | None = None
        self._de_fora = processos.adotar(pid_de_fora) if pid_de_fora else None

    def passo(self) -> None:
        if self._de_fora is not None and self._de_fora.codigo() is not None and not self.desligando():
            # Mataram só o processo de fora do .exe: para a vigia, a tela morreu.
            # Sai de vez, para ela abrir uma tela inteira (em vez de ficarem duas).
            self.sair(1)
            return
        if self._vigia.codigo() is None or self.desligando():
            return
        agora = self.relogio()
        if self._ultima is not None and agora - self._ultima < self.ESPERA_ENTRE_VIGIAS_S:
            return
        self._ultima = agora
        self._vigia = self.processos.iniciar(["--config", self.config, "--adotar", str(self.meu_pid)])

    def run(self) -> None:
        while not self.parar.wait(0.5):
            try:
                self.passo()
            except Exception:  # noqa: BLE001 — nunca derrubar a tela
                pass
