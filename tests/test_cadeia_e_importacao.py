"""Cadeia de hash, comando de verificação e importação de alunos."""

import pytest

from servidor import cadeia, regras
from servidor.cli import main
from servidor.regras import ErroRegra
from tests.conftest import CSV_EXEMPLO, SENHA_ADM


@pytest.fixture
def com_historico(com_pin):
    """Algumas sessões, sinais e eventos, para mexer na cadeia."""
    sessao = com_pin.login().json["sessao_id"]
    for _ in range(3):
        com_pin.relogio.avancar(seconds=60)
        com_pin.nb("POST", f"/api/notebook/sessoes/{sessao}/sinal")
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao}/encerramento")
    com_pin.login()
    regras.registrar_evento(com_pin.con, com_pin.relogio(), 1, 4624, "2026-11-18T08:00:00-03:00")
    regras.registrar_evento(com_pin.con, com_pin.relogio(), 1, 4634)
    assert cadeia.verificar_tudo(com_pin.con) == []
    return com_pin


def test_cadeia_integra_nao_acusa_nada(com_historico):
    assert cadeia.verificar_tudo(com_historico.con) == []


def test_cada_registro_aponta_para_o_anterior(com_historico):
    linhas = com_historico.con.execute("SELECT hash_anterior, hash FROM registros_sessao ORDER BY id").fetchall()
    assert linhas[0]["hash_anterior"] == cadeia.HASH_INICIAL
    for anterior, atual in zip(linhas, linhas[1:]):
        assert atual["hash_anterior"] == anterior["hash"]


@pytest.mark.parametrize("tabela,sql", [
    ("registros_sessao", "UPDATE registros_sessao SET horario = '2026-11-18T10:00:00+00:00' WHERE id = 3"),
    ("auditoria", "UPDATE auditoria SET ator_id = 99 WHERE id = 3"),
    ("eventos", "UPDATE eventos SET codigo = 6006 WHERE id = 1"),
])
def test_aceite_registro_alterado_a_mao_e_acusado(com_historico, tabela, sql):
    com_historico.con.execute(sql)
    problemas = cadeia.verificar_tudo(com_historico.con)
    alvo = [p for p in problemas if p["tabela"] == tabela]
    assert alvo[0]["id"] == int(sql.rsplit("=", 1)[1])
    assert "alterado" in alvo[0]["problema"]


def test_alterar_e_recalcular_o_hash_quebra_no_seguinte(com_historico):
    con = com_historico.con
    linha = dict(con.execute("SELECT * FROM auditoria WHERE id = 2").fetchone())
    linha["acao"] = "outra_coisa"
    novo = cadeia.calcular_hash("auditoria", 2, linha["hash_anterior"], linha)
    con.execute("UPDATE auditoria SET acao = 'outra_coisa', hash = ? WHERE id = 2", (novo,))
    problemas = cadeia.verificar_tabela(con, "auditoria")
    assert [p["id"] for p in problemas] == [3]


def test_apagar_registro_do_meio_e_acusado(com_historico):
    com_historico.con.execute("DELETE FROM registros_sessao WHERE id = 2")
    problemas = cadeia.verificar_tabela(com_historico.con, "registros_sessao")
    assert problemas and problemas[0]["id"] == 3


def test_apagar_o_ultimo_registro_e_acusado(com_historico):
    ultimo = com_historico.con.execute("SELECT MAX(id) FROM auditoria").fetchone()[0]
    com_historico.con.execute("DELETE FROM auditoria WHERE id = ?", (ultimo,))
    problemas = cadeia.verificar_tabela(com_historico.con, "auditoria")
    assert problemas and "fim da cadeia" in problemas[0]["problema"]


def test_alterar_a_tabela_de_sessoes_e_acusado(com_historico):
    com_historico.con.execute("UPDATE sessoes SET saida = '2026-11-18T09:00:00+00:00' WHERE id = 1")
    com_historico.con.execute("UPDATE sessoes SET aluno_id = 1 WHERE id = 2")
    problemas = cadeia.verificar_tudo(com_historico.con)
    assert [(p["tabela"], p["id"]) for p in problemas] == [("sessoes", 1), ("sessoes", 2)]


def test_comando_verificar_cadeia(com_historico, caminho_banco, capsys):
    assert main(["--banco", str(caminho_banco), "verificar-cadeia"]) == 0
    assert "íntegra" in capsys.readouterr().out

    com_historico.con.execute("UPDATE registros_sessao SET tipo = 'sinal' WHERE id = 1")
    assert main(["--banco", str(caminho_banco), "verificar-cadeia"]) == 2
    saida = capsys.readouterr().out
    assert "registros_sessao #1" in saida


# ------------------------------------------------------------------ importação

