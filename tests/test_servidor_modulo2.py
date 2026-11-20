"""Servidor, ajustes do módulo 2: espera de 30 s, copiar-banco, horários
vindos da fila, retomada, confirmação de PIN, hash do adm, fila, versão do
cliente e ocorrências. (O login provisório foi removido em 20/11/2026.)"""

import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from servidor import cadeia, regras
from servidor.cli import main
from tests.conftest import SENHA_ADM

RAIZ = Path(__file__).resolve().parent.parent
TOKEN_A = "token-de-sessao-a-" + "x" * 20
TOKEN_B = "token-de-sessao-b-" + "y" * 20


def hora(cenario, minutos=0, segundos=0, fuso="-03:00"):
    """Hora no formato do notebook, deslocada do relógio do servidor."""
    from datetime import datetime
    momento = cenario.relogio() + timedelta(minutes=minutos, seconds=segundos)
    return momento.astimezone(datetime.fromisoformat(f"2026-01-01T00:00:00{fuso}").tzinfo).isoformat()


def _errar(cenario, vezes, token=None):
    return [cenario.login(pin="0000", token=token) for _ in range(vezes)]


# ====================================================== 1. espera de 30 s

def test_cinco_erros_pedem_espera_de_30_s(com_pin):
    respostas = _errar(com_pin, 5)
    assert [r.json["erro"] for r in respostas[:4]] == ["dados_nao_conferem"] * 4
    assert respostas[4].status_code == 429
    assert respostas[4].json["erro"] == "aguarde_para_tentar"
    assert respostas[4].json["segundos_restantes"] == 30

    com_pin.relogio.avancar(seconds=12)
    r = com_pin.login()  # nem o PIN certo entra durante a espera
    assert r.status_code == 429 and r.json["segundos_restantes"] == 18

    com_pin.relogio.avancar(seconds=18)
    assert com_pin.login().status_code == 201


def test_depois_do_quinto_cada_erro_pede_nova_espera(com_pin):
    _errar(com_pin, 5)
    for _ in range(3):
        com_pin.relogio.avancar(seconds=30)
        r = com_pin.login(pin="0000")
        assert r.status_code == 429 and r.json["segundos_restantes"] == 30
    com_pin.relogio.avancar(seconds=30)
    assert com_pin.login().status_code == 201


def test_acerto_zera_a_contagem(com_pin):
    _errar(com_pin, 4)
    assert com_pin.login().status_code == 201
    respostas = _errar(com_pin, 4)
    assert {r.json["erro"] for r in respostas} == {"dados_nao_conferem"}


def test_erros_somam_entre_maquinas(com_pin):
    _errar(com_pin, 3)
    r = _errar(com_pin, 2, token=com_pin.token_nb2)[-1]
    assert r.json["erro"] == "aguarde_para_tentar"


def test_professor_zera_a_contagem(com_pin):
    _errar(com_pin, 5)
    aluno_id = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    alunos = com_pin.prof("GET", "/api/professor/alunos?sala=2b").json["alunos"]
    assert next(a for a in alunos if a["id"] == aluno_id)["segundos_de_espera"] == 30
    assert com_pin.prof("POST", f"/api/professor/alunos/{aluno_id}/zerar-tentativas").status_code == 200
    assert com_pin.login().status_code == 201
    registro = com_pin.auditoria("zerar_tentativas_pin")[-1]
    assert json.loads(registro["detalhes"]) == {"tentativas_antes": 5}


def test_auditoria_tem_a_maquina_de_cada_tentativa(com_pin):
    _errar(com_pin, 2)
    _errar(com_pin, 3, token=com_pin.token_nb2)
    com_pin.login(token=com_pin.token_nb2)  # durante a espera
    erradas = com_pin.auditoria("pin_errado")
    assert [json.loads(a["detalhes"])["maquina"] for a in erradas] == ["NB-ESC-01"] * 2 + ["NB-ESC-02"] * 3
    assert [json.loads(a["detalhes"])["erros_seguidos"] for a in erradas] == [1, 2, 3, 4, 5]
    assert all(a["ator_tipo"] == "maquina" for a in erradas)
    durante = com_pin.auditoria("pin_durante_espera")
    assert len(durante) == 1 and json.loads(durante[0]["detalhes"])["maquina"] == "NB-ESC-02"
    assert all("0000" not in (a["detalhes"] or "") for a in com_pin.auditoria())


