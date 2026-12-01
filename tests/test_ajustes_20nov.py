"""Ajustes de 20/11/2026: login só online, recusa "acesso não autorizado",
BURLA DO LOGIN (antes "USO INDEVIDO") e trava da tela. Nenhum teste abre janela: a trava é testada
com uma janela de mentira, e o tkinter continua bloqueado (conftest)."""

import json
from pathlib import Path

import pytest

from cliente import nucleo as N
from cliente.trava import ATRIBUTOS_DA_TRAVA, aplicar_trava, deve_cobrir, reforcar_trava
from servidor import cadeia, regras
from tests.conftest import SENHA_ADM

RAIZ = Path(__file__).resolve().parent.parent


# ===================================== 3. só a lista cadastrada usa os notebooks

def test_login_fora_da_lista_e_recusa_limpa_registrada(com_pin):
    r = com_pin.nb("POST", "/api/notebook/login", {"email": "outro.curso@escola.example", "turma": "2º A", "pin": "1234",
                                                   "token_sessao": "t" * 30})
    assert r.status_code == 403
    assert r.json["erro"] == "acesso_nao_autorizado"
    assert r.json["mensagem"].startswith("Acesso não autorizado")
    # não é sessão (nem suspeita): o notebook não foi liberado
    assert com_pin.con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 0
    registro = com_pin.auditoria("acesso_nao_autorizado")[-1]
    detalhes = json.loads(registro["detalhes"])
    assert (registro["ator_tipo"], registro["alvo"]) == ("maquina", "maquina:NB-ESC-01")
    assert (detalhes["email_digitado"], detalhes["turma_digitada"]) == ("outro.curso@escola.example", "2º A")
    assert (detalhes["maquina"], detalhes["horario"], detalhes["etapa"]) == (
        "NB-ESC-01", "2026-11-18T11:00:00+00:00", "login")
    assert cadeia.verificar_tudo(com_pin.con) == []


def test_primeiro_acesso_fora_da_lista_tambem_e_registrado(cenario):
    cenario.liberar("2º B")
    r = cenario.cadastrar(email="fulano.inventado@escola.example", turma="2º B")
    assert r.status_code == 403 and r.json["erro"] == "acesso_nao_autorizado"
    recusa = regras.acessos_nao_autorizados(cenario.con)[0]
    assert (recusa["email_digitado"], recusa["turma_digitada"], recusa["maquina"], recusa["etapa"]) == (
        "fulano.inventado@escola.example", "2º B", "NB-ESC-01", "primeiro_acesso")


def test_texto_digitado_enorme_e_cortado(com_pin):
    com_pin.login(email="x" * 5000, turma="y" * 5000)
    recusa = regras.acessos_nao_autorizados(com_pin.con)[0]
    assert len(recusa["email_digitado"]) == 254 and len(recusa["turma_digitada"]) == 40


def test_pin_errado_de_aluno_cadastrado_nao_e_acesso_nao_autorizado(com_pin):
    assert com_pin.login(pin="9999").json["erro"] == "dados_nao_conferem"
    assert regras.acessos_nao_autorizados(com_pin.con) == []


def test_incluir_outra_turma_e_so_cadastrar(com_pin, tmp_path):
    assert com_pin.login(email="nova.aluna@escola.example", turma="1º A").json["erro"] == "acesso_nao_autorizado"
    lista = tmp_path / "outra_turma.csv"
    lista.write_text("nome,email,turma\nNova Aluna Teste,nova.aluna@escola.example,1º A\n", encoding="utf-8")
    regras.importar_alunos(com_pin.con, com_pin.relogio(), SENHA_ADM, lista)
    com_pin.liberar("1º A")
    assert com_pin.cadastrar(email="nova.aluna@escola.example", turma="1º A", pin="2468").status_code == 201
    assert com_pin.login(email="nova.aluna@escola.example", turma="1º A", pin="2468").status_code == 201


# =================================================== 1. login só online

def test_regras_nao_tem_mais_login_provisorio():
    assert not hasattr(regras, "login_provisorio")
    fonte = (RAIZ / "cliente" / "nucleo.py").read_text(encoding="utf-8")
    assert "login_provisorio" not in fonte and "login-provisorio" not in fonte


# ===================================================== 2. BURLA DO LOGIN

