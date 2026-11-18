"""Login do aluno, bloqueio, sinal de vida e encerramento."""

from servidor import regras


def test_aceite_aluno_da_lista_entra_e_nome_fora_e_recusado(com_pin):
    r = com_pin.login()
    assert r.status_code == 201
    assert com_pin.sessao(r.json["sessao_id"])["saida"] is None

    r = com_pin.login(nome="Fulano Inexistente")
    assert r.status_code == 401
    assert r.json["erro"] == "aluno_nao_encontrado"


def test_nome_certo_na_sala_errada_e_recusado(com_pin):
    assert com_pin.login(sala="3º A").json["erro"] == "aluno_nao_encontrado"


def test_aluno_sem_pin_nao_entra(cenario):
    r = cenario.login(nome="Carla Teste Rocha")
    assert r.status_code == 409
    assert r.json["erro"] == "pin_nao_cadastrado"


def test_aceite_sessao_fica_no_banco_na_hora(com_pin):
    """Critério 'aparece no painel em até 1 minuto': no servidor, a sessão existe assim que o login responde."""
    sessao_id = com_pin.login().json["sessao_id"]
    s = com_pin.sessao(sessao_id)
    assert s["entrada"] == "2026-11-18T11:00:00+00:00"
    assert s["saida"] is None


def test_cinco_pins_errados_seguidos_bloqueiam(com_pin):
    for restantes in (4, 3, 2, 1):
        r = com_pin.login(pin="0000")
        assert r.status_code == 401
        assert r.json["tentativas_restantes"] == restantes
    r = com_pin.login(pin="0000")
    assert r.status_code == 403
    assert r.json["erro"] == "aluno_bloqueado"
    assert com_pin.aluno("Bruno Exemplo Lima", "2º B")["bloqueado"] == 1

    # bloqueado, nem o PIN certo entra
    assert com_pin.login(pin="1234").json["erro"] == "aluno_bloqueado"


def test_acerto_zera_a_contagem(com_pin):
    for _ in range(4):
        com_pin.login(pin="0000")
    assert com_pin.login(pin="1234").status_code == 201
    for _ in range(4):
        com_pin.login(pin="0000")
    assert com_pin.aluno("Bruno Exemplo Lima", "2º B")["bloqueado"] == 0


def test_erros_contam_por_aluno_em_qualquer_maquina(com_pin):
    for _ in range(3):
        com_pin.login(pin="0000")
    for _ in range(2):
        com_pin.login(pin="0000", token=com_pin.token_nb2)
    assert com_pin.aluno("Bruno Exemplo Lima", "2º B")["bloqueado"] == 1


def test_professor_desbloqueia_aluno(com_pin):
    for _ in range(5):
        com_pin.login(pin="0000")
    aluno_id = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    assert com_pin.prof("POST", f"/api/professor/alunos/{aluno_id}/desbloqueio").status_code == 200
    a = com_pin.aluno("Bruno Exemplo Lima", "2º B")
    assert (a["bloqueado"], a["tentativas_erradas"]) == (0, 0)
    assert com_pin.login().status_code == 201


def test_encerramento_normal(com_pin):
    sessao_id = com_pin.login().json["sessao_id"]
    for _ in range(40):
        com_pin.relogio.avancar(minutes=1)
        com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal")
    com_pin.relogio.avancar(seconds=30)
    assert com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/encerramento").status_code == 200
    s = com_pin.sessao(sessao_id)
    assert s["tipo_encerramento"] == "normal"
    assert s["saida"] == "2026-11-18T11:40:30+00:00"


def test_aceite_sem_sinal_por_mais_de_3_min_encerra_sem_aviso_no_ultimo_sinal(com_pin):
    """Critério: desligar à força registra a saída pelo último sinal, como sem aviso."""
    sessao_id = com_pin.login().json["sessao_id"]
    com_pin.relogio.avancar(minutes=1)
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal")  # 11:01:00
    ultimo = "2026-11-18T11:01:00+00:00"

    com_pin.relogio.avancar(minutes=3)  # exatamente 3 min: ainda não
    assert regras.encerrar_sessoes_sem_sinal(com_pin.con, com_pin.relogio()) == 0
    assert com_pin.sessao(sessao_id)["saida"] is None

    com_pin.relogio.avancar(seconds=1)  # mais de 3 min
    assert regras.encerrar_sessoes_sem_sinal(com_pin.con, com_pin.relogio()) == 1
    s = com_pin.sessao(sessao_id)
    assert s["tipo_encerramento"] == "sem_aviso"
    assert s["motivo_encerramento"] == regras.MOTIVO_SEM_SINAL
    assert s["saida"] == ultimo


