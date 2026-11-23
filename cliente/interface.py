"""Contrato entre o cliente e a sua tela.

A lógica (núcleo, fila, rede, configuração) não conhece o Tkinter: ela fala
com a tela por esta interface. Em uso real, a implementação é a do Tkinter
(tela.py, carregada só quando o cliente é aberto de propósito). Nos testes,
usa-se um dublê que só anota o que foi pedido, sem abrir janela nenhuma.
"""

from typing import Callable


class Interface:
    def configurar(self, motivo: str, tentar: Callable[[str, str, str], str], dev: bool = False) -> bool:
        """Primeira abertura: pede endereço do site, número da máquina e token.

        `tentar(servidor, numero, token)` devolve "" quando configurou, ou a
        mensagem de erro para mostrar. Devolve True quando configurou; False só
        no --dev, se a janela for fechada.
        """
        raise NotImplementedError

    def rodar(self, nucleo, dev: bool = False) -> None:
        """Mostra a tela de login e só volta quando o cliente fechar."""
        raise NotImplementedError


class InterfaceTk(Interface):
    """A tela real. O tkinter só é importado aqui dentro, na hora de usar."""

    def configurar(self, motivo, tentar, dev=False) -> bool:
        from .tela import TelaDeConfiguracao
        return TelaDeConfiguracao(motivo, tentar, dev=dev).rodar()

    def rodar(self, nucleo, dev: bool = False) -> None:
        from .tela import App
        App(nucleo, dev=dev).rodar()
