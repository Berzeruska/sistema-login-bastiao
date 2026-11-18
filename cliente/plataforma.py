"""O que só existe no Windows fica atrás desta interface.

- `PlataformaWindows` (plataforma_windows.py): a real, via ctypes/winreg.
- `PlataformaFalsa`: para testar no Ubuntu; os testes mudam os valores à mão.
"""

import os
from typing import Callable


class Plataforma:
    def segundos_ocioso(self) -> float:
        """Segundos desde o último toque no teclado ou no mouse."""
        raise NotImplementedError

    def tela_bloqueada(self) -> bool:
        """True quando o Windows está na tela de bloqueio (Win+L, tampa fechada...)."""
        raise NotImplementedError

    def janela_em_primeiro_plano(self, janela) -> bool:
        """True se a janela do cliente é a que está na frente."""
        raise NotImplementedError

    def ao_desligar(self, funcao: Callable[[], None]) -> None:
        """Chama `funcao` quando o Windows for desligar ou o usuário sair."""
        raise NotImplementedError

    def configurar_inicio_automatico(self, comando: str) -> None:
        """Faz o cliente abrir sozinho quando o aluno entra no Windows."""
        raise NotImplementedError


class PlataformaFalsa(Plataforma):
    def __init__(self):
        self.ocioso = 0.0
        self.bloqueada = False
        self.primeiro_plano = True
        self._ao_desligar: list[Callable[[], None]] = []
        self.inicio_automatico: str | None = None

    def segundos_ocioso(self) -> float:
        return self.ocioso

    def tela_bloqueada(self) -> bool:
        return self.bloqueada

    def janela_em_primeiro_plano(self, janela) -> bool:
        return self.primeiro_plano

    def ao_desligar(self, funcao) -> None:
        self._ao_desligar.append(funcao)

    def configurar_inicio_automatico(self, comando: str) -> None:
        self.inicio_automatico = comando

    # usado pelos testes
    def simular_desligamento(self) -> None:
        for funcao in self._ao_desligar:
            funcao()


def plataforma_atual() -> Plataforma:
    if os.name == "nt":
        from .plataforma_windows import PlataformaWindows
        return PlataformaWindows()
    return PlataformaFalsa()
