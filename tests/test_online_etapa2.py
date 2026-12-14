"""Arquitetura online, etapa 2: turmas, e-mail como identificador e esquema 6.

Nenhum teste abre janela."""

import json
import sqlite3

import pytest

from servidor import cadeia, regras
from servidor.banco import VERSAO_ESQUEMA, ErroBanco, conectar
from servidor.cli import main
from servidor.regras import ErroRegra
from tests.conftest import BRUNO, SENHA_ADM
from tests.test_painel import adm, app, auditoria, maquina, nav, prof  # noqa: F401 (fixtures)


def _importar(con, relogio, linhas):
    return regras.importar_alunos(con, relogio(), SENHA_ADM, texto="nome,email,turma\n" + linhas)


def _recusa(funcao, *args, **kwargs):
    with pytest.raises(ErroRegra) as e:
        funcao(*args, **kwargs)
    return e.value.codigo


# =============================================================== banco

def test_banco_antigo_e_recusado(tmp_path):
    assert VERSAO_ESQUEMA == 8
    caminho = tmp_path / "antigo.sqlite3"
    antigo = sqlite3.connect(caminho)
    antigo.execute("CREATE TABLE alunos (id INTEGER)")
    antigo.execute("PRAGMA user_version = 5")
    antigo.close()
    with pytest.raises(ErroBanco, match="versão 5"):
        conectar(caminho)


def test_banco_garante_email_unico_e_turma_existente(con):
    valores = "('X', 'x', ?, ?, '2026-11-23T00:00:00+00:00')"
    sql = f"INSERT INTO alunos (nome, nome_chave, email, turma_id, criado_em) VALUES {valores}"
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(sql, (BRUNO, 1))
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(sql, ("novo@escola.example", 999))


# =============================================================== login

def test_login_certo_devolve_nome_e_turma_do_cadastro(com_pin):
    r = com_pin.login()
    assert r.status_code == 201
    assert (r.json["nome"], r.json["turma"]) == ("Bruno Exemplo Lima", "2º B")


@pytest.mark.parametrize("dados", [
    {"email": "ninguem@escola.example"},           # e-mail desconhecido
    {"turma": "9º Z"},                             # turma não cadastrada
    {"turma": "3º A"},                             # cadastrados os dois, mas não um no outro
    {"turma": None}, {"email": None}, {"turma": ""}, {"turma": ["2º B"]}, {"email": {"a": 1}},
])
def test_quem_nao_esta_cadastrado_nao_passa(com_pin, dados):
    r = com_pin.login(**dados)
    assert r.status_code == 403 and r.json["erro"] == "acesso_nao_autorizado"
    assert com_pin.con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 0
    assert len(regras.acessos_nao_autorizados(com_pin.con)) == 1


def test_login_so_com_nome_e_sala_nao_existe_mais(com_pin):
    r = com_pin.nb("POST", "/api/notebook/login", {"nome": "Bruno Exemplo Lima", "sala": "2º B", "pin": "1234"})
    assert r.status_code == 403


def test_mesmo_nome_em_dois_emails_sao_pessoas_diferentes(cenario):
    cenario.liberar("2º B")
    cenario.liberar("3º A")
    assert cenario.cadastrar("ana.ficticia@escola.example", "2º B", "1111").status_code == 201
    assert cenario.cadastrar("ana.ficticia.2@escola.example", "3º A", "2222").status_code == 201
    assert cenario.login("ana.ficticia@escola.example", "2º B", "2222").json["erro"] == "dados_nao_conferem"
    assert cenario.login("ana.ficticia.2@escola.example", "3º A", "2222").status_code == 201


def test_pin_continua_com_espera_de_30_s(com_pin):
    for _ in range(4):
        assert com_pin.login(pin="0000").json["erro"] == "dados_nao_conferem"
    assert com_pin.login(pin="0000").json["segundos_restantes"] == 30
    assert com_pin.login().json["erro"] == "aguarde_para_tentar"
    com_pin.relogio.avancar(seconds=30)
    assert com_pin.login().status_code == 201


