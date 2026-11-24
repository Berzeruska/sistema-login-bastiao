"""Implementação real para Windows (ctypes + winreg).

ATENÇÃO: escrita no Ubuntu, sem um Windows para testar. Precisa ser
conferida no notebook do piloto antes da implantação.
"""

import ctypes
import threading
from ctypes import wintypes

from .burla import INCERTA, classificar_tela
from .plataforma import Plataforma, segundos_entre_ticks

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
UOI_NAME = 2


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


# Todo handle é declarado: sem o tipo, o ctypes o trata como inteiro de 32 bits,
# e num Windows de 64 bits ele chega cortado (ou a chamada nem acontece).
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClassW.restype = wintypes.ATOM
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                   wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.TranslateMessage.argtypes = user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindowVisible.argtypes = user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]

kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.HANDLE]

ERROR_ALREADY_EXISTS = 183
GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING = 0x80000000, 1, 3
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
SYNCHRONIZE, PROCESS_QUERY_LIMITED_INFORMATION = 0x00100000, 0x1000
WAIT_TIMEOUT = 0x102


def _pid_da_janela(janela) -> int | None:
    if not janela:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(janela, ctypes.byref(pid))
    return pid.value or None


def criar_mutex(nome: str):
    """O mutex some sozinho quando o processo morre. None = outro processo já o tem."""
    ctypes.set_last_error(0)
    mutex = kernel32.CreateMutexW(None, False, "Local\\" + nome)
    if not mutex:
        return None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(mutex)
        return None
    return mutex


class ProcessoAdotado:
    """Acompanha um processo que não foi aberto por este. O handle fica aberto
    desde o início: o número (pid) pode ser reaproveitado, o handle não."""

    def __init__(self, pid: int):
        self.pid = pid
        self._handle = kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)

    def codigo(self) -> int | None:
        if not self._handle:
            return 1
        if kernel32.WaitForSingleObject(self._handle, 0) == WAIT_TIMEOUT:
            return None
        codigo = wintypes.DWORD()
        return codigo.value if kernel32.GetExitCodeProcess(self._handle, ctypes.byref(codigo)) else 1


class PlataformaWindows(Plataforma):
    def __init__(self):
        self._funcoes = []
        self._seguros: list[int] = []  # handles abertos até o processo terminar
        self._janela_oculta = None
        self._proc = None  # referência mantida para o callback não ser coletado

    def segundos_ocioso(self) -> float:
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        return segundos_entre_ticks(kernel32.GetTickCount(), info.dwTime)

    def tela_bloqueada(self) -> bool:
        # Com a tela bloqueada, a área de trabalho de entrada deixa de ser a
        # "Default" (vira a do Winlogon) ou nem pode ser aberta.
        desktop = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
        if not desktop:
            return True
        try:
            nome = ctypes.create_unicode_buffer(256)
            if not user32.GetUserObjectInformationW(desktop, UOI_NAME, nome, ctypes.sizeof(nome), None):
                return False
            return nome.value.lower() != "default"
        finally:
            user32.CloseDesktop(desktop)

    def situacao_da_tela(self) -> str:
        frente = user32.GetForegroundWindow()
        if not frente or not user32.IsWindowVisible(frente) or user32.IsIconic(frente):
            return INCERTA
        ret = wintypes.RECT()
        ponto = None
        if user32.GetWindowRect(frente, ctypes.byref(ret)) and ret.right > ret.left and ret.bottom > ret.top:
            ponto = user32.WindowFromPoint(wintypes.POINT((ret.left + ret.right) // 2, (ret.top + ret.bottom) // 2))
        return classificar_tela(kernel32.GetCurrentProcessId(), _pid_da_janela(frente), _pid_da_janela(ponto))

    def ao_desligar(self, comecou, confirmou, cancelou) -> None:
        self._funcoes.append((comecou, confirmou, cancelou))
        if self._janela_oculta is None:
            threading.Thread(target=self._laco_de_mensagens, name="desligamento", daemon=True).start()

    def _avisar(self, qual: int) -> None:
        for funcoes in self._funcoes:
            try:
                funcoes[qual]()
            except Exception:  # noqa: BLE001 — desligando: não travar
                pass

    def _laco_de_mensagens(self) -> None:
        # Janela invisível só para receber o aviso de desligamento/saída.
        def procedimento(hwnd, mensagem, wparam, lparam):
            if mensagem == WM_QUERYENDSESSION:
                self._avisar(0)
                return 1
            if mensagem == WM_ENDSESSION:
                self._avisar(1 if wparam else 2)  # 0 = alguém cancelou o desligamento
                return 0
            return user32.DefWindowProcW(hwnd, mensagem, wparam, lparam)

        self._proc = WNDPROC(procedimento)
        classe = WNDCLASSW()
        classe.lpfnWndProc = self._proc
        classe.lpszClassName = "BastiaoDesligamento"
        classe.hInstance = kernel32.GetModuleHandleW(None)
        user32.RegisterClassW(ctypes.byref(classe))
        self._janela_oculta = user32.CreateWindowExW(0, classe.lpszClassName, "Bastiao", 0, 0, 0, 0, 0,
                                                     None, None, classe.hInstance, None)
        mensagem = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(mensagem), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(mensagem))
            user32.DispatchMessageW(ctypes.byref(mensagem))

    def configurar_inicio_automatico(self, comando: str) -> None:
        import winreg
        # HKCU: vale para este usuário do Windows e não exige administrador.
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                0, winreg.KEY_SET_VALUE) as chave:
            winreg.SetValueEx(chave, "BastiaoCliente", 0, winreg.REG_SZ, comando)

    def segurar_arquivos(self, pasta) -> int:
        from .integridade import arquivos_instalados
        for arquivo in arquivos_instalados(pasta):
            # Aberto só para leitura e deixando os outros só lerem: gravar, apagar e renomear são negados.
            handle = kernel32.CreateFileW(str(arquivo), GENERIC_READ, FILE_SHARE_READ, None, OPEN_EXISTING, 0, None)
            if handle not in (None, INVALID_HANDLE_VALUE):
                self._seguros.append(handle)
        return len(self._seguros)
