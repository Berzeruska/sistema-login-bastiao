"""Ajustes finais do módulo 1: bloqueio temporário do aluno, âncora com
caminho absoluto, reemitir-token, bloqueio genérico do professor e o guia
de instalação."""

import json
import os
from pathlib import Path

import pytest

from servidor import configuracao, regras
from servidor.cli import main
from servidor.regras import ErroRegra
from tests.conftest import SENHA_ADM, SENHA_PROF

RAIZ = Path(__file__).resolve().parent.parent


# ------------------------------------------- 1. bloqueio temporário do aluno

def _errar(cenario, vezes, token=None):
    return [cenario.login(pin="0000", token=token) for _ in range(vezes)]


def test_aluno_fica_bloqueado_por_15_minutos(com_pin):
    respostas = _errar(com_pin, 5)
    assert respostas[-1].status_code == 403
    assert respostas[-1].json["erro"] == "aluno_bloqueado"
    assert "15 min" in respostas[-1].json["mensagem"]

    com_pin.relogio.avancar(minutes=14, seconds=59)
    assert com_pin.login().json["erro"] == "aluno_bloqueado"
    com_pin.relogio.avancar(seconds=1)
    assert com_pin.login().status_code == 201


def test_bloqueio_do_aluno_nunca_e_permanente(com_pin):
    for _ in range(3):
        _errar(com_pin, 5)
        assert com_pin.login().json["erro"] == "aluno_bloqueado"
        com_pin.relogio.avancar(minutes=15)
    assert com_pin.login().status_code == 201


def test_depois_do_bloqueio_a_contagem_recomeca(com_pin):
    _errar(com_pin, 5)
    com_pin.relogio.avancar(minutes=15)
    respostas = _errar(com_pin, 4)
    assert {r.json["erro"] for r in respostas} == {"dados_nao_conferem"}  # ainda não bloqueou
    assert com_pin.login().status_code == 201


def test_professor_libera_o_aluno_antes_dos_15_minutos(com_pin):
    _errar(com_pin, 5)
    com_pin.relogio.avancar(minutes=2)
    aluno_id = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    r = com_pin.prof("POST", f"/api/professor/alunos/{aluno_id}/desbloqueio")
    assert r.status_code == 200
    registro = com_pin.auditoria("desbloquear_aluno")[-1]
    assert json.loads(registro["detalhes"]) == {"estava_bloqueado": True}
    assert com_pin.login().status_code == 201


def test_professor_ve_quem_esta_bloqueado(com_pin):
    _errar(com_pin, 5)
    alunos = com_pin.prof("GET", "/api/professor/alunos?sala=2b").json["alunos"]
    bruno = next(a for a in alunos if a["nome"] == "Bruno Exemplo Lima")
    assert bruno["bloqueado"] is True
    assert bruno["bloqueado_ate"] == "2026-11-18T11:15:00+00:00"
    com_pin.relogio.avancar(minutes=15)
    alunos = com_pin.prof("GET", "/api/professor/alunos?sala=2b").json["alunos"]
    assert next(a for a in alunos if a["nome"] == "Bruno Exemplo Lima")["bloqueado"] is False


def test_cada_pin_errado_vai_para_a_auditoria_com_a_maquina(com_pin):
    _errar(com_pin, 2)
    _errar(com_pin, 3, token=com_pin.token_nb2)
    com_pin.login(token=com_pin.token_nb2)  # tentativa durante o bloqueio

    erradas = com_pin.auditoria("pin_errado")
    assert len(erradas) == 5
    assert [json.loads(a["detalhes"])["maquina"] for a in erradas] == ["NB-ESC-01"] * 2 + ["NB-ESC-02"] * 3
    assert [json.loads(a["detalhes"])["erros_seguidos"] for a in erradas] == [1, 2, 3, 4, 5]
    assert all(a["ator_tipo"] == "maquina" for a in erradas)
    assert "Bruno Exemplo Lima" in erradas[0]["alvo"] and "NB-ESC-01" in erradas[0]["alvo"]
    assert json.loads(erradas[-1]["detalhes"])["bloqueado_ate"] == "2026-11-18T11:15:00+00:00"

    durante = com_pin.auditoria("pin_durante_bloqueio")
    assert len(durante) == 1 and json.loads(durante[0]["detalhes"])["maquina"] == "NB-ESC-02"
    # o PIN digitado nunca vai para a auditoria
    assert all("0000" not in (a["detalhes"] or "") for a in com_pin.auditoria())