def test_liberacao_de_pin_e_por_turma(cenario):
    cenario.liberar("3º A")
    assert cenario.cadastrar().json["erro"] == "cadastro_nao_liberado"
    assert cenario.cadastrar(turma="3º A").json["erro"] == "acesso_nao_autorizado"  # Bruno é do 2º B


# ------------------------------------------------- lista para o notebook

def test_lista_de_turmas_so_com_token_e_sem_dado_de_aluno(cenario):
    r = cenario.nb("GET", "/api/notebook/turmas")
    assert r.json["turmas"] == ["2º B", "3º A"] and set(r.json) == {"turmas", "vigia", "bloqueio_desligado",
                                                                                "ordem_login", "senha_mestra"}
    assert cenario.cliente.get("/api/notebook/turmas").status_code == 401
    assert cenario.prof("GET", "/api/notebook/turmas").status_code == 401  # token de professor não serve


# ------------------------------------------------------ registro do login

def test_log_tem_email_turma_e_numero_da_maquina_na_cadeia(com_pin):
    sessao_id = com_pin.login(token=com_pin.token_nb2).json["sessao_id"]
    entrada = com_pin.con.execute("SELECT * FROM registros_sessao WHERE sessao_id = ? AND tipo = 'entrada'",
                                  (sessao_id,)).fetchone()
    detalhe = json.loads(entrada["detalhe"])
    assert (detalhe["email"], detalhe["turma"], detalhe["numero_da_maquina"]) == (BRUNO, "2º B", "02")
    assert entrada["horario"] == "2026-11-18T11:00:00+00:00"


def test_mudar_de_turma_nao_reescreve_o_historico(com_pin):
    con, agora = com_pin.con, com_pin.relogio()
    antiga = com_pin.login().json["sessao_id"]
    com_pin.nb("POST", f"/api/notebook/sessoes/{antiga}/encerramento")
    aluno_id = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    regras.alterar_aluno(con, agora, SENHA_ADM, aluno_id, "Bruno Exemplo Lima", "bruno.novo@escola.example", "3º A")
    assert (com_pin.sessao(antiga)["email"], com_pin.sessao(antiga)["turma"]) == (BRUNO, "2º B")
    assert com_pin.login().status_code == 403  # e-mail e turma antigos não entram mais
    nova = com_pin.login("bruno.novo@escola.example", "3º A").json["sessao_id"]  # o PIN ficou
    assert com_pin.sessao(nova)["turma"] == "3º A"
    assert cadeia.verificar_tudo(con) == []


def test_retomada_mantem_email_e_turma_da_sessao(com_pin):
    token = "token-de-sessao-" + "a" * 20
    r = com_pin.nb("POST", "/api/notebook/login", {"email": BRUNO, "turma": "2º B", "pin": "1234",
                                                   "token_sessao": token})
    com_pin.relogio.avancar(minutes=10)
    regras.encerrar_sessoes_sem_sinal(com_pin.con, com_pin.relogio())
    aluno_id = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    regras.alterar_aluno(com_pin.con, com_pin.relogio(), SENHA_ADM, aluno_id, "Bruno Exemplo Lima", BRUNO, "3º A")
    nova = com_pin.nb("POST", "/api/notebook/sessoes/retomar", {"token_sessao": token, "token_novo": "b" * 30})
    assert nova.json["sessao_id"] != r.json["sessao_id"]
    assert com_pin.sessao(nova.json["sessao_id"])["turma"] == "2º B"
    assert cadeia.verificar_tudo(com_pin.con) == []


@pytest.mark.parametrize("campo", ["email", "turma"])
def test_mexer_no_email_ou_turma_da_sessao_e_acusado(com_pin, campo):
    sessao_id = com_pin.login().json["sessao_id"]
    com_pin.con.execute(f"UPDATE sessoes SET {campo} = 'outro' WHERE id = ?", (sessao_id,))
    problemas = cadeia.verificar_tudo(com_pin.con)
    assert [p["problema"] for p in problemas] == ["e-mail ou turma diferem da cadeia"]