def test_sessao_sem_nenhum_sinal_fecha_na_entrada(com_pin):
    sessao_id = com_pin.login().json["sessao_id"]
    com_pin.relogio.avancar(minutes=10)
    regras.encerrar_sessoes_sem_sinal(com_pin.con, com_pin.relogio())
    s = com_pin.sessao(sessao_id)
    assert s["saida"] == s["entrada"]


def test_api_varre_sessoes_vencidas_e_recusa_sinal_atrasado(com_pin):
    sessao_id = com_pin.login().json["sessao_id"]
    com_pin.relogio.avancar(minutes=5)
    r = com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal")
    assert r.status_code == 409
    assert r.json["erro"] == "sessao_encerrada"
    assert r.json["tipo_encerramento"] == "sem_aviso"


def test_sinais_regulares_mantem_sessao_aberta(com_pin):
    sessao_id = com_pin.login().json["sessao_id"]
    for _ in range(60):  # uma hora de aula
        com_pin.relogio.avancar(seconds=60)
        assert com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal").status_code == 200
    assert com_pin.sessao(sessao_id)["saida"] is None


def test_maquina_nao_mexe_em_sessao_de_outra(com_pin):
    sessao_id = com_pin.login().json["sessao_id"]
    r = com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/encerramento", token=com_pin.token_nb2)
    assert r.status_code == 404


def test_novo_login_na_mesma_maquina_fecha_a_anterior(com_pin):
    primeira = com_pin.login().json["sessao_id"]
    com_pin.cadastrar(nome="Ana Paula Ficticia", pin="4321")
    com_pin.relogio.avancar(minutes=1)
    com_pin.nb("POST", f"/api/notebook/sessoes/{primeira}/sinal")
    com_pin.relogio.avancar(seconds=40)
    segunda = com_pin.login(nome="Ana Paula Ficticia", pin="4321").json["sessao_id"]

    s = com_pin.sessao(primeira)
    assert s["tipo_encerramento"] == "sem_aviso"
    assert s["motivo_encerramento"] == regras.MOTIVO_NOVO_LOGIN_MAQUINA
    assert s["saida"] == "2026-11-18T11:01:00+00:00"  # último sinal
    assert com_pin.sessao(segunda)["saida"] is None


def test_novo_login_do_aluno_em_outra_maquina_fecha_a_anterior_e_e_consultavel(com_pin):
    primeira = com_pin.login().json["sessao_id"]
    com_pin.relogio.avancar(minutes=2)
    segunda = com_pin.login(token=com_pin.token_nb2).json["sessao_id"]

    s = com_pin.sessao(primeira)
    assert s["tipo_encerramento"] == "sem_aviso"
    assert s["motivo_encerramento"] == regras.MOTIVO_NOVO_LOGIN_ALUNO
    assert com_pin.sessao(segunda)["saida"] is None

    suspeitas = regras.sessoes_com_pin_compartilhado(com_pin.con)
    assert [(l["id"], l["nome"], l["maquina"]) for l in suspeitas] == [
        (primeira, "Bruno Exemplo Lima", "NB-ESC-01")
    ]


def test_notebook_sem_token_ou_com_token_falso_e_recusado(com_pin):
    for cabecalhos in ({}, {"Authorization": "Bearer inventado"}, {"Authorization": "inventado"}):
        r = com_pin.cliente.post("/api/notebook/login", json={"nome": "Bruno Exemplo Lima",
                                                                "sala": "2º B", "pin": "1234"},
                                 headers=cabecalhos)
        assert r.status_code == 401
    assert com_pin.con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 0


def test_lista_de_alunos_para_a_tela_de_login(cenario):
    r = cenario.nb("GET", "/api/notebook/alunos")
    assert r.status_code == 200
    assert {"nome": "Bruno Exemplo Lima", "sala": "2º B"} in r.json["alunos"]
    assert all(set(a) == {"nome", "sala"} for a in r.json["alunos"])  # nada de hash ou contagem
