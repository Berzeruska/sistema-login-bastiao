"""Instalação simples (09/12/2026): o notebook se configura só com o número
escrito atrás dele, e o adm publica o programa novo pelo painel, sem console.

Nenhum teste abre janela."""

import io

import pytest

from servidor import cadeia, regras
from tests.test_online_etapa7 import OUTRO_ZIP, ZIP
from tests.test_cliente import amb  # noqa: F401 (fixture)
from tests.test_painel import Navegador, adm, app, nav, prof  # noqa: F401 (fixtures)


# ================================================================== API

def _configurar(cenario, numero):
    return cenario.cliente.post("/api/notebook/configurar", json={"numero": numero})


def test_numero_novo_cria_a_maquina_e_o_token_ja_vale(cenario):
    r = _configurar(cenario, " 12 ")
    assert r.status_code == 201 and r.json["nome"] == "NB-12"
    maquina = cenario.con.execute("SELECT * FROM maquinas WHERE numero_fisico = '12'").fetchone()
    assert maquina["nome"] == "NB-12" and maquina["revogada_em"] is None
    turmas = cenario.cliente.get("/api/notebook/turmas", headers={"Authorization": f"Bearer {r.json['token']}"})
    assert turmas.status_code == 200
    assert cenario.auditoria("notebook_configurado")[-1]["alvo"] == "maquina:NB-12"
    assert cadeia.verificar_tudo(cenario.con) == []


def test_mesmo_numero_de_novo_troca_o_token_e_nao_duplica(cenario):
    primeiro = _configurar(cenario, "12").json["token"]
    segundo = _configurar(cenario, "12").json["token"]
    assert primeiro != segundo
    assert cenario.con.execute("SELECT COUNT(*) FROM maquinas WHERE numero_fisico = '12'").fetchone()[0] == 1
    cabecalho = {"Authorization": f"Bearer {primeiro}"}
    assert cenario.cliente.get("/api/notebook/turmas", headers=cabecalho).status_code == 401
    assert len(cenario.auditoria("notebook_reconfigurado")) == 1


def test_numero_de_maquina_cadastrada_pelo_adm_reaproveita_ela(cenario):
    nome = cenario.con.execute("SELECT nome, numero_fisico FROM maquinas WHERE numero_fisico IS NOT NULL").fetchone()
    r = _configurar(cenario, nome["numero_fisico"])
    assert r.status_code == 201 and r.json["nome"] == nome["nome"]


def test_letras_viram_maiusculas_e_nome_ocupado_ganha_sufixo(cenario, con, relogio):
    from tests.conftest import SENHA_ADM
    regras.registrar_maquina(con, relogio(), SENHA_ADM, "NB-A7")  # nome ocupado, sem número
    r = _configurar(cenario, "a7")
    assert r.status_code == 201 and r.json["nome"] == "NB-A7-2"


@pytest.mark.parametrize("numero", ["", "   ", "1 2", "x" * 21, "../1", None, 7])
def test_numero_invalido_e_recusado(cenario, numero):
    r = _configurar(cenario, numero)
    assert r.status_code == 400 and r.json["erro"] == "numero_invalido"


# =============================================================== painel

def _enviar_zip(navegador, conteudo, nome="Bastiao.zip"):
    navegador.abrir("/painel/baixar")
    return navegador.enviar("/painel/baixar", {"arquivo": (io.BytesIO(conteudo), nome)},
                            content_type="multipart/form-data")


def test_adm_publica_o_programa_pelo_painel(adm, con):  # noqa: F811
    texto = _enviar_zip(adm, ZIP).get_data(as_text=True)
    assert "Programa publicado" in texto and "Baixar o Bastiao.zip" in texto
    publicado = regras.cliente_publicado(con)
    assert publicado and publicado["tamanho"] == len(ZIP)
    assert adm.cliente.get("/painel/baixar/Bastiao.zip").data == ZIP
    _enviar_zip(adm, OUTRO_ZIP)  # a versão seguinte substitui o download
    assert adm.cliente.get("/painel/baixar/Bastiao.zip").data == OUTRO_ZIP