def test_detalhe_corrompido_na_cadeia_e_acusado_sem_quebrar_a_verificacao(com_pin):
    sessao_id = com_pin.login().json["sessao_id"]
    com_pin.con.execute("UPDATE registros_sessao SET detalhe = '{quebrado' WHERE sessao_id = ?", (sessao_id,))
    assert any("conteúdo alterado" in p["problema"] for p in cadeia.verificar_tudo(com_pin.con))


# ============================================================= cadastro

def test_turma_criar_repetir_e_excluir(con, relogio):
    turma_id = regras.criar_turma(con, relogio(), SENHA_ADM, "  1º   DS ")
    assert regras.buscar_turma(con, "1ds")["nome"] == "1º DS"
    assert _recusa(regras.criar_turma, con, relogio(), SENHA_ADM, "1-DS") == "turma_ja_existe"
    for ruim in ("", "  ", "º", None, "x" * 41):
        assert _recusa(regras.criar_turma, con, relogio(), SENHA_ADM, ruim) == "turma_invalida"
    regras.excluir_turma(con, relogio(), SENHA_ADM, turma_id)
    assert regras.buscar_turma(con, "1ds") is None
    assert _recusa(regras.excluir_turma, con, relogio(), SENHA_ADM, turma_id) == "turma_nao_encontrada"
    cheia = regras.buscar_turma(con, "2B")["id"]
    assert _recusa(regras.excluir_turma, con, relogio(), SENHA_ADM, cheia) == "turma_com_alunos"
    assert _recusa(regras.criar_turma, con, relogio(), "senha-errada-xx", "4º DS") == "senha_adm_incorreta"
    assert [a["acao"] for a in auditoria(con, "criar_turma")][-1:] and auditoria(con, "excluir_turma")


def test_aluno_criar_e_alterar(con, relogio):
    criar = lambda *a: regras.criar_aluno(con, relogio(), SENHA_ADM, *a)  # noqa: E731
    aluno_id = criar(" Lia  Nova ", " Lia.Nova@Escola.example", "2b")
    aluno = regras._aluno(con, aluno_id)
    assert (aluno["nome"], aluno["email"], aluno["turma"]) == ("Lia Nova", "lia.nova@escola.example", "2º B")
    assert _recusa(criar, "Outra", "LIA.NOVA@escola.example", "3A") == "email_ja_cadastrado"
    assert _recusa(criar, "Outra", "outra@escola.example", "9Z") == "turma_nao_encontrada"
    assert _recusa(criar, "", "outra@escola.example", "3A") == "dados_incompletos"
    for ruim in ("", "sem-arroba", "a@b", "á@escola.example", "a b@escola.example", "a@escola.example\n;x",
                 "x" * 250 + "@escola.example", None):
        assert _recusa(criar, "Outra", ruim, "3A") == "email_invalido", ruim
    alterar = lambda *a: regras.alterar_aluno(con, relogio(), SENHA_ADM, aluno_id, *a)  # noqa: E731
    assert _recusa(alterar, "Lia Nova", BRUNO, "2B") == "email_ja_cadastrado"
    alterar("Lia Nova", "lia.nova@escola.example", "3A")
    assert json.loads(auditoria(con, "alterar_aluno")[-1]["detalhes"]) == {
        "turma": {"antes": "2º B", "depois": "3º A"}}
    antes = len(auditoria(con, "alterar_aluno"))
    alterar("Lia Nova", "lia.nova@escola.example", "3A")  # nada mudou: nada a registrar
    assert len(auditoria(con, "alterar_aluno")) == antes


def test_importacao_cria_a_turma_que_falta(con, relogio):
    r = _importar(con, relogio, "A Um,a1@escola.example,1º DS\nA Dois,a2@escola.example,1-ds\n")
    assert (r["adicionados"], r["turmas_criadas"]) == (2, ["1º DS"])
    assert len([t for t in regras.listar_turmas(con) if t["chave"] == "1ds"]) == 1