def test_importa_csv_de_exemplo(con):
    total = con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0]
    assert total == 10


def test_reimportar_so_adiciona_novos_e_preserva_pin(com_pin, tmp_path):
    antes = com_pin.aluno("Bruno Exemplo Lima", "2º B")
    novo = tmp_path / "lista.csv"
    novo.write_text("nome;email;turma\nBruno Exemplo Lima;bruno.lima@escola.example;2º B\n"
                    "João Novo Aluno;joao.novo@escola.example;2º B\n", encoding="utf-8")
    r = regras.importar_alunos(com_pin.con, com_pin.relogio(), SENHA_ADM, novo)
    assert (r["adicionados"], r["ja_existiam"]) == (1, 1)
    depois = com_pin.aluno("Bruno Exemplo Lima", "2º B")
    assert dict(depois) == dict(antes)
    # quem não estava no CSV novo continua lá
    assert com_pin.aluno("Ana Paula Ficticia", "2º B") is not None


def test_importacao_avisa_possiveis_duplicados_sem_alterar(con, relogio, tmp_path):
    arquivo = tmp_path / "lista.csv"
    arquivo.write_text("nome,email,turma\nFábio Simulado Reis,fabio.2@escola.example,2º B\n", encoding="utf-8")
    r = regras.importar_alunos(con, relogio(), SENHA_ADM, arquivo)
    nomes = {g["nome"] for g in r["possiveis_duplicados"]}
    # "Ana Paula Ficticia" tem dois e-mails (CSV de exemplo);
    # "Fábio" com acento e "Fabio" sem acento, com e-mails diferentes.
    assert any("Ana Paula" in n for n in nomes)
    assert any(n.lower().startswith("f") for n in nomes)
    assert con.execute("SELECT COUNT(*) FROM alunos WHERE nome LIKE 'Ana Paula%'").fetchone()[0] == 2


def test_csv_com_linha_incompleta_nao_importa_nada(con, relogio, tmp_path):
    arquivo = tmp_path / "ruim.csv"
    arquivo.write_text("nome,email,turma\nAluno Bom,bom@escola.example,1º A\nSem Turma,sem@escola.example,\n", encoding="utf-8")
    with pytest.raises(ErroRegra) as e:
        regras.importar_alunos(con, relogio(), SENHA_ADM, arquivo)
    assert "Linha 3" in e.value.mensagem
    assert con.execute("SELECT COUNT(*) FROM alunos WHERE email = 'bom@escola.example'").fetchone()[0] == 0
    assert regras.buscar_turma(con, "1º A") is None  # nem a turma nova foi criada


def test_csv_sem_colunas_certas_e_recusado(con, relogio, tmp_path):
    arquivo = tmp_path / "ruim.csv"
    arquivo.write_text("nome,sala\nX,Y\n", encoding="utf-8")
    with pytest.raises(ErroRegra) as e:
        regras.importar_alunos(con, relogio(), SENHA_ADM, arquivo)
    assert e.value.codigo == "csv_sem_colunas"


def test_importar_exige_senha_do_adm(con, relogio):
    with pytest.raises(ErroRegra):
        regras.importar_alunos(con, relogio(), "senha-errada-xx", CSV_EXEMPLO)


def test_espacos_extras_no_csv_sao_limpos(con, relogio, tmp_path):
    arquivo = tmp_path / "espacos.csv"
    arquivo.write_text("Nome , E-mail, Turma\n  Lia   Teste  , Lia@Escola.example ,  1º C \n", encoding="utf-8")
    regras.importar_alunos(con, relogio(), SENHA_ADM, arquivo)
    assert con.execute(regras.SQL_ALUNO + " WHERE a.nome = 'Lia Teste' AND a.email = 'lia@escola.example' "
                       "AND t.nome = '1º C'").fetchone()


def test_comandos_de_terminal_pedem_senha_do_adm(caminho_banco, monkeypatch, capsys):
    senhas = iter([SENHA_ADM, SENHA_ADM])
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _texto="": next(senhas))
    assert main(["--banco", str(caminho_banco), "criar-adm"]) == 0

    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _texto="": SENHA_ADM)
    assert main(["--banco", str(caminho_banco), "registrar-maquina", "--nome", "NB-ESC-09"]) == 0
    saida = capsys.readouterr().out
    assert "Token" in saida

    assert main(["--banco", str(caminho_banco), "importar-alunos", str(CSV_EXEMPLO)]) == 0
    assert "possíveis duplicados" in capsys.readouterr().out

    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _texto="": "senha-errada-xx")
    assert main(["--banco", str(caminho_banco), "alterar-numero-fisico",
                 "--maquina", "NB-ESC-09", "--numero", "9"]) == 1
