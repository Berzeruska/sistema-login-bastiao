"""Professor, adm, máquinas e auditoria."""

import json

import pytest

from servidor import regras
from servidor.regras import ErroRegra
from tests.conftest import SENHA_ADM, SENHA_PROF


def test_login_professor_errado_e_recusado(cenario):
    for usuario, senha in (("prof.maria", "errada123"), ("ninguem", SENHA_PROF)):
        r = cenario.cliente.post("/api/professor/login", json={"usuario": usuario, "senha": senha})
        assert r.status_code == 401
        assert r.json["erro"] == "login_invalido"


def test_rotas_de_professor_exigem_token(cenario):
    assert cenario.cliente.post("/api/professor/liberacoes", json={"turma": "2º B"}).status_code == 401
    r = cenario.cliente.post("/api/professor/liberacoes", json={"turma": "2º B"},
                             headers={"Authorization": "Bearer falso"})
    assert r.status_code == 401


def test_token_de_maquina_nao_serve_como_professor(cenario):
    r = cenario.prof("POST", "/api/professor/liberacoes", {"turma": "2º B"}, token=cenario.token_nb1)
    assert r.status_code == 401


def test_professor_desativado_perde_o_acesso(cenario):
    token = cenario.token_professor()
    cenario.con.execute("UPDATE professores SET ativo = 0 WHERE usuario = 'prof.maria'")
    r = cenario.prof("POST", "/api/professor/liberacoes", {"turma": "2º B"}, token=token)
    assert r.status_code == 403
    r = cenario.cliente.post("/api/professor/login", json={"usuario": "prof.maria", "senha": SENHA_PROF})
    assert r.status_code == 403


def test_token_de_professor_expira_em_8_horas(cenario, monkeypatch):
    token = cenario.token_professor()
    import itsdangerous.timed
    real = itsdangerous.timed.time.time
    monkeypatch.setattr(itsdangerous.timed.time, "time", lambda: real() + 8 * 3600 + 5)
    r = cenario.prof("GET", "/api/professor/alunos", token=token)
    assert r.json["erro"] == "token_expirado"


def test_liberar_turma_inexistente_e_recusado(cenario):
    r = cenario.prof("POST", "/api/professor/liberacoes", {"turma": "9º Z"})
    assert r.status_code == 404


def test_senhas_minimas(con, relogio):
    with pytest.raises(ErroRegra) as e:
        regras.criar_professor(con, relogio(), SENHA_ADM, "prof.curta", "Curta", "1234567")
    assert e.value.codigo == "senha_curta"


def test_adm_precisa_de_12_caracteres_e_e_unico(caminho_banco, relogio):
    from servidor.banco import conectar
    con = conectar(caminho_banco)
    with pytest.raises(ErroRegra):
        regras.criar_adm(con, relogio(), "curta12345")
    regras.criar_adm(con, relogio(), SENHA_ADM)
    with pytest.raises(ErroRegra) as e:
        regras.criar_adm(con, relogio(), "outra-senha-longa")
    assert e.value.codigo == "adm_ja_existe"


def test_criar_professor_exige_senha_do_adm(con, relogio):
    with pytest.raises(ErroRegra) as e:
        regras.criar_professor(con, relogio(), "senha-errada-xx", "prof.joao", "João", "senha-joao-1")
    assert e.value.codigo == "senha_adm_incorreta"
    assert con.execute("SELECT COUNT(*) FROM professores WHERE usuario = 'prof.joao'").fetchone()[0] == 0