def test_importacao_nao_muda_a_turma_de_quem_ja_existe_mas_avisa(con, relogio):
    texto = f"Bruno Exemplo Lima,{BRUNO},3º A\n"
    esperado = [{"nome": "Bruno Exemplo Lima", "email": BRUNO, "turma_atual": "2º B", "turma_arquivo": "3º A"}]
    assert regras.previa_importacao(con, "nome,email,turma\n" + texto)["turma_diferente"] == esperado
    r = _importar(con, relogio, texto)
    assert (r["adicionados"], r["ja_existiam"], r["turma_diferente"]) == (0, 1, esperado)


@pytest.mark.parametrize("linhas,codigo", [
    ("A,a@escola.example,\n", "csv_linha_incompleta"),
    ("A,,1º DS\n", "csv_linha_incompleta"),
    ("A,nao-e-email,1º DS\n", "csv_email_invalido"),
    ("A,a@escola.example,1º DS\nB,A@escola.example,1º DS\n", "csv_email_repetido"),
    ("A,a@escola.example,1º DS\nA,a@escola.example,2º DS\n", "csv_email_repetido"),
    ("A,a@escola.example," + "x" * 41 + "\n", "csv_turma_invalida"),
])
def test_csv_com_problema_nao_importa_nada(con, relogio, linhas, codigo):
    antes = con.execute("SELECT (SELECT COUNT(*) FROM alunos), (SELECT COUNT(*) FROM turmas)").fetchone()
    assert _recusa(_importar, con, relogio, linhas) == codigo
    assert tuple(con.execute("SELECT (SELECT COUNT(*) FROM alunos), (SELECT COUNT(*) FROM turmas)"
                             ).fetchone()) == tuple(antes)


def test_linha_igual_repetida_no_csv_conta_uma_vez(con, relogio):
    assert _importar(con, relogio, "A,a@escola.example,1º DS\na,A@escola.example,1ds\n")["adicionados"] == 1


