"""O que só existe no Windows fica atrás desta interface.

- `PlataformaWindows` (plataforma_windows.py): a real, via ctypes/winreg.
- `PlataformaFalsa`: para testar no Ubuntu; os testes mudam os valores à mão.
"""

import os
from datetime import datetime
from typing import Callable

from .burla import NA_FRENTE


def segundos_entre_ticks(agora_ms: int, ultimo_ms: int) -> float:
    """O contador do Windows tem 32 bits e dá a volta a cada 49,7 dias (e o
    ctypes o entrega negativo a partir de 24,8). Sem a máscara, um notebook há
    muito tempo ligado nunca ficaria "ocioso", e a tela não voltaria."""
    return ((agora_ms - ultimo_ms) & 0xFFFFFFFF) / 1000.0


class Plataforma:
    def segundos_ocioso(self) -> float:
        """Segundos desde o último toque no teclado ou no mouse."""
        raise NotImplementedError

    def tela_bloqueada(self) -> bool:
        """True quando o Windows está na tela de bloqueio (Win+L, tampa fechada...)."""
        raise NotImplementedError

    def situacao_da_tela(self) -> str:
        """NA_FRENTE, FORA ou INCERTA (ver burla.classificar_tela)."""
        raise NotImplementedError

    def ao_desligar(self, comecou: Callable[[], None], confirmou: Callable[[], None],
                    cancelou: Callable[[], None]) -> None:
        """O Windows PERGUNTA se pode desligar (comecou) e depois diz se vai
        mesmo (confirmou) ou se alguém desistiu (cancelou)."""
        raise NotImplementedError

    def configurar_inicio_automatico(self, comando: str) -> None:
        """Faz o cliente abrir sozinho quando este usuário entra no Windows (sem administrador)."""
        raise NotImplementedError

    def segurar_arquivos(self, pasta) -> int:
        """Enquanto este processo viver, ninguém altera nem apaga os arquivos do
        programa (senão bastaria apagar um para a tela não voltar). Devolve quantos segurou."""
        raise NotImplementedError

    def trazer_para_area_atual(self, janela: int) -> bool:
        """Se a janela ficou noutra área de trabalho virtual (Win+Ctrl+D), leva-a
        para a que está à vista. Devolve True quando precisou levar."""
        return False

    def hora_do_boot(self) -> datetime | None:
        """Quando o Windows ligou (UTC). None = não sabe."""
        return None

    def desligamento_inesperado_desde(self, desde: datetime) -> bool | None:
        """O Windows registrou desligamento inesperado (eventos 41 ou 6008) depois
        de `desde`? None = não conseguiu ler o registro de eventos."""
        return None


class PlataformaFalsa(Plataforma):
    def __init__(self):
        self.ocioso = 0.0
        self.bloqueada = False
        self.tela = NA_FRENTE
        self._ao_desligar: list[tuple] = []
        self.inicio_automatico: str | None = None
        self.noutra_area = False  # a tela ficou numa área de trabalho virtual que não está à vista
        self.trazidas: list[int] = []
        self.boot: datetime | None = None
        self.inesperado: bool | None = None  # resposta dos eventos 41/6008

    def segundos_ocioso(self) -> float:
        return self.ocioso

    def tela_bloqueada(self) -> bool:
        return self.bloqueada

    def situacao_da_tela(self) -> str:
        return self.tela

    def ao_desligar(self, comecou, confirmou, cancelou) -> None:
        self._ao_desligar.append((comecou, confirmou, cancelou))

    def configurar_inicio_automatico(self, comando: str) -> None:
        self.inicio_automatico = comando

    def segurar_arquivos(self, pasta) -> int:
        self.segurada = pasta
        return 0

    def trazer_para_area_atual(self, janela: int) -> bool:
        if not self.noutra_area:
            return False
        self.noutra_area = False
        self.trazidas.append(janela)
        return True

    def hora_do_boot(self) -> datetime | None:
        return self.boot

    def desligamento_inesperado_desde(self, desde: datetime) -> bool | None:
        return self.inesperado

    # usado pelos testes
    def simular_desligamento(self, cancelar: bool = False) -> None:
        for comecou, confirmou, cancelou in self._ao_desligar:
            comecou()
            (cancelou if cancelar else confirmou)()


def plataforma_atual() -> Plataforma:
    if os.name == "nt":
        from .plataforma_windows import PlataformaWindows
        return PlataformaWindows()
    return PlataformaFalsa()
