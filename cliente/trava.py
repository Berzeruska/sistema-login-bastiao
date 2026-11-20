"""Como a tela de identificação cobre o notebook.

A tela é uma CORTINA, não uma porta: em tela cheia, sempre por cima, sem
botão de fechar, ela impede o uso normal sem um PIN verificado, mas não
resiste a quem tem permissão de administrador no Windows (Gerenciador de
Tarefas, outro usuário...). A trava completa depende da configuração do TI:
usuário padrão restrito e, onde for possível, modo quiosque (ver
docs/INSTALACAO.md). O que a cortina não impede, ela denuncia: qualquer
contorno vira ocorrência de USO INDEVIDO.

Este arquivo não importa tkinter: recebe a janela pronta. Assim as regras
da trava são testadas com uma janela de mentira, sem abrir nada na tela.
"""

ATRIBUTOS_DA_TRAVA = (("-fullscreen", True), ("-topmost", True))


def aplicar_trava(janela) -> None:
    """Tela cheia, sempre por cima, e o X / Alt+F4 não fecham."""
    for nome, valor in ATRIBUTOS_DA_TRAVA:
        janela.attributes(nome, valor)
    janela.protocol("WM_DELETE_WINDOW", lambda: None)


def reforcar_trava(janela) -> None:
    """Chamado a cada 250 ms enquanto a tela deve cobrir tudo: se alguém
    tirou a janela de cima ou da tela cheia, ela volta."""
    for nome, valor in ATRIBUTOS_DA_TRAVA:
        janela.attributes(nome, valor)
    janela.lift()
    if janela.focus_get() is None:  # o foco foi para outro programa: puxa de volta
        janela.focus_force()


def deve_cobrir(modo: str) -> bool:
    """Em quais modos a tela precisa estar cobrindo o notebook."""
    from .nucleo import LOGIN, TELA_APAGADA
    return modo in (LOGIN, TELA_APAGADA)