def test_documentos_falam_da_espera_e_nao_do_bloqueio():
    for arquivo in ("docs/ESPECIFICACAO.md", "CLAUDE.md"):
        texto = (RAIZ / arquivo).read_text(encoding="utf-8")
        assert "30 segundos" in texto
        assert "bloqueado por 15 minutos (o professor" not in texto
        assert "fica bloqueado por 15 minutos" not in texto


# ======================================================== 2. copiar-banco

def test_copiar_banco_para_pasta_e_arquivo(com_pin, caminho_banco, tmp_path, capsys):
    com_pin.login()
    destino = tmp_path / "backups"
    destino.mkdir()
    assert main(["--banco", str(caminho_banco), "copiar-banco", "--destino", str(destino)]) == 0
    copias = list(destino.glob("bastiao-*.sqlite3"))
    assert len(copias) == 1
    copia = sqlite3.connect(copias[0])
    assert copia.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 1
    assert copia.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    copia.close()

    arquivo = tmp_path / "um.sqlite3"
    assert main(["--banco", str(caminho_banco), "copiar-banco", "--destino", str(arquivo)]) == 0
    assert main(["--banco", str(caminho_banco), "copiar-banco", "--destino", str(arquivo)]) == 1  # não sobrescreve
    assert "nada foi sobrescrito" in capsys.readouterr().err


def test_copia_passa_na_verificacao_da_cadeia(com_pin, caminho_banco, tmp_path):
    com_pin.login()
    destino = tmp_path / "copia.sqlite3"
    main(["--banco", str(caminho_banco), "copiar-banco", "--destino", str(destino)])
    assert main(["--banco", str(destino), "verificar-cadeia", "--ancora", str(tmp_path / "nada.jsonl")]) == 0


def test_instalacao_usa_copiar_banco_e_cobre_linux_mint():
    texto = (RAIZ / "docs" / "INSTALACAO.md").read_text(encoding="utf-8")
    assert "copiar-banco" in texto
    assert ".backup(" not in texto  # a linha longa de Python saiu
    assert "Linux Mint" in texto
    assert "python3-venv" in texto and "ufw" in texto


# ===================================================== 3a. horários vindos da fila

def _login_ao_vivo(cenario, token=TOKEN_A, relogio_adiantado_min=0, maquina=None):
    """Login (sempre ao vivo). O notebook manda a hora dele: evento = envio."""
    corpo = {"nome": "Bruno Exemplo Lima", "sala": "2º B", "pin": "1234", "token_sessao": token,
             "hora_evento": hora(cenario, relogio_adiantado_min), "hora_envio": hora(cenario, relogio_adiantado_min)}
    r = cenario.nb("POST", "/api/notebook/login", corpo, token=maquina)
    assert r.status_code == 201, r.json
    return r.json["sessao_id"]


def _sinal(cenario, sessao_id, minutos_atras=0, relogio_adiantado_min=0, fila=None, **extra):
    corpo = {"hora_evento": hora(cenario, relogio_adiantado_min - minutos_atras),
             "hora_envio": hora(cenario, relogio_adiantado_min), **extra}
    if fila:
        corpo["fila"] = fila
    return cenario.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal", corpo)


def test_rota_de_login_provisorio_nao_existe_mais(com_pin):
    r = com_pin.nb("POST", "/api/notebook/login-provisorio",
                   {"nome": "Bruno Exemplo Lima", "sala": "2B", "pin": "1234", "token_sessao": TOKEN_A})
    assert r.status_code == 404
    assert com_pin.con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 0


def test_relogio_errado_e_compensado_e_marcado_para_revisao(com_pin):
    sessao_id = _login_ao_vivo(com_pin)
    com_pin.relogio.avancar(minutes=2)
    # Sinal que ficou na fila: evento de 1 min atrás, relógio do notebook 10 min adiantado.
    assert _sinal(com_pin, sessao_id, minutos_atras=1, relogio_adiantado_min=10).status_code == 200
    s = com_pin.sessao(sessao_id)
    assert s["ultimo_sinal"] == "2026-11-18T11:01:00+00:00"
    assert s["revisar_relogio"] == 1
    sinal = com_pin.con.execute("SELECT * FROM registros_sessao WHERE sessao_id = ? AND tipo = 'sinal'",
                                (sessao_id,)).fetchone()
    assert sinal["hora_notebook"].startswith("2026-11-18T08:11:00")  # hora bruta guardada (-03:00)


