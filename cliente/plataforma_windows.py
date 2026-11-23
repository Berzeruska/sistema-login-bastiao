"""Implementação real para Windows (ctypes + winreg).

ATENÇÃO: escrita no Ubuntu, sem um Windows para testar. Precisa ser
conferida no notebook do piloto antes da implantação.
"""

import ctypes
import threading
from ctypes import wintypes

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


class PlataformaWindows(Plataforma):
    def __init__(self):
        self._funcoes = []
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

    def janela_em_primeiro_plano(self, janela) -> bool:
        try:
            alvo = int(janela.wm_frame(), 16)
        except Exception:  # noqa: BLE001
            return True
        return user32.GetForegroundWindow() == alvo

    def ao_desligar(self, funcao) -> None:
        self._funcoes.append(funcao)
        if self._janela_oculta is None:
            threading.Thread(target=self._laco_de_mensagens, name="desligamento", daemon=True).start()

    def _laco_de_mensagens(self) -> None:
        # Janela invisível só para receber o aviso de desligamento/saída.
        def procedimento(hwnd, mensagem, wparam, lparam):
            if mensagem == WM_QUERYENDSESSION:
                for funcao in self._funcoes:
                    try:
                        funcao()
                    except Exception:  # noqa: BLE001 — desligando: não travar
                        pass
                return 1
            if mensagem == WM_ENDSESSION:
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
        # HKLM vale para todos os usuários; exige administrador (o TI instala).
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as chave:
            winreg.SetValueEx(chave, "BastiaoCliente", 0, winreg.REG_SZ, comando)