def test_comando_de_importar_avisa_turma_diferente_e_criada(caminho_banco, con, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": SENHA_ADM)
    lista = tmp_path / "l.csv"
    lista.write_text(f"nome,email,turma\nBruno,{BRUNO},4º DS\nNova,nova@escola.example,4º DS\n", encoding="utf-8")
    assert main(["--banco", str(caminho_banco), "importar-alunos", str(lista)]) == 0
    saida = capsys.readouterr().out
    assert "Turmas criadas: 4º DS" in saida and "está em 2º B; no arquivo, 4º DS" in saida


# =============================================================== painel

def test_painel_do_adm_cria_turma_e_aluno_e_edita(adm, con):  # noqa: F811
    adm.abrir("/painel/turmas")
    assert "Turma 1º DS" in adm.enviar("/painel/turmas", {"nome": "1º DS"}).get_data(as_text=True)
    turma_id = regras.buscar_turma(con, "1º DS")["id"]
    assert "<option selected>1º DS</option>" in adm.texto(f"/painel/alunos/novo?turma={turma_id}")
    dados = {"nome": "Lia Nova", "email": "lia@escola.example", "turma": "1º DS"}
    texto = adm.enviar("/painel/alunos/novo", dados).get_data(as_text=True)
    assert "Aluno cadastrado." in texto and "lia@escola.example" in texto
    texto = adm.enviar("/painel/alunos/novo", {**dados, "nome": "Outra"}).get_data(as_text=True)
    assert "já é de outro aluno" in texto and 'value="Outra"' in texto  # mantém o digitado
    aluno_id = con.execute("SELECT id FROM alunos WHERE email = 'lia@escola.example'").fetchone()["id"]
    assert 'value="lia@escola.example"' in adm.texto(f"/painel/alunos/{aluno_id}/editar")
    texto = adm.enviar(f"/painel/alunos/{aluno_id}/editar", {**dados, "turma": "2º B"}).get_data(as_text=True)
    assert "Cadastro atualizado." in texto and "Turma 2º B" in texto
    adm.enviar(f"/painel/turmas/{turma_id}/excluir")
    assert regras.buscar_turma(con, "1º DS") is None
    assert cadeia.verificar_tudo(con) == []


def test_professor_nao_gerencia_turmas_nem_alunos(prof, con):  # noqa: F811
    prof.abrir("/painel/turmas?turma=1")
    antes = len(regras.listar_turmas(con))
    for url in ("/painel/turmas", "/painel/turmas/1/excluir", "/painel/alunos/novo", "/painel/alunos/1/editar"):
        assert prof.enviar(url, {"nome": "X", "email": "x@escola.example", "turma": "2º B"}).status_code == 403, url
    for url in ("/painel/alunos/novo", "/painel/alunos/1/editar"):
        assert prof.cliente.get(url).status_code == 403
    assert len(regras.listar_turmas(con)) == antes
    texto = prof.texto("/painel/turmas?turma=1")
    assert "Nova turma" not in texto and "/editar" not in texto and "Liberar cadastro de PIN" in texto


@pytest.mark.parametrize("turma", ["999", "abc", "", "-1", "1 OR 1=1"])
def test_turma_inexistente_no_endereco_nao_quebra(prof, turma):  # noqa: F811
    assert prof.cliente.get("/painel/turmas", query_string={"turma": turma}).status_code == 200
    prof.abrir("/painel/turmas")
    assert "Turma não encontrada" in prof.enviar("/painel/turmas/liberar", {"turma": turma}).get_data(as_text=True)


def test_rotas_novas_exigem_csrf(adm, con):  # noqa: F811
    for url in ("/painel/turmas", "/painel/turmas/1/excluir", "/painel/alunos/novo", "/painel/alunos/1/editar"):
        assert adm.enviar(url, {"nome": "X"}, csrf=False).status_code == 400, url


def test_nome_de_turma_e_de_aluno_sao_escapados(adm, con, relogio):  # noqa: F811
    regras.criar_turma(con, relogio(), SENHA_ADM, "<b>T</b>")
    regras.criar_aluno(con, relogio(), SENHA_ADM, "<script>x</script>", "x@escola.example", "<b>T</b>")
    turma_id = regras.buscar_turma(con, "<b>T</b>")["id"]
    for url in (f"/painel/turmas?turma={turma_id}", "/painel/sessoes", f"/painel/alunos/novo?turma={turma_id}"):
        texto = adm.texto(url)
        assert "<b>T</b>" not in texto and "<script>" not in texto, url


def test_trocar_senha_no_painel_tambem_tem_limite(con, caminho_banco, relogio, cfg):
    import dataclasses
    from servidor.api import criar_app
    from servidor.limites import Limite
    from tests.conftest import SENHA_PROF
    from tests.test_painel import Navegador
    cfg = dataclasses.replace(cfg, limites={"painel_ip": Limite(3, 60)})
    navegador = Navegador(criar_app(caminho_banco, cfg, relogio=relogio))
    navegador.entrar("prof.maria", SENHA_PROF)
    navegador.abrir("/painel/trocar-senha")
    dados = {"atual": "errada", "nova": "senha-nova-10", "confirmacao": "senha-nova-10"}
    for _ in range(2):
        assert "não confere" in navegador.enviar("/painel/trocar-senha", dados).get_data(as_text=True)
    texto = navegador.enviar("/painel/trocar-senha", {**dados, "atual": SENHA_PROF}).get_data(as_text=True)
    assert "Muitas tentativas" in texto and "Senha trocada" not in texto


def test_api_do_professor_usa_turma(com_pin):
    alunos = com_pin.prof("GET", "/api/professor/alunos?turma=2b").json["alunos"]
    assert {a["turma"] for a in alunos} == {"2º B"} and BRUNO in {a["email"] for a in alunos}
    assert all("pin_hash" not in a for a in alunos)
    assert com_pin.prof("POST", "/api/professor/liberacoes", {"turma": "9Z"}).json["erro"] == "turma_nao_encontrada"


def test_rota_da_maquina_devolve_so_nome_e_numero(cenario):
    assert cenario.nb("GET", "/api/notebook/maquina", token=cenario.token_nb2).json == {"nome": "NB-ESC-02",
                                                                                        "numero": "02"}
    assert cenario.nb("GET", "/api/notebook/maquina").json["numero"] is None
    assert cenario.cliente.get("/api/notebook/maquina").status_code == 401