def test_relogio_adiantado_no_login_marca_a_sessao(com_pin):
    s = com_pin.sessao(_login_ao_vivo(com_pin, relogio_adiantado_min=12))
    assert s["entrada"] == "2026-11-18T11:00:00+00:00"  # vale a hora do servidor
    assert s["revisar_relogio"] == 1


def test_diferenca_pequena_nao_marca(com_pin):
    sessao_id = _login_ao_vivo(com_pin, relogio_adiantado_min=4)
    _sinal(com_pin, sessao_id, relogio_adiantado_min=4)
    assert com_pin.sessao(sessao_id)["revisar_relogio"] == 0


def test_hora_sem_fuso_e_recusada(com_pin):
    sessao_id = _login_ao_vivo(com_pin)
    r = com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal",
                   {"hora_evento": "2026-11-18T08:00:00", "hora_envio": "2026-11-18T08:00:00"})
    assert r.json["erro"] == "hora_invalida"


def test_evento_nunca_fica_no_futuro(com_pin):
    sessao_id = _login_ao_vivo(com_pin)
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal",
               {"hora_evento": hora(com_pin, 30), "hora_envio": hora(com_pin, 0)})
    assert com_pin.sessao(sessao_id)["ultimo_sinal"] == "2026-11-18T11:00:00+00:00"


# ============================================================ 3b. retomada

def _login_com_token(cenario, token=TOKEN_A, maquina=None):
    r = cenario.nb("POST", "/api/notebook/login", {"nome": "Bruno Exemplo Lima", "sala": "2B", "pin": "1234",
                                                   "token_sessao": token}, token=maquina)
    assert r.status_code == 201, r.json
    return r.json["sessao_id"]


def _derrubar_por_falta_de_sinal(cenario):
    cenario.relogio.avancar(minutes=5)
    regras.encerrar_sessoes_sem_sinal(cenario.con, cenario.relogio())


def test_retomar_sessao_fechada_por_falta_de_sinal(com_pin):
    sessao_id = _login_com_token(com_pin)
    _derrubar_por_falta_de_sinal(com_pin)
    assert com_pin.sessao(sessao_id)["motivo_encerramento"] == regras.MOTIVO_SEM_SINAL
    r = com_pin.nb("POST", "/api/notebook/sessoes/retomar",
                   {"token_sessao": TOKEN_A, "token_novo": TOKEN_B,
                    "hora_evento": hora(com_pin, -4), "hora_envio": hora(com_pin)})
    assert r.status_code == 201
    nova = com_pin.sessao(r.json["sessao_id"])
    assert (nova["origem"], nova["sessao_anterior_id"], nova["aluno_id"]) == (
        "retomada", sessao_id, com_pin.sessao(sessao_id)["aluno_id"])
    assert nova["entrada"] == "2026-11-18T11:01:00+00:00"
    # o token novo vale para a próxima retomada; o antigo já não serve
    assert com_pin.nb("POST", f"/api/notebook/sessoes/{nova['id']}/sinal").status_code == 200
    assert cadeia.verificar_tudo(com_pin.con) == []


def test_retomada_repetida_devolve_a_mesma_sessao(com_pin):
    _login_com_token(com_pin)
    _derrubar_por_falta_de_sinal(com_pin)
    corpo = {"token_sessao": TOKEN_A, "token_novo": TOKEN_B}
    primeira = com_pin.nb("POST", "/api/notebook/sessoes/retomar", corpo).json
    segunda = com_pin.nb("POST", "/api/notebook/sessoes/retomar", corpo).json
    assert segunda == {"sessao_id": primeira["sessao_id"], "ja_retomada": True}


def test_sessao_aberta_nao_cria_outra(com_pin):
    sessao_id = _login_com_token(com_pin)
    r = com_pin.nb("POST", "/api/notebook/sessoes/retomar", {"token_sessao": TOKEN_A, "token_novo": TOKEN_B})
    assert r.json == {"sessao_id": sessao_id, "ja_aberta": True}