def test_toda_acao_de_professor_vai_para_auditoria(com_pin):
    aluno_id = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    token = com_pin.token_professor()
    com_pin.prof("DELETE", f"/api/professor/alunos/{aluno_id}/pin", token=token)
    com_pin.prof("POST", f"/api/professor/alunos/{aluno_id}/zerar-tentativas", token=token)

    prof_id = com_pin.con.execute("SELECT id FROM professores WHERE usuario='prof.maria'").fetchone()["id"]
    acoes = [(a["ator_tipo"], a["ator_id"], a["acao"]) for a in com_pin.auditoria()
             if a["ator_tipo"] == "professor" and a["acao"] != "senha_errada"]
    # fixture com_pin: login + liberação; aqui: login + apagar + zerar tentativas
    assert acoes == [
        ("professor", prof_id, "trocar_senha"),  # primeiro acesso, feito no conftest
        ("professor", prof_id, "login"),
        ("professor", prof_id, "liberar_cadastro_pin"),
        ("professor", prof_id, "login"),
        ("professor", prof_id, "apagar_pin"),
        ("professor", prof_id, "zerar_tentativas_pin"),
    ]
    apagar = com_pin.auditoria("apagar_pin")[0]
    assert "Bruno Exemplo Lima" in apagar["alvo"]
    assert "1234" not in (apagar["detalhes"] or "")


def test_toda_acao_de_adm_vai_para_auditoria(cenario):
    regras.alterar_numero_fisico(cenario.con, cenario.relogio(), SENHA_ADM, "NB-ESC-01", "07")
    cenario.cliente.post("/api/adm/desbloqueio-maquina", json={"senha": SENHA_ADM},
                         headers={"Authorization": f"Bearer {cenario.token_nb1}"})
    acoes = [a["acao"] for a in cenario.auditoria() if a["ator_tipo"] == "adm" and a["acao"] != "senha_errada"]
    assert acoes == ["criar_adm", "criar_professor", "criar_turma", "criar_turma", "importar_alunos", "registrar_maquina",
                     "registrar_maquina", "alterar_numero_fisico", "desbloquear_maquina"]


def test_aceite_senha_do_adm_desbloqueia_e_fica_registrado(cenario):
    r = cenario.nb("POST", "/api/adm/desbloqueio-maquina", {"senha": SENHA_ADM}, token=cenario.token_nb2)
    assert r.status_code == 200
    registro = cenario.auditoria("desbloquear_maquina")[-1]
    assert registro["alvo"] == "maquina:NB-ESC-02"
    assert registro["horario"] == "2026-11-18T11:00:00+00:00"
    assert json.loads(registro["detalhes"]) == {"numero_fisico": "02"}


def test_desbloqueio_com_senha_errada_e_recusado(cenario):
    r = cenario.nb("POST", "/api/adm/desbloqueio-maquina", {"senha": "chute-qualquer"})
    assert r.status_code == 401
    assert cenario.auditoria("desbloquear_maquina") == []


def test_desbloqueio_exige_token_da_maquina(cenario):
    r = cenario.cliente.post("/api/adm/desbloqueio-maquina", json={"senha": SENHA_ADM})
    assert r.status_code == 401


def test_numero_fisico_opcional_unico_e_auditado(cenario):
    m = cenario.con.execute("SELECT numero_fisico FROM maquinas WHERE nome='NB-ESC-01'").fetchone()
    assert m["numero_fisico"] is None

    with pytest.raises(ErroRegra) as e:
        regras.alterar_numero_fisico(cenario.con, cenario.relogio(), "senha-errada-xx", "NB-ESC-01", "07")
    assert e.value.codigo == "senha_adm_incorreta"

    with pytest.raises(ErroRegra) as e:
        regras.alterar_numero_fisico(cenario.con, cenario.relogio(), SENHA_ADM, "NB-ESC-01", "02")
    assert e.value.codigo == "numero_fisico_em_uso"

    regras.alterar_numero_fisico(cenario.con, cenario.relogio(), SENHA_ADM, "NB-ESC-01", "07")
    regras.alterar_numero_fisico(cenario.con, cenario.relogio(), SENHA_ADM, "NB-ESC-01", None)
    historico = [json.loads(a["detalhes"]) for a in cenario.auditoria("alterar_numero_fisico")]
    assert historico == [{"antes": None, "depois": "07"}, {"antes": "07", "depois": None}]


def test_token_da_maquina_nao_fica_guardado(cenario):
    despejo = "\n".join(cenario.con.iterdump())
    assert cenario.token_nb1 not in despejo