@pytest.mark.parametrize("tipo", ["uso_sem_sessao", "janela_contornada"])
def test_contorno_e_severidade_alta_e_devolve_aviso_para_a_maquina(cenario, tipo):
    corpo = {"tipo": tipo, "fila": {"instancia": "f-1", "seq": 1}}
    r = cenario.nb("POST", "/api/notebook/ocorrencias", corpo)
    assert r.status_code == 201
    assert r.json["severidade"] == "alta" and r.json["aviso"] == regras.AVISO_BURLA_DO_LOGIN
    # reenvio da fila: mesma resposta, com o aviso, sem gravar de novo
    de_novo = cenario.nb("POST", "/api/notebook/ocorrencias", corpo)
    assert de_novo.json["duplicado"] and de_novo.json["aviso"] == regras.AVISO_BURLA_DO_LOGIN
    assert len(regras.ocorrencias_de_burla(cenario.con)) == 1


@pytest.mark.parametrize("tipo", ["fila_adulterada", "fila_apagada", "cliente_encerrado_a_forca"])
def test_ocorrencia_comum_nao_e_burla(cenario, tipo):
    r = cenario.nb("POST", "/api/notebook/ocorrencias", {"tipo": tipo})
    assert r.json["severidade"] == "normal" and "aviso" not in r.json
    assert regras.ocorrencias_de_burla(cenario.con) == []


# ================================================================ 2. trava

class JanelaDeMentira:
    """Anota o que a trava pede, como uma janela Tk faria, sem abrir nada."""

    def __init__(self, com_foco=True):
        self.atributos, self.protocolos, self.chamadas = {}, {}, []
        self.com_foco = com_foco

    def attributes(self, nome, valor):
        self.atributos[nome] = valor

    def protocol(self, nome, funcao):
        self.protocolos[nome] = funcao

    def lift(self):
        self.chamadas.append("lift")

    def focus_get(self):
        return object() if self.com_foco else None

    def focus_force(self):
        self.chamadas.append("focus_force")


def test_trava_tela_cheia_por_cima_e_sem_fechar():
    janela = JanelaDeMentira()
    aplicar_trava(janela)
    assert janela.atributos == {"-fullscreen": True, "-topmost": True}
    fechar = janela.protocolos["WM_DELETE_WINDOW"]
    assert fechar() is None  # o X e o Alt+F4 não fazem nada


def test_reforco_traz_a_janela_de_volta_e_puxa_o_foco_so_quando_perdeu():
    janela = JanelaDeMentira(com_foco=True)
    janela.atributos["-topmost"] = False  # alguém tirou de cima
    reforcar_trava(janela)
    assert janela.atributos == dict(ATRIBUTOS_DA_TRAVA)
    assert janela.chamadas == ["lift"]  # com foco, não rouba o campo que o aluno está digitando
    sem_foco = JanelaDeMentira(com_foco=False)
    reforcar_trava(sem_foco)
    assert sem_foco.chamadas == ["lift", "focus_force"]


def test_tela_cobre_no_login_e_no_bloqueio_e_some_na_sessao():
    assert deve_cobrir(N.LOGIN) and deve_cobrir(N.TELA_APAGADA)
    assert not deve_cobrir(N.SESSAO) and not deve_cobrir(N.MANUTENCAO)


def test_tela_tk_usa_a_trava_e_volta_quando_e_escondida():
    """Conferência no texto: o tkinter não é importado nos testes."""
    fonte = (RAIZ / "cliente" / "tela.py").read_text(encoding="utf-8")
    assert "aplicar_trava(self.root)" in fonte and "reforcar_trava(self.root, self.plataforma)" in fonte
    assert '"<Unmap>"' in fonte and "self.root.after(0, self._voltar_para_frente)" in fonte
    assert "aviso_atual()" in fonte


# =========================================================== documentação

def test_documentos_dizem_que_nao_ha_login_provisorio_e_que_a_tela_e_cortina():
    claude = (RAIZ / "CLAUDE.md").read_text(encoding="utf-8")
    instalacao = (RAIZ / "docs" / "INSTALACAO.md").read_text(encoding="utf-8")
    especificacao = (RAIZ / "docs" / "ESPECIFICACAO.md").read_text(encoding="utf-8")
    for texto in (claude, especificacao):
        assert "não há login provisório" in texto.lower()
    for texto in (claude, instalacao):
        assert "cortina, não porta" in texto.lower()
        assert "quiosque" in texto.lower() and "usuário padrão" in texto.lower()
    assert "BURLA DO LOGIN" in claude and "BURLA DO LOGIN" in instalacao


def test_modulo_5_registra_emprestimo_so_por_contagem():
    texto = (RAIZ / "docs" / "MODULO_DISTRIBUICAO.md").read_text(encoding="utf-8")
    assert "pessoa leiga" in texto
    assert "quantos notebooks, para qual sala, com qual professor" in texto.lower()
    assert "à prova de leigo" in texto
    assert "token da máquina" in texto
    assert "lista dos números físicos emprestados" not in texto