def test_nao_retoma_sessao_fechada_por_login_em_outra_maquina(com_pin):
    _login_com_token(com_pin)
    _login_com_token(com_pin, token=TOKEN_B, maquina=com_pin.token_nb2)  # mesmo aluno, outro notebook
    r = com_pin.nb("POST", "/api/notebook/sessoes/retomar",
                   {"token_sessao": TOKEN_A, "token_novo": "outro-token-" + "z" * 20})
    assert r.status_code == 409 and r.json["erro"] == "retomada_recusada"


def test_token_de_outra_maquina_nao_retoma(com_pin):
    _login_com_token(com_pin)
    _derrubar_por_falta_de_sinal(com_pin)
    r = com_pin.nb("POST", "/api/notebook/sessoes/retomar", {"token_sessao": TOKEN_A, "token_novo": TOKEN_B},
                   token=com_pin.token_nb2)
    assert r.status_code == 404


def test_retomar_com_pin_errado_ao_vivo_e_recusado(com_pin):
    _login_com_token(com_pin)
    _derrubar_por_falta_de_sinal(com_pin)
    r = com_pin.nb("POST", "/api/notebook/sessoes/retomar",
                   {"token_sessao": TOKEN_A, "token_novo": TOKEN_B, "pin": "9999"})
    assert r.json["erro"] == "dados_nao_conferem"
    assert com_pin.con.execute("SELECT COUNT(*) FROM sessoes WHERE origem = 'retomada'").fetchone()[0] == 0


def _marcar_suspeita(cenario, sessao_id):
    with regras.transacao(cenario.con):
        regras._marcar_suspeita(cenario.con, sessao_id, "2026-11-18T11:00:00+00:00", "teste")


def test_retomada_de_sessao_suspeita_continua_suspeita(com_pin):
    _marcar_suspeita(com_pin, _login_com_token(com_pin))
    _derrubar_por_falta_de_sinal(com_pin)
    r = com_pin.nb("POST", "/api/notebook/sessoes/retomar", {"token_sessao": TOKEN_A, "token_novo": TOKEN_B})
    assert com_pin.sessao(r.json["sessao_id"])["motivo_suspeita"] == "retomada_de_sessao_suspeita"


def test_sinais_atrasados_da_fila_nao_derrubam_a_sessao(com_pin):
    """A varredura olha o último CONTATO, não a hora do evento."""
    sessao_id = _login_com_token(com_pin)
    com_pin.relogio.avancar(minutes=2)
    # chega um sinal que ficou na fila: evento de 10 min atrás (relógio certo)
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal",
               {"hora_evento": hora(com_pin, -10), "hora_envio": hora(com_pin)})
    com_pin.relogio.avancar(minutes=2)
    assert regras.encerrar_sessoes_sem_sinal(com_pin.con, com_pin.relogio()) == 0


# ================================================== 3c. PIN depois da tela apagada

def test_confirmar_pin_ao_vivo(com_pin):
    sessao_id = _login_com_token(com_pin)
    url = f"/api/notebook/sessoes/{sessao_id}/confirmar-pin"
    assert com_pin.nb("POST", url, {"pin": "1234"}).status_code == 200
    assert com_pin.nb("POST", url, {"pin": "9999"}).json["erro"] == "dados_nao_conferem"
    assert com_pin.aluno("Bruno Exemplo Lima", "2º B")["tentativas_erradas"] == 1


def test_confirmar_pin_e_sempre_ao_vivo_nao_existe_conferir_depois(com_pin):
    """O antigo "provisorio: true" (PIN conferido depois) é ignorado: o PIN
    errado é recusado na hora e a sessão não é marcada como suspeita."""
    sessao_id = _login_com_token(com_pin)
    r = com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/confirmar-pin",
                   {"pin": "9999", "provisorio": True, "hora_evento": hora(com_pin, -3), "hora_envio": hora(com_pin)})
    assert r.status_code == 401 and r.json["erro"] == "dados_nao_conferem"
    assert com_pin.sessao(sessao_id)["suspeita"] == 0
    assert com_pin.aluno("Bruno Exemplo Lima", "2º B")["tentativas_erradas"] == 1
    assert not com_pin.auditoria("pin_errado_provisorio")


