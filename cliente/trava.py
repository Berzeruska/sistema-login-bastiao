"""Como a tela de identificação cobre o notebook.

A tela é uma CORTINA, não uma porta: em tela cheia, sempre por cima, sem
botão de fechar, ela impede o uso normal sem um PIN verificado. Fechada, volta
sozinha (vigia.py); usar a máquina por cima dela vira BURLA DO LOGIN (burla.py).
Mas não é tranca absoluta: quem fecha a tela e a vigia juntas passa, e nada
fica registrado até o próximo logon. Ver "Limites conhecidos" em
docs/ESPECIFICACAO.md e como o TI pode reforçar em docs/INSTALACAO.md, 7.1.

No modo --dev a trava NUNCA liga: a tela abre como janela comum, que fecha,
sem tela cheia, sem ficar por cima e sem voltar para a frente a cada 250 ms.
Assim dá para inspecionar a tela sem risco de prender a máquina.

Este arquivo não importa tkinter: recebe a janela pronta. Assim as regras
da trava são testadas com uma janela de mentira, sem abrir nada na tela.
"""

ATRIBUTOS_DA_TRAVA = (("-fullscreen", True), ("-topmost", True))


def aplicar_trava(janela) -> None:
    """Tela cheia, sempre por cima, e o X / Alt+F4 não fecham."""
    for nome, valor in ATRIBUTOS_DA_TRAVA:
        janela.attributes(nome, valor)
    janela.protocol("WM_DELETE_WINDOW", lambda: None)


def reforcar_trava(janela, plataforma=None) -> None:
    """Chamado a cada 250 ms enquanto a tela deve cobrir tudo: se alguém
    tirou a janela de cima ou da tela cheia, ela volta. Se o aluno abriu outra
    área de trabalho virtual (Win+Ctrl+D), ela vai para lá: "sempre por cima"
    só vale dentro da área em que a janela está."""
    if plataforma is not None:
        try:
            plataforma.trazer_para_area_atual(int(janela.wm_frame(), 16))
        except (ValueError, TypeError):
            pass  # sem o número da janela, fica o resto da trava
    for nome, valor in ATRIBUTOS_DA_TRAVA:
        janela.attributes(nome, valor)
    janela.lift()
    try:
        sem_foco = janela.focus_get() is None
    except KeyError:  # o Tk não sabe nomear algumas janelas internas dele: o foco é nosso
        sem_foco = False
    if sem_foco:  # o foco foi para outro programa: puxa de volta
        janela.focus_force()


def deve_cobrir(modo: str) -> bool:
    """Em quais modos a tela precisa estar cobrindo o notebook."""
    from .nucleo import LOGIN, TELA_APAGADA
    return modo in (LOGIN, TELA_APAGADA)


TAMANHO_JANELA_DEV = "900x640"


def configurar_janela(janela, dev: bool, ao_fechar_dev) -> None:
    """Primeira configuração da janela. Com `dev`, janela comum que fecha."""
    if dev:
        janela.geometry(TAMANHO_JANELA_DEV)
        for nome, _ in ATRIBUTOS_DA_TRAVA:
            janela.attributes(nome, False)
        janela.protocol("WM_DELETE_WINDOW", ao_fechar_dev)
    else:
        aplicar_trava(janela)


def deve_reforcar(modo: str, dev: bool) -> bool:
    """Se a cada 250 ms a janela deve ser trazida de volta (nunca no --dev)."""
    return not dev and deve_cobrir(modo)