def test_arquivo_que_nao_e_o_programa_e_recusado(adm, con):  # noqa: F811
    texto = _enviar_zip(adm, b"nao sou zip", "foto.zip").get_data(as_text=True)
    assert "não é o pacote do Bastião" in texto and regras.cliente_publicado(con) is None


def test_zip_grande_passa_so_para_o_adm(adm, app):  # noqa: F811
    grande = ZIP + b"\0" * (3 * 1024 * 1024)  # passa dos 2 MB do resto do site
    assert _enviar_zip(adm, grande).status_code != 413
    anonimo = Navegador(app)
    assert anonimo.enviar("/painel/baixar", {"arquivo": (io.BytesIO(grande), "Bastiao.zip")}, csrf=False,
                          content_type="multipart/form-data").status_code == 413


def test_professor_nao_publica(prof, con):  # noqa: F811
    assert "Programa novo" not in prof.texto("/painel/baixar")
    assert _enviar_zip(prof, ZIP).status_code == 403 and regras.cliente_publicado(con) is None


# ================================================ desligar o bloqueio (adm)

def _desligado(cenario, token=None):
    return cenario.nb("GET", "/api/notebook/turmas", token=token).json["bloqueio_desligado"]


def test_adm_desliga_e_religa_o_bloqueio_de_todos_pelo_painel(adm, con, cenario):  # noqa: F811
    assert _desligado(cenario) is False
    texto = adm.enviar("/painel/bloqueio", {"ligado": "0"}).get_data(as_text=True)
    assert "Bloqueio DESLIGADO em todos os notebooks" in texto and "Ligar o bloqueio em todos" in texto
    assert _desligado(cenario) is True and _desligado(cenario, cenario.token_nb2) is True
    adm.enviar("/painel/bloqueio", {"ligado": "1"})
    assert _desligado(cenario) is False
    acoes = [a["acao"] for a in cenario.auditoria() if a["acao"].endswith("_bloqueio")]
    assert acoes == ["desligar_bloqueio", "ligar_bloqueio"] and cadeia.verificar_tudo(con) == []


def test_desligar_so_um_notebook(adm, cenario):  # noqa: F811
    nome = cenario.con.execute("SELECT nome FROM maquinas ORDER BY id LIMIT 1").fetchone()["nome"]
    adm.enviar("/painel/bloqueio", {"ligado": "0", "maquina": nome})
    assert _desligado(cenario) is True and _desligado(cenario, cenario.token_nb2) is False
    adm.enviar("/painel/bloqueio", {"ligado": "1", "maquina": nome})
    assert _desligado(cenario) is False


def test_professor_nao_desliga_o_bloqueio(prof, cenario):  # noqa: F811
    assert prof.enviar("/painel/bloqueio", {"ligado": "0"}).status_code == 403
    assert _desligado(cenario) is False


def test_notebook_fecha_sozinho_quando_o_adm_desliga(amb, cfg):  # noqa: F811
    from cliente import nucleo as N
    from tests.conftest import SENHA_ADM
    assert amb.nucleo.entrar("2º B", "bruno.lima@escola.example", "1234").ok  # aluno usando
    assert not amb.nucleo.sair_porque_o_adm_desligou()
    regras.mudar_bloqueio(amb.con, amb.relogio(), SENHA_ADM, False)
    amb.avancar(seconds=61)  # o aviso chega na consulta de cada minuto
    assert amb.nucleo.bloqueio_desligado and amb.nucleo.sair_porque_o_adm_desligou()
    assert amb.nucleo.saida_autorizada and amb.nucleo.modo == N.LOGIN
    amb.avancar(seconds=2)  # a sessão do aluno foi encerrada no site
    assert amb.sessoes()[0]["saida"] is not None


def test_sem_aviso_do_site_nao_fecha(amb):  # noqa: F811
    amb.avancar(seconds=61)
    amb.cair_rede()
    amb.avancar(seconds=61)
    assert not amb.nucleo.sair_porque_o_adm_desligou() and not amb.nucleo.saida_autorizada