def test_confirmar_pin_ao_vivo_em_sessao_fechada_pede_retomada(com_pin):
    sessao_id = _login_com_token(com_pin)
    _derrubar_por_falta_de_sinal(com_pin)
    r = com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/confirmar-pin", {"pin": "1234"})
    assert r.status_code == 409 and r.json["erro"] == "sessao_encerrada"


def test_marca_de_suspeita_apagada_a_mao_e_acusada(com_pin):
    sessao_id = _login_com_token(com_pin)
    _marcar_suspeita(com_pin, sessao_id)
    com_pin.con.execute("UPDATE sessoes SET suspeita = 0 WHERE id = ?", (sessao_id,))
    problemas = cadeia.verificar_sessoes_contra_cadeia(com_pin.con)
    assert problemas and "suspeita" in problemas[0]["problema"]


# ========================================================= 3d. hash do adm

def test_maquina_recebe_hash_do_adm(cenario):
    r = cenario.nb("GET", "/api/notebook/adm-hash")
    assert r.status_code == 200
    assert r.json["senha_hash"].startswith("pbkdf2_sha256$")
    assert cenario.cliente.get("/api/notebook/adm-hash").status_code == 401  # sem token, nada


def test_desbloqueio_offline_vai_para_a_auditoria(cenario):
    r = cenario.nb("POST", "/api/adm/desbloqueio-maquina-offline",
                   {"hora_evento": hora(cenario, -7), "hora_envio": hora(cenario)})
    assert r.status_code == 201
    registro = cenario.auditoria("desbloquear_maquina_offline")[-1]
    detalhes = json.loads(registro["detalhes"])
    assert registro["alvo"] == "maquina:NB-ESC-01"
    assert detalhes["horario"] == "2026-11-18T10:53:00+00:00"


# ================================================================ fila

def _fila(seq, instancia="fila-1"):
    return {"instancia": instancia, "seq": seq}


def test_item_reenviado_nao_e_aplicado_duas_vezes(com_pin):
    sessao_id = _login_ao_vivo(com_pin)
    primeira = _sinal(com_pin, sessao_id, fila=_fila(1))
    segunda = _sinal(com_pin, sessao_id, fila=_fila(1))
    assert segunda.json == {**primeira.json, "duplicado": True}
    assert com_pin.con.execute("SELECT COUNT(*) FROM registros_sessao WHERE tipo = 'sinal'").fetchone()[0] == 1


def _ocorrencias(cenario, tipo=None):
    sql, parametros = "SELECT * FROM ocorrencias", ()
    if tipo:
        sql, parametros = sql + " WHERE tipo = ?", (tipo,)
    return cenario.con.execute(sql + " ORDER BY id", parametros).fetchall()


def test_buraco_na_fila_vira_ocorrencia(com_pin):
    sessao_id = _login_ao_vivo(com_pin)
    _sinal(com_pin, sessao_id, fila=_fila(1))
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal", {"fila": _fila(2)})
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal", {"fila": _fila(5)})
    lacunas = _ocorrencias(com_pin, "fila_com_lacuna")
    assert len(lacunas) == 1
    assert json.loads(lacunas[0]["detalhes"])["faltam_de"] == 3
    assert json.loads(lacunas[0]["detalhes"])["faltam_ate"] == 4


def test_fila_trocada_vira_ocorrencia(com_pin):
    sessao_id = _login_ao_vivo(com_pin)
    _sinal(com_pin, sessao_id, fila=_fila(1))
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao_id}/sinal", {"fila": _fila(1, "fila-2")})
    assert len(_ocorrencias(com_pin, "fila_reiniciada")) == 1


# =============================================================== versão

HASH_OFICIAL = "a" * 64


def _com_versao(cenario, valor):
    return cenario.cliente.post("/api/notebook/login", json={"nome": "x", "sala": "y", "pin": "0000"},
                                headers={"Authorization": f"Bearer {cenario.token_nb1}",
                                         **({"X-Versao-Cliente": valor} if valor is not None else {})})