def test_auditoria_das_tentativas_entra_na_cadeia(com_pin):
    from servidor import cadeia
    _errar(com_pin, 3)
    assert cadeia.verificar_tudo(com_pin.con) == []
    ultimo = com_pin.auditoria("pin_errado")[-1]["id"]
    com_pin.con.execute("UPDATE auditoria SET alvo = 'apagando o rastro' WHERE id = ?", (ultimo,))
    assert cadeia.verificar_tabela(com_pin.con, "auditoria")[0]["id"] == ultimo


def test_documentos_dizem_que_o_bloqueio_do_aluno_e_temporario():
    for arquivo in ("docs/ESPECIFICACAO.md", "CLAUDE.md"):
        texto = (RAIZ / arquivo).read_text(encoding="utf-8")
        assert "bloqueado até o professor liberar" not in texto
        assert "bloqueado até um professor liberar" not in texto
        assert "15 minutos" in texto


# ------------------------------------------------- 2. âncora em caminho absoluto

def test_instalar_grava_ancora_absoluta(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = configuracao.gerar_configuracao(tmp_path / "config" / "servidor.json", iteracoes_pin=20_000)
    assert Path(cfg.arquivo_ancora).is_absolute()
    assert cfg.arquivo_ancora == str(tmp_path.resolve() / "ancoras" / "ancoras.jsonl")


def test_instalar_aceita_outro_caminho_de_ancora(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    caminho = tmp_path / "servidor.json"
    assert main(["--banco", "b.sqlite3", "--config", str(caminho), "instalar",
                 "--iteracoes-pin", "20000", "--arquivo-ancora", "outra/pasta/a.jsonl"]) == 0
    dados = json.loads(caminho.read_text())
    assert dados["arquivo_ancora"] == str(tmp_path.resolve() / "outra" / "pasta" / "a.jsonl")


def test_configuracao_com_ancora_relativa_e_recusada(tmp_path):
    caminho = tmp_path / "servidor.json"
    configuracao.gerar_configuracao(caminho, iteracoes_pin=20_000)
    dados = json.loads(caminho.read_text())
    dados["arquivo_ancora"] = "ancoras/ancoras.jsonl"
    caminho.write_text(json.dumps(dados))
    with pytest.raises(configuracao.ErroConfiguracao, match="absoluto"):
        configuracao.carregar_configuracao(caminho)


def test_ancora_vai_para_o_mesmo_lugar_de_qualquer_pasta(com_pin, caminho_banco, tmp_path, monkeypatch):
    config = tmp_path / "servidor.json"
    ancora = tmp_path / "fixo" / "ancoras.jsonl"
    configuracao.gerar_configuracao(config, iteracoes_pin=20_000, arquivo_ancora=ancora)
    outra_pasta = tmp_path / "outra"
    outra_pasta.mkdir()
    monkeypatch.chdir(outra_pasta)  # como o agendador de tarefas, que roda em outra pasta
    assert main(["--banco", str(caminho_banco), "--config", str(config), "gravar-ancora"]) == 0
    assert ancora.exists()
    assert not (outra_pasta / "ancoras").exists()
    assert main(["--banco", str(caminho_banco), "--config", str(config), "verificar-cadeia"]) == 0


# ------------------------------------------------------------ 3. reemitir-token

def test_reemitir_token_de_maquina_revogada(cenario):
    regras.revogar_maquina(cenario.con, cenario.relogio(), SENHA_ADM, "NB-ESC-01")
    novo = regras.reemitir_token(cenario.con, cenario.relogio(), SENHA_ADM, "NB-ESC-01")
    assert novo != cenario.token_nb1
    # o token antigo continua recusado; o novo funciona
    assert cenario.nb("POST", "/api/notebook/login", {"nome": "x", "sala": "y", "pin": "0000"}).status_code == 401
    r = cenario.nb("POST", "/api/notebook/login", {"nome": "x", "sala": "y", "pin": "0000"}, token=novo)
    assert r.json["erro"] == "dados_nao_conferem"  # passou do token; recusou só os dados
    registro = cenario.auditoria("reemitir_token")[-1]
    assert registro["alvo"] == "maquina:NB-ESC-01"
    assert json.loads(registro["detalhes"])["revogada_em"] == "2026-11-18T11:00:00+00:00"


def test_reemitir_exige_maquina_revogada_e_senha_do_adm(cenario):
    with pytest.raises(ErroRegra) as e:
        regras.reemitir_token(cenario.con, cenario.relogio(), SENHA_ADM, "NB-ESC-01")
    assert e.value.codigo == "maquina_nao_revogada"
    regras.revogar_maquina(cenario.con, cenario.relogio(), SENHA_ADM, "NB-ESC-01")
    with pytest.raises(ErroRegra) as e:
        regras.reemitir_token(cenario.con, cenario.relogio(), "senha-errada-xx", "NB-ESC-01")
    assert e.value.codigo == "senha_adm_incorreta"
    assert cenario.auditoria("reemitir_token") == []


def test_comando_reemitir_token(caminho_banco, con, monkeypatch, capsys):
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": SENHA_ADM)
    base = ["--banco", str(caminho_banco)]
    assert main(base + ["registrar-maquina", "--nome", "NB-Y"]) == 0
    assert main(base + ["reemitir-token", "--nome", "NB-Y"]) == 1  # ainda ativa
    assert main(base + ["revogar-maquina", "--nome", "NB-Y"]) == 0
    capsys.readouterr()
    assert main(base + ["reemitir-token", "--nome", "NB-Y"]) == 0
    token = capsys.readouterr().out.strip().splitlines()[-1]
    assert regras.maquina_pelo_token(con, token)["nome"] == "NB-Y"


# ------------------------------------- 4. bloqueio do professor é genérico

def test_professor_bloqueado_recebe_a_mesma_resposta_que_usuario_inexistente(cenario):
    for _ in range(5):
        cenario.cliente.post("/api/professor/login", json={"usuario": "prof.maria", "senha": "errada-123"})
    bloqueado = cenario.cliente.post("/api/professor/login", json={"usuario": "prof.maria", "senha": SENHA_PROF})
    inexistente = cenario.cliente.post("/api/professor/login", json={"usuario": "ninguem", "senha": SENHA_PROF})
    errada = cenario.cliente.post("/api/professor/login", json={"usuario": "prof.maria", "senha": "outra-errada"})
    assert bloqueado.status_code == inexistente.status_code == errada.status_code == 401
    assert bloqueado.json == inexistente.json == errada.json
    # mas a auditoria sabe exatamente o que aconteceu
    assert len(cenario.auditoria("tentativa_durante_bloqueio")) == 2


def test_adm_continua_vendo_o_aviso_de_bloqueio(cenario):
    for _ in range(5):
        cenario.nb("POST", "/api/adm/desbloqueio-maquina", {"senha": "chute-qualquer"})
    r = cenario.nb("POST", "/api/adm/desbloqueio-maquina", {"senha": SENHA_ADM})
    assert r.status_code == 429  # há um só adm: não há nome a esconder


# ------------------------------------------------------ 5. guia de instalação

def test_guia_de_instalacao_cobre_o_pedido():
    texto = (RAIZ / "docs" / "INSTALACAO.md").read_text(encoding="utf-8")
    for trecho in ("instalar", "criar-adm", "rodar", "config/servidor.json", "gravar-ancora",
                   "verificar-cadeia", "8080", "separad"):
        assert trecho in texto, trecho
    # todo comando citado no guia existe de verdade
    from servidor.cli import montar_parser
    comandos = set(montar_parser()._subparsers._group_actions[0].choices)
    import re
    citados = set(re.findall(r"python -m servidor (?:--[\w-]+ \S+ )*([a-z][a-z-]+)", texto))
    assert citados and citados <= comandos, citados - comandos
