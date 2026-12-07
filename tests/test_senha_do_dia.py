"""Senha do dia (07/12/2026): o adm vê no painel uma senha que muda à meia-noite
(horário de Brasília). Digitada no campo do PIN da tela de login, libera o
notebook como o desbloqueio do adm, e toda entrada fica registrada.

Nenhum teste abre janela."""

from datetime import datetime, timezone

import pytest

from cliente import nucleo as N
from servidor import cadeia, regras
from tests.conftest import SENHA_ADM
from tests.test_cliente import amb  # noqa: F401 (fixture)
from tests.test_painel import Navegador, adm, app, maquina, nav  # noqa: F401 (fixtures)


def _senha(cfg, agora):
    return regras.senha_do_dia(cfg.chave_secreta, agora)


# ================================================================ a senha

def test_formato_e_alfabeto_sem_confusao(cfg, relogio):
    senha = _senha(cfg, relogio())
    assert len(senha) == 9 and senha[4] == "-"
    assert not set(senha.replace("-", "")) & set("O0I1L")


def test_muda_a_meia_noite_de_brasilia(cfg):
    # 02:59 UTC = 23:59 em Brasília (ainda dia 18); 03:00 UTC = 00:00 do dia 19.
    antes = datetime(2026, 11, 19, 2, 59, tzinfo=timezone.utc)
    meia_noite = datetime(2026, 11, 19, 3, 0, tzinfo=timezone.utc)
    manha = datetime(2026, 11, 18, 11, 0, tzinfo=timezone.utc)
    assert _senha(cfg, antes) == _senha(cfg, manha)
    assert _senha(cfg, meia_noite) != _senha(cfg, antes)


def test_depende_da_chave_secreta(cfg, relogio):
    assert regras.senha_do_dia("outra-chave", relogio()) != _senha(cfg, relogio())


@pytest.mark.parametrize("digitada", ["ABCD-EFGH", "abcdefgh", " abcd efgh ", "AbCd-eFgH"])
def test_aceita_minusculas_espaco_e_hifen(digitada):
    assert regras.normalizar_senha_do_dia(digitada) == "ABCD-EFGH"


@pytest.mark.parametrize("digitada", ["", "1234", "ABCDEFG", "ABCDEFGHI", None])
def test_tamanho_errado_nunca_confere(digitada):
    assert regras.normalizar_senha_do_dia(digitada) == ""


# =================================================================== API

def test_senha_certa_libera_e_fica_na_auditoria(cenario, cfg):
    r = cenario.nb("POST", "/api/notebook/senha-do-dia", {"senha": _senha(cfg, cenario.relogio()).lower()})
    assert r.status_code == 200 and r.json["ok"] is True
    registro = cenario.auditoria("entrada_senha_do_dia")[-1]
    assert registro["ator_tipo"] == "maquina" and registro["alvo"] == "maquina:NB-ESC-01"
    assert cadeia.verificar_tudo(cenario.con) == []


def test_senha_errada_ou_de_ontem_nao_libera_e_fica_registrada(cenario, cfg):
    ontem = _senha(cfg, cenario.relogio())
    cenario.relogio.avancar(days=1)
    for senha in (ontem, "ZZZZ-ZZZZ"):
        r = cenario.nb("POST", "/api/notebook/senha-do-dia", {"senha": senha})
        assert r.status_code == 403 and r.json["erro"] == "senha_incorreta"
    assert len(cenario.auditoria("senha_do_dia_errada")) == 2
    assert cenario.auditoria("entrada_senha_do_dia") == []
    assert all(ontem not in (a["detalhes"] or "") for a in cenario.auditoria())  # a senha não vai para o log