def test_versao_registrada_nao_gera_ocorrencia(cenario):
    regras.registrar_versao_cliente(cenario.con, cenario.relogio(), SENHA_ADM, HASH_OFICIAL, "v teste")
    _com_versao(cenario, HASH_OFICIAL)
    maquina = cenario.con.execute("SELECT * FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()
    assert maquina["versao_status"] == "ok"
    assert _ocorrencias(cenario) == []
    assert cenario.auditoria("registrar_versao_cliente")


def test_versao_desconhecida_e_ausente_deixam_a_maquina_suspeita(cenario):
    regras.registrar_versao_cliente(cenario.con, cenario.relogio(), SENHA_ADM, HASH_OFICIAL)
    _com_versao(cenario, "b" * 64)
    _com_versao(cenario, "b" * 64)  # repetir não duplica a ocorrência
    assert [o["tipo"] for o in _ocorrencias(cenario)] == ["versao_desconhecida"]
    _com_versao(cenario, None)
    assert [o["tipo"] for o in _ocorrencias(cenario)] == ["versao_desconhecida", "versao_ausente"]
    assert [m["nome"] for m in regras.maquinas_suspeitas(cenario.con)] == ["NB-ESC-01"]
    _com_versao(cenario, HASH_OFICIAL)
    assert regras.maquinas_suspeitas(cenario.con) == []


def test_comando_registrar_versao_cliente(caminho_banco, con, monkeypatch, capsys):
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": SENHA_ADM)
    assert main(["--banco", str(caminho_banco), "registrar-versao-cliente", "--pasta", str(RAIZ / "cliente")]) == 0
    from cliente.integridade import hash_da_versao
    assert hash_da_versao() in capsys.readouterr().out
    assert con.execute("SELECT hash FROM versoes_cliente").fetchone()[0] == hash_da_versao()


# =========================================================== ocorrências

def test_ocorrencia_do_cliente_com_aluno_da_sessao(com_pin):
    sessao_id = _login_com_token(com_pin)
    r = com_pin.nb("POST", "/api/notebook/ocorrencias",
                   {"tipo": "cliente_encerrado_a_forca", "sessao_id": sessao_id,
                    "detalhes": {"ultimo_batimento": "x"}, "hora_evento": hora(com_pin, -2),
                    "hora_envio": hora(com_pin)})
    assert r.status_code == 201
    ocorrencia = _ocorrencias(com_pin)[-1]
    assert ocorrencia["aluno_id"] == com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    assert ocorrencia["horario"] == "2026-11-18T10:58:00+00:00"
    assert cadeia.verificar_tudo(com_pin.con) == []


def test_tipo_de_ocorrencia_desconhecido_e_recusado(cenario):
    r = cenario.nb("POST", "/api/notebook/ocorrencias", {"tipo": "qualquer_coisa"})
    assert r.status_code == 400


def test_ocorrencia_alterada_e_acusada(cenario):
    cenario.nb("POST", "/api/notebook/ocorrencias", {"tipo": "uso_sem_sessao"})
    cenario.con.execute("UPDATE ocorrencias SET tipo = 'nada' WHERE id = 1")
    assert cadeia.verificar_tabela(cenario.con, "ocorrencias")[0]["id"] == 1


# ============================================================ carência e turnos

def test_carencia_vale_so_nos_3_minutos_depois_de_ligar(con, relogio):
    regras.marcar_inicio_do_servidor(con, relogio())
    assert regras.em_carencia(con, relogio())
    assert regras.em_carencia(con, relogio() + timedelta(minutes=2, seconds=59))
    assert not regras.em_carencia(con, relogio() + timedelta(minutes=3))
    assert not regras.em_carencia(con, relogio() - timedelta(minutes=1))  # antes de ligar não é carência


def test_turnos_padrao_e_validacao(tmp_path):
    from servidor import configuracao
    cfg = configuracao.gerar_configuracao(tmp_path / "s.json", iteracoes_pin=20_000)
    assert cfg.turnos_validos()["manha"] == ["07:00", "12:10"]
    dados = json.loads((tmp_path / "s.json").read_text())
    dados["turnos"]["tarde"] = ["13:00", "12:00"]  # fim antes do início
    (tmp_path / "s.json").write_text(json.dumps(dados))
    with pytest.raises(configuracao.ErroConfiguracao, match="tarde"):
        configuracao.carregar_configuracao(tmp_path / "s.json")
    dados["turnos"] = {"integral": ["07:00", "17:00"]}  # o TI pode trocar os turnos
    (tmp_path / "s.json").write_text(json.dumps(dados))
    assert configuracao.carregar_configuracao(tmp_path / "s.json").turnos_validos() == {"integral": ["07:00", "17:00"]}
