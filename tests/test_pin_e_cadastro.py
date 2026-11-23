"""Regras do PIN e do cadastro inicial."""

import pytest


@pytest.mark.parametrize("pin", ["123", "12345", "abcd", "12a4", " 1234", "1234 ", "", "١٢٣٤", "1.23"])
def test_pin_precisa_ter_exatamente_4_digitos(cenario, pin):
    cenario.liberar()
    r = cenario.cadastrar(pin=pin)
    assert r.status_code == 400
    assert r.json["erro"] == "pin_invalido"
    assert cenario.aluno("Bruno Exemplo Lima", "2º B")["pin_hash"] is None


def test_pin_numerico_nao_inteiro_e_recusado(cenario):
    cenario.liberar()
    r = cenario.nb("POST", "/api/notebook/cadastro-pin",
                   {"email": "bruno.lima@escola.example", "turma": "2º B", "pin": 1234, "confirmacao": 1234})
    assert r.json["erro"] == "pin_invalido"


def test_pin_com_zeros_a_esquerda_e_aceito(cenario):
    cenario.liberar()
    assert cenario.cadastrar(pin="0042").status_code == 201
    assert cenario.login(pin="0042").status_code == 201


def test_cadastro_recusado_sem_sala_liberada(cenario):
    r = cenario.cadastrar()
    assert r.status_code == 403
    assert r.json["erro"] == "cadastro_nao_liberado"


def test_liberacao_de_outra_sala_nao_vale(cenario):
    cenario.liberar("3º A")
    assert cenario.cadastrar().json["erro"] == "cadastro_nao_liberado"


def test_liberacao_dura_30_minutos(cenario):
    cenario.liberar()
    cenario.relogio.avancar(minutes=29, seconds=59)
    assert cenario.cadastrar(email="ana.ficticia@escola.example").status_code == 201
    cenario.relogio.avancar(seconds=1)  # 30 min exatos: acabou
    assert cenario.cadastrar(email="carla.rocha@escola.example").json["erro"] == "cadastro_nao_liberado"


def test_cadastro_recusado_se_aluno_ja_tem_pin(com_pin):
    r = com_pin.cadastrar(pin="9999")
    assert r.status_code == 409
    assert r.json["erro"] == "pin_ja_cadastrado"
    # o PIN antigo continua valendo
    assert com_pin.login(pin="1234").status_code == 201


def test_confirmacao_diferente_e_recusada(cenario):
    cenario.liberar()
    r = cenario.cadastrar(pin="1234", confirmacao="1243")
    assert r.json["erro"] == "pin_nao_confere"


def test_cadastro_de_aluno_fora_da_lista_e_recusado(cenario):
    cenario.liberar()
    r = cenario.cadastrar(email="fulano.inexistente@escola.example")
    assert r.status_code == 403
    assert r.json["erro"] == "acesso_nao_autorizado"


def test_aceite_pin_so_recriado_depois_que_professor_apaga(com_pin):
    """Critério: o PIN só é criado com liberação e não é recriado sem o professor apagar."""
    aluno_id = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    assert com_pin.cadastrar(pin="5555").json["erro"] == "pin_ja_cadastrado"

    r = com_pin.prof("DELETE", f"/api/professor/alunos/{aluno_id}/pin")
    assert r.status_code == 200
    assert com_pin.cadastrar(pin="5555").json["erro"] == "cadastro_nao_liberado"  # falta liberar este aluno
    com_pin.prof("POST", f"/api/professor/alunos/{aluno_id}/liberar-pin")
    assert com_pin.cadastrar(pin="5555").status_code == 201
    assert com_pin.login(pin="1234").json["erro"] == "dados_nao_conferem"
    assert com_pin.login(pin="5555").status_code == 201


def test_pin_nunca_fica_em_texto_puro(com_pin):
    guardado = com_pin.aluno("Bruno Exemplo Lima", "2º B")["pin_hash"]
    assert guardado.startswith("hmac_pbkdf2_sha256$")
    assert "1234" not in guardado.split("$", 2)[2]
    # e não aparece em nenhuma tabela
    despejo = "\n".join(com_pin.con.iterdump())
    assert "'1234'" not in despejo


def test_mesmo_pin_gera_hashes_diferentes(cenario):
    cenario.liberar()
    cenario.cadastrar(email="ana.ficticia@escola.example", pin="1111")
    cenario.cadastrar(email="carla.rocha@escola.example", pin="1111")
    a = cenario.aluno("Ana Paula Ficticia", "2º B")["pin_hash"]
    c = cenario.aluno("Carla Teste Rocha", "2º B")["pin_hash"]
    assert a != c  # o sal é diferente