def test_erros_seguidos_fazem_o_notebook_esperar(cenario, cfg):
    for _ in range(10):
        assert cenario.nb("POST", "/api/notebook/senha-do-dia", {"senha": "ZZZZ-ZZZZ"}).status_code == 403
    certa = {"senha": _senha(cfg, cenario.relogio())}
    assert cenario.nb("POST", "/api/notebook/senha-do-dia", certa).status_code == 429
    assert cenario.nb("POST", "/api/notebook/senha-do-dia", certa, token=cenario.token_nb2).status_code == 200


def test_sem_token_de_maquina_nao_tenta(cenario, cfg):
    r = cenario.cliente.post("/api/notebook/senha-do-dia", json={"senha": _senha(cfg, cenario.relogio())})
    assert r.status_code == 401


# ================================================================ painel

def test_so_o_adm_ve_a_senha_e_as_entradas(adm, app, cfg, con, relogio, maquina):  # noqa: F811
    texto = adm.texto("/painel/maquinas")
    assert "Senha do dia" in texto and _senha(cfg, relogio()) in texto
    assert "Nenhuma entrada com a senha do dia." in texto
    regras.entrar_com_senha_do_dia(con, relogio(), cfg, maquina, _senha(cfg, relogio()))
    with pytest.raises(regras.ErroRegra):
        regras.entrar_com_senha_do_dia(con, relogio(), cfg, maquina, "ZZZZ-ZZZZ")
    texto = adm.texto("/painel/maquinas")
    assert "entrou" in texto and "senha errada" in texto and maquina["nome"] in texto


def test_professor_nao_ve_a_senha(app, cfg, relogio):  # noqa: F811
    from tests.test_painel import SENHA_PROF
    navegador = Navegador(app)
    navegador.entrar("prof.maria", SENHA_PROF)
    assert navegador.cliente.get("/painel/maquinas").status_code == 403
    for url in ("/painel/sessoes", "/painel/turmas", "/painel/ocorrencias"):
        assert _senha(cfg, relogio()) not in navegador.texto(url)


# =============================================================== notebook

def _senha_amb(amb):  # noqa: F811
    return regras.senha_do_dia(amb.cfg_servidor.chave_secreta, amb.relogio())


def test_senha_do_dia_no_campo_do_pin_libera_o_notebook(amb):  # noqa: F811
    r = amb.nucleo.entrar("", "", _senha_amb(amb))  # sem turma nem e-mail
    assert r.ok and amb.nucleo.modo == N.MANUTENCAO
    assert amb.con.execute("SELECT COUNT(*) FROM auditoria WHERE acao = 'entrada_senha_do_dia'").fetchone()[0] == 1
    amb.nucleo.sair_da_manutencao()
    assert amb.nucleo.modo == N.LOGIN


def test_senha_do_dia_errada_no_notebook(amb):  # noqa: F811
    r = amb.nucleo.entrar("2º B", "bruno.lima@escola.example", "ZZZZ-ZZZZ")
    assert not r.ok and r.mensagem == "Dados não conferem." and amb.nucleo.modo == N.LOGIN


def test_pin_de_4_digitos_continua_sendo_pin(amb):  # noqa: F811
    assert amb.nucleo.entrar("2º B", "bruno.lima@escola.example", "1234").ok
    assert amb.nucleo.modo == N.SESSAO
    assert amb.con.execute("SELECT COUNT(*) FROM auditoria WHERE acao LIKE '%senha_do_dia%'").fetchone()[0] == 0


def test_sem_rede_a_senha_do_dia_nao_libera(amb):  # noqa: F811
    amb.cair_rede()
    r = amb.nucleo.entrar("", "", _senha_amb(amb))
    assert not r.ok and r.mensagem == N.SEM_CONEXAO and amb.nucleo.modo == N.LOGIN


def test_notebook_nao_guarda_a_senha_do_dia(amb):  # noqa: F811
    senha = _senha_amb(amb)
    amb.nucleo.entrar("", "", senha)
    guardado = repr(amb.nucleo.arm._estado) + repr(amb.nucleo.arm._itens)
    assert senha not in guardado and senha.replace("-", "") not in guardado
