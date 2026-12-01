"""Áreas de trabalho virtuais (Win+Ctrl+D), achado na VM de teste em 01/12/2026.

"Sempre por cima" só vale dentro da área em que a janela está: numa área nova,
o aluno via a área de trabalho livre. A trava agora leva a tela para a área à
vista a cada 250 ms. Nenhum teste abre janela; o lado do Windows é conferido
no texto (aqui não há Windows) e foi provado na VM.
"""

from pathlib import Path

import pytest

from cliente.plataforma import Plataforma, PlataformaFalsa
from cliente.trava import reforcar_trava
from tests.test_online_etapa5 import windows  # noqa: F401 (fixture)

RAIZ = Path(__file__).resolve().parent.parent


class JanelaDeMentira:
    def __init__(self, quadro="0x1a2b"):
        self.atributos, self.chamadas, self.quadro = {}, [], quadro

    def attributes(self, nome, valor):
        self.atributos[nome] = valor

    def lift(self):
        self.chamadas.append("lift")

    def focus_get(self):
        return object()

    def focus_force(self):
        self.chamadas.append("focus_force")

    def wm_frame(self):
        return self.quadro


def test_tela_noutra_area_e_trazida_para_a_area_a_vista():
    plataforma = PlataformaFalsa()
    plataforma.noutra_area = True
    janela = JanelaDeMentira("0x1a2b")
    reforcar_trava(janela, plataforma)
    assert plataforma.trazidas == [0x1A2B]  # o número da janela de fora (a moldura do Windows)
    assert janela.chamadas == ["lift"]  # e o resto da trava continua


def test_tela_ja_na_area_a_vista_nao_e_mexida():
    plataforma = PlataformaFalsa()
    reforcar_trava(JanelaDeMentira(), plataforma)
    assert plataforma.trazidas == []


def test_sem_o_numero_da_janela_a_trava_continua():
    plataforma = PlataformaFalsa()
    plataforma.noutra_area = True
    janela = JanelaDeMentira(quadro="")
    reforcar_trava(janela, plataforma)
    assert plataforma.trazidas == [] and janela.atributos == {"-fullscreen": True, "-topmost": True}


def test_sem_plataforma_e_sem_area_virtual_nada_muda():
    janela = JanelaDeMentira()
    reforcar_trava(janela)  # chamadas antigas continuam valendo
    assert janela.chamadas == ["lift"]
    assert Plataforma().trazer_para_area_atual(123) is False  # padrão: não faz nada


def test_as_duas_telas_passam_a_plataforma_para_a_trava():
    fonte = (RAIZ / "cliente" / "tela.py").read_text(encoding="utf-8")
    assert "reforcar_trava(self.root)" not in fonte
    assert fonte.count("reforcar_trava(self.root, self.plataforma)") == 3
    assert "self.plataforma = None if dev else plataforma_atual()" in fonte  # configuração: nunca no --dev
    assert "self.plataforma = nucleo.plataforma" in fonte


def test_windows_usa_a_api_documentada_e_so_move_a_propria_janela():
    fonte = (RAIZ / "cliente" / "plataforma_windows.py").read_text(encoding="utf-8")
    assert "{aa509086-5ca9-4c25-8f95-589d3c07b48a}" in fonte  # CLSID_VirtualDesktopManager
    assert "{a5cd92ff-29be-454c-8d04-d82879fb3f1b}" in fonte  # IID_IVirtualDesktopManager
    # nada de janela nova: janelas criadas à mão não ganham área (provado na VM)
    trecho = fonte.split("class AreasDeTrabalho")[1].split("def _pid_da_janela")[0]
    assert "CreateWindowExW" not in trecho
    assert "except OSError" in fonte.split("def trazer_para_area_atual")[1]  # erro do COM não derruba a tela


# ---------------------------- a lógica do lado Windows, com o COM de mentira

def _areas(modulo, user32, situacao, frente=None, visiveis=()):
    """AreasDeTrabalho com o IVirtualDesktopManager trocado por funções Python.
    `situacao`: janela -> (na área à vista?, id da área) ; ausente = erro do COM."""
    areas = modulo.AreasDeTrabalho.__new__(modulo.AreasDeTrabalho)
    areas._objeto = object()
    movidas = []

    def esta(_obj, janela, saida):
        if janela not in situacao:
            return -1
        saida._obj.value = situacao[janela][0]
        return 0

    def area(_obj, janela, saida):
        if janela not in situacao or not situacao[janela][1]:
            return -1
        saida._obj.Data1 = situacao[janela][1]
        return 0

    def mover(_obj, janela, area_id):
        movidas.append((janela, area_id._obj.Data1))
        return 0
    areas._esta_na_area, areas._area_da_janela, areas._mover = esta, area, mover
    user32.GetForegroundWindow.return_value = frente
    user32.IsWindowVisible.side_effect = lambda j: 1

    def enumerar(funcao, _l):
        for janela in visiveis:
            if not funcao(janela, 0):
                break
        return 1
    user32.EnumWindows.side_effect = enumerar
    return areas, movidas


def test_tela_fora_vai_para_a_area_da_janela_da_frente(windows):
    modulo, user32, _ = windows
    areas, movidas = _areas(modulo, user32, {10: (False, 1), 20: (True, 2)}, frente=20)
    assert areas.trazer(10) is True
    assert movidas == [(10, 2)]


def test_frente_sem_area_procura_outra_janela_visivel_na_area(windows):
    modulo, user32, _ = windows
    # 30 = barra de tarefas (de todas as áreas, sem id); 40 = um programa na área nova
    areas, movidas = _areas(modulo, user32, {10: (False, 1), 30: (True, 0), 40: (True, 2)}, frente=30,
                            visiveis=(10, 30, 40))
    assert areas.trazer(10) is True and movidas == [(10, 2)]


def test_area_nova_vazia_nao_tem_para_onde_ir(windows):
    modulo, user32, _ = windows
    areas, movidas = _areas(modulo, user32, {10: (False, 1), 30: (True, 0)}, frente=30, visiveis=(10, 30))
    assert areas.trazer(10) is False and movidas == []


@pytest.mark.parametrize("situacao", [{10: (True, 1)}, {}])
def test_ja_na_area_ou_sem_resposta_do_windows_nao_move(windows, situacao):
    modulo, user32, _ = windows
    areas, movidas = _areas(modulo, user32, situacao, frente=10)
    assert areas.trazer(10) is False and movidas == []


def test_sem_o_com_a_trava_segue_como_antes(windows):
    modulo, _, _ = windows
    modulo.ole32.CoCreateInstance.return_value = -2147221164  # REGDB_E_CLASSNOTREG: Windows sem a API
    plataforma = modulo.PlataformaWindows()
    assert plataforma.trazer_para_area_atual(10) is False
    assert plataforma._areas._objeto is None
