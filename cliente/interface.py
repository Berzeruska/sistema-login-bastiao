"""Contrato entre o cliente e a sua tela.

A lógica (núcleo, fila, rede, configuração) não conhece o Tkinter: ela fala
com a tela por esta interface. Em uso real, a implementação é a do Tkinter
(tela.py, carregada só quando o cliente é aberto de propósito). Nos testes,
usa-se um dublê que só anota o que foi pedido, sem abrir janela nenhuma.
"""


class Interface:
    def mostrar_erro(self, texto: str) -> None:
        """Avisa algo que impede o cliente de abrir (ex.: notebook não configurado)."""
        raise NotImplementedError

    def rodar(self, nucleo, dev: bool = False) -> None:
        """Mostra a tela de login e só volta quando o cliente fechar."""
        raise NotImplementedError


class InterfaceTk(Interface):
    """A tela real. O tkinter só é importado aqui dentro, na hora de usar."""

    def mostrar_erro(self, texto: str) -> None:
        from .tela import mostrar_erro_de_configuracao
        mostrar_erro_de_configuracao(texto)

    def rodar(self, nucleo, dev: bool = False) -> None:
        from .tela import App
        App(nucleo, dev=dev).rodar()
