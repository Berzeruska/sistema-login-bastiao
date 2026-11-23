"""Ajustes do módulo 1: pepper, normalização, limite de senhas, carência,
revogação, troca de senha do adm, waitress e âncora."""

import json
import os
import stat
import time

import pytest

from servidor import cadeia, configuracao, regras, seguranca
from servidor.api import criar_app
from servidor.banco import conectar
from servidor.cli import main
from servidor.regras import ErroRegra, chave_nome, chave_turma
from tests.conftest import INICIO, SENHA_ADM, SENHA_PROF

# Lido quando o módulo é importado, antes de a fixture baixar as iterações.
ITERACOES_SENHA_REAIS = seguranca.ITERACOES


# ------------------------------------------------------------ 1. pepper

def test_senhas_continuam_com_600_mil_iteracoes():
    assert ITERACOES_SENHA_REAIS == 600_000


def test_pin_usa_pepper(cfg):
    guardado = seguranca.gerar_hash_pin("1234", cfg.pepper, cfg.iteracoes_pin)
    assert seguranca.conferir_hash_pin("1234", cfg.pepper, guardado)
    assert not seguranca.conferir_hash_pin("1234", b"outro-pepper" * 3, guardado)
    # Sem o pepper, um PBKDF2 direto do PIN não chega ao mesmo hash.
    _, iteracoes, sal, hash_hex = guardado.split("$")
    import hashlib
    direto = hashlib.pbkdf2_hmac("sha256", b"1234", bytes.fromhex(sal), int(iteracoes)).hex()
    assert direto != hash_hex


def test_pepper_nao_fica_no_banco(com_pin, cfg):
    despejo = "\n".join(com_pin.con.iterdump())
    assert cfg.pepper.hex() not in despejo
    assert cfg.chave_secreta not in despejo


def test_arquivo_de_configuracao_gerado_uma_vez_e_protegido(tmp_path):
    caminho = tmp_path / "config" / "servidor.json"
    cfg = configuracao.gerar_configuracao(caminho, iteracoes_pin=50_000)
    assert len(cfg.pepper) == 32
    assert configuracao.carregar_configuracao(caminho) == cfg
    if os.name == "posix":
        assert stat.S_IMODE(caminho.stat().st_mode) == 0o600
    with pytest.raises(configuracao.ErroConfiguracao):
        configuracao.gerar_configuracao(caminho)  # não sobrescreve: trocaria o pepper


def test_sem_arquivo_de_configuracao_o_servidor_nao_sobe(tmp_path, capsys):
    codigo = main(["--banco", str(tmp_path / "b.sqlite3"), "--config", str(tmp_path / "nao-existe.json"), "rodar"])
    assert codigo == 1
    assert "instalar" in capsys.readouterr().err


def test_calibracao_faz_a_conta_certa(monkeypatch):
    """A conta da calibração, sem depender da carga da máquina: um relógio
    falso diz que cada bloco de 50 mil iterações levou 25 ms (o mais rápido)."""
    duracoes = iter([0.040, 0.025, 0.030])
    instantes = []
    for duracao in duracoes:
        instantes += [0.0, duracao]
    relogio = iter(instantes)
    monkeypatch.setattr(configuracao.time, "perf_counter", lambda: next(relogio))
    # 25 ms / 50 mil = 0,5 µs por iteração -> 100 ms cabem 200 mil iterações
    assert configuracao.calibrar_iteracoes_pin(0.100) == 200_000


def test_calibracao_nunca_fica_abaixo_do_minimo(monkeypatch):
    relogio = iter([0.0, 10.0] * 3)  # máquina lentíssima
    monkeypatch.setattr(configuracao.time, "perf_counter", lambda: next(relogio))
    assert configuracao.calibrar_iteracoes_pin() == configuracao.MINIMO_ITERACOES_PIN


def test_calibracao_real_fica_perto_de_100_ms():
    """Medição de verdade. O limite é folgado de propósito (5x o alvo): com a
    máquina ocupada por outros programas, o tempo varia muito, e isto não
    pode quebrar a suíte. A conta exata está no teste acima."""
    iteracoes = configuracao.calibrar_iteracoes_pin()
    assert iteracoes >= configuracao.MINIMO_ITERACOES_PIN
    pepper = os.urandom(32)
    guardado = seguranca.gerar_hash_pin("1234", pepper, iteracoes)
    tempos = []
    for _ in range(3):
        inicio = time.perf_counter()
        seguranca.conferir_hash_pin("1234", pepper, guardado)
        tempos.append(time.perf_counter() - inicio)
    assert min(tempos) < 0.5


def test_comando_instalar(tmp_path, capsys):
    caminho = tmp_path / "servidor.json"
    assert main(["--banco", str(tmp_path / "b.sqlite3"), "--config", str(caminho),
                 "instalar", "--iteracoes-pin", "30000"]) == 0
    assert "30000 iterações" in capsys.readouterr().out
    assert main(["--banco", str(tmp_path / "b.sqlite3"), "--config", str(caminho), "instalar"]) == 1


# ------------------------------------------------- 3. normalização e sigilo

@pytest.mark.parametrize("turma", ["2º B", "2b", "2-B", "2B", " 2 º b ", "2ºb", "2° B", "2 – B"])
def test_variacoes_de_turma_sao_a_mesma(turma):
    assert chave_turma(turma) == "2b"


def test_turmas_diferentes_continuam_diferentes():
    assert len({chave_turma(s) for s in ("2º B", "2º A", "3º B", "1ª B")}) == 4


def test_normalizacao_do_nome():
    assert chave_nome("  JOÃO  da   Silva ") == chave_nome("joao da silva") == "joao da silva"
    assert chave_nome("Ana Souza") != chave_nome("Ana Sousa")


@pytest.mark.parametrize("email,turma", [
    ("bruno.lima@escola.example", "2b"),
    ("BRUNO.LIMA@ESCOLA.EXAMPLE", "2-B"),
    ("  Bruno.Lima@escola.example ", "2º b"),
])
def test_login_aceita_email_e_turma_de_varios_jeitos(com_pin, email, turma):
    assert com_pin.login(email=email, turma=turma).status_code == 201


@pytest.mark.parametrize("email", ["brúno.lima@escola.example", "bruno. lima@escola.example",
                                   "bruno.lima@escola.example.br", "bruno.lima", "", None, 5, ["x"]])
def test_email_parecido_ou_invalido_nao_entra(com_pin, email):
    assert com_pin.login(email=email).json["erro"] == "acesso_nao_autorizado"


def test_cadastro_aceita_email_e_turma_de_varios_jeitos(cenario):
    cenario.liberar("2b")
    assert cenario.cadastrar(email="Carla.Rocha@escola.example", turma="2-b").status_code == 201
    assert cenario.aluno("Carla Teste Rocha", "2º B")["pin_hash"] is not None


def test_email_ou_turma_fora_da_lista_tem_resposta_igual_e_pin_errado_outra(com_pin):
    """Desde 20/11/2026: fora da lista = "acesso não autorizado" (recusa limpa);
    e-mail e turma errados respondem igual entre si. PIN errado segue genérico."""
    fora = [com_pin.login(email="fulano.inexistente@escola.example"), com_pin.login(turma="9Z")]
    assert len({json.dumps(r.json, sort_keys=True) for r in fora}) == 1
    assert {r.status_code for r in fora} == {403}
    assert fora[0].json["erro"] == "acesso_nao_autorizado"
    assert com_pin.login(pin="9999").json == {"erro": "dados_nao_conferem", "mensagem": "Dados não conferem."}


def test_cadastro_fora_da_lista_tambem_e_acesso_nao_autorizado(cenario):
    cenario.liberar()
    r = cenario.cadastrar(email="fulano.inexistente@escola.example")
    assert r.json["erro"] == "acesso_nao_autorizado"


def test_importacao_considera_o_mesmo_email_o_mesmo_aluno(con, relogio, tmp_path):
    arquivo = tmp_path / "lista.csv"
    arquivo.write_text("nome,email,turma\nOutro Jeito De Escrever,BRUNO.LIMA@escola.example,2B\n", encoding="utf-8")
    r = regras.importar_alunos(con, relogio(), SENHA_ADM, arquivo)
    assert (r["adicionados"], r["ja_existiam"]) == (0, 1)


def test_especificacao_e_claude_md_dizem_que_o_aluno_digita():
    raiz = os.path.dirname(os.path.dirname(__file__))
    for arquivo in ("docs/ESPECIFICACAO.md", "CLAUDE.md"):
        texto = open(os.path.join(raiz, arquivo), encoding="utf-8").read()
        assert "escolhe nome e sala na lista" not in texto
        assert "digita" in texto


# -------------------------------------------- 4. limite de senhas erradas

def _login_prof(cenario, senha):
    return cenario.cliente.post("/api/professor/login", json={"usuario": "prof.maria", "senha": senha})


def _errar(cenario, vezes):
    """Erra a senha, esperando o que o servidor pedir (espera crescente por IP)."""
    for _ in range(vezes):
        r = _login_prof(cenario, "errada-123")
        while r.status_code == 429:
            cenario.relogio.avancar(seconds=r.json["segundos_restantes"])
            r = _login_prof(cenario, "errada-123")
        assert r.status_code == 401 and r.json["erro"] == "login_invalido"


def test_errar_a_senha_nunca_bloqueia_a_conta(cenario):
    """Desde 23/11/2026: sem bloqueio por conta (nem por conta + IP)."""
    _errar(cenario, 30)
    de_outro_ip = cenario.cliente.post("/api/professor/login", json={"usuario": "prof.maria", "senha": SENHA_PROF},
                                       environ_base={"REMOTE_ADDR": "127.0.0.9"})
    assert de_outro_ip.status_code == 200  # quem erra de um lugar não tranca o professor em outro
    cenario.relogio.avancar(seconds=30)    # e, do mesmo IP, basta a espera
    assert _login_prof(cenario, SENHA_PROF).status_code == 200


def test_espera_crescente_por_ip(cenario):
    for _ in range(10):
        assert _login_prof(cenario, "errada-123").status_code == 401
    esperas = []
    for _ in range(7):
        r = _login_prof(cenario, "errada-123")
        assert r.status_code == 429 and r.json["erro"] == "limite_de_pedidos"
        esperas.append(r.json["segundos_restantes"])
        cenario.relogio.avancar(seconds=r.json["segundos_restantes"])
        assert _login_prof(cenario, "errada-123").status_code == 401
    assert esperas == [1, 2, 4, 8, 16, 30, 30]  # teto de 30 s: o IP pode ser o da escola


def test_espera_vale_mesmo_trocando_de_usuario(cenario):
    for i in range(10):
        cenario.cliente.post("/api/professor/login", json={"usuario": f"chute{i}", "senha": "errada-123"})
    assert _login_prof(cenario, "errada-123").status_code == 429


def test_acerto_zera_a_espera(cenario):
    for _ in range(3):
        for _ in range(9):
            assert _login_prof(cenario, "errada-123").status_code == 401
        assert _login_prof(cenario, SENHA_PROF).status_code == 200


def test_espera_e_esquecida_depois_de_15_min_sem_erros(cenario):
    for _ in range(10):
        _login_prof(cenario, "errada-123")
    cenario.relogio.avancar(minutes=15)
    for _ in range(10):
        assert _login_prof(cenario, "errada-123").status_code == 401


def test_pedidos_simultaneos_nao_furam_a_espera():
    from servidor.limites import EsperaCrescente
    espera, agora = EsperaCrescente(), INICIO
    # 100 tentativas "ao mesmo tempo", nenhuma respondida ainda: só 10 chegam a conferir a senha.
    assert sum(espera.tentar("ip", agora) == 0 for _ in range(100)) == 10


def test_espera_tem_teto_de_memoria():
    from servidor.limites import EsperaCrescente
    espera = EsperaCrescente(maximo_de_chaves=3)
    for i in range(50):
        espera.tentar(str(i), INICIO)
    assert list(espera._erros) == ["47", "48", "49"]


def test_cada_senha_errada_vai_para_a_auditoria(cenario):
    _errar(cenario, 12)
    cenario.cliente.post("/api/professor/login", json={"usuario": "nao.existe", "senha": "x" * 8},
                         environ_base={"REMOTE_ADDR": "127.0.0.9"})
    cenario.nb("POST", "/api/adm/desbloqueio-maquina", {"senha": "chute-qualquer"})
    erradas = cenario.auditoria("senha_errada")
    assert len(erradas) == 14
    assert erradas[-2]["alvo"] == "usuario:nao.existe"
    assert (erradas[-1]["ator_tipo"], erradas[-1]["alvo"]) == ("adm", "desbloquear_maquina:NB-ESC-01")
    assert all("errada-123" not in (a["detalhes"] or "") for a in cenario.auditoria())


def test_senha_do_adm_errada_num_notebook_nao_tranca_o_adm(cenario):
    senha = {"senha": "chute-qualquer"}
    for _ in range(10):
        assert cenario.nb("POST", "/api/adm/desbloqueio-maquina", senha).status_code == 401
    assert cenario.nb("POST", "/api/adm/desbloqueio-maquina", senha).status_code == 429  # só este notebook espera
    certa = {"senha": SENHA_ADM}
    assert cenario.nb("POST", "/api/adm/desbloqueio-maquina", certa, token=cenario.token_nb2).status_code == 200
    assert _login_prof(cenario, SENHA_PROF).status_code == 200  # o painel, no mesmo IP, também não
    regras.registrar_maquina(cenario.con, cenario.relogio(), SENHA_ADM, "NB-NOVA")  # nem o terminal
    cenario.relogio.avancar(seconds=1)
    assert cenario.nb("POST", "/api/adm/desbloqueio-maquina", certa).status_code == 200


def test_senha_do_professor_tem_minimo_de_10(con, relogio):
    assert regras.TAMANHO_MINIMO_SENHA_PROFESSOR == 10
    with pytest.raises(ErroRegra) as e:
        regras.criar_professor(con, relogio(), SENHA_ADM, "prof.x", "X", "nove-char")
    assert e.value.codigo == "senha_curta"


def test_banco_nao_guarda_mais_bloqueio_de_senha(con):
    for tabela in ("adm", "professores"):
        colunas = {c["name"] for c in con.execute(f"PRAGMA table_info({tabela})")}
        assert not colunas & {"erros_seguidos", "bloqueado_ate"}


# ------------------------------------------------------------- 5. carência

def test_carencia_de_3_minutos_depois_que_o_servidor_liga(com_pin, caminho_banco, cfg):
    sessao_id = com_pin.login().json["sessao_id"]  # 11:00, último sinal 11:00
    # O servidor cai e volta às 11:10 (a sessão está 10 min sem sinal).
    com_pin.relogio.avancar(minutes=10)
    reiniciado = criar_app(caminho_banco, cfg, relogio=com_pin.relogio).test_client()
    cabecalho = {"Authorization": f"Bearer {com_pin.token_nb2}"}

    com_pin.relogio.avancar(minutes=2, seconds=59)  # 11:12:59, ainda na carência
    reiniciado.post("/api/notebook/login", json={"email": "x", "turma": "y", "pin": "0000"}, headers=cabecalho)
    assert regras.encerrar_sessoes_sem_sinal(com_pin.con, com_pin.relogio()) == 0
    assert com_pin.sessao(sessao_id)["saida"] is None

    com_pin.relogio.avancar(seconds=1)  # 11:13:00, acabou a carência
    reiniciado.post("/api/notebook/login", json={"email": "x", "turma": "y", "pin": "0000"}, headers=cabecalho)
    s = com_pin.sessao(sessao_id)
    assert s["tipo_encerramento"] == "sem_aviso"
    assert s["saida"] == "2026-11-18T11:00:00+00:00"  # continua sendo o último sinal


def test_na_carencia_o_notebook_vivo_volta_a_mandar_sinal(com_pin, caminho_banco, cfg):
    sessao_id = com_pin.login().json["sessao_id"]
    com_pin.relogio.avancar(minutes=10)
    reiniciado = criar_app(caminho_banco, cfg, relogio=com_pin.relogio).test_client()
    com_pin.relogio.avancar(minutes=1)
    r = reiniciado.post(f"/api/notebook/sessoes/{sessao_id}/sinal",
                        headers={"Authorization": f"Bearer {com_pin.token_nb1}"})
    assert r.status_code == 200
    com_pin.relogio.avancar(minutes=3)  # passou a carência, mas o sinal é recente
    assert regras.encerrar_sessoes_sem_sinal(com_pin.con, com_pin.relogio()) == 0


# ------------------------------------------- 6. revogar máquina, senha do adm

def test_revogar_maquina(com_pin):
    regras.revogar_maquina(com_pin.con, com_pin.relogio(), SENHA_ADM, "NB-ESC-01")
    r = com_pin.login()
    assert r.status_code == 401
    assert r.json["erro"] == "maquina_revogada"
    assert com_pin.login(token=com_pin.token_nb2).status_code == 201  # as outras seguem
    registro = com_pin.auditoria("revogar_maquina")[-1]
    assert registro["alvo"] == "maquina:NB-ESC-01"
    with pytest.raises(ErroRegra) as e:
        regras.revogar_maquina(com_pin.con, com_pin.relogio(), SENHA_ADM, "NB-ESC-01")
    assert e.value.codigo == "maquina_ja_revogada"


def test_revogar_exige_senha_do_adm(cenario):
    with pytest.raises(ErroRegra):
        regras.revogar_maquina(cenario.con, cenario.relogio(), "senha-errada-xx", "NB-ESC-01")
    assert cenario.login().json["erro"] != "maquina_revogada"


def test_trocar_senha_do_adm(cenario):
    nova = "nova-senha-do-adm-456"
    with pytest.raises(ErroRegra) as e:
        regras.trocar_senha_adm(cenario.con, cenario.relogio(), SENHA_ADM, "curta")
    assert e.value.codigo == "senha_curta"
    regras.trocar_senha_adm(cenario.con, cenario.relogio(), SENHA_ADM, nova)
    assert cenario.nb("POST", "/api/adm/desbloqueio-maquina", {"senha": SENHA_ADM}).status_code == 401
    assert cenario.nb("POST", "/api/adm/desbloqueio-maquina", {"senha": nova}).status_code == 200
    assert len(cenario.auditoria("trocar_senha_adm")) == 1


def test_comandos_revogar_e_trocar_senha(caminho_banco, con, monkeypatch, capsys):
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": SENHA_ADM)
    regras.registrar_maquina(con, regras.de_texto("2026-11-18T11:00:00+00:00"), SENHA_ADM, "NB-X")
    assert main(["--banco", str(caminho_banco), "revogar-maquina", "--nome", "NB-X"]) == 0

    senhas = iter([SENHA_ADM, "senha-nova-bem-longa", "senha-nova-bem-longa"])
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": next(senhas))
    assert main(["--banco", str(caminho_banco), "trocar-senha-adm"]) == 0
    assert "trocada" in capsys.readouterr().out


# --------------------------------------------------------------- 7. waitress

def _config_em_disco(tmp_path):
    caminho = tmp_path / "servidor.json"
    configuracao.gerar_configuracao(caminho, iteracoes_pin=1_000)
    return caminho


def test_rodar_usa_waitress(tmp_path, monkeypatch):
    chamado = {}
    import waitress
    monkeypatch.setattr(waitress, "serve", lambda app, **kw: chamado.update(kw))
    caminho = _config_em_disco(tmp_path)
    assert main(["--banco", str(tmp_path / "b.sqlite3"), "--config", str(caminho), "rodar", "--porta", "9999"]) == 0
    assert chamado["port"] == 9999


def test_rodar_dev_usa_flask(tmp_path, monkeypatch):
    chamado = {}
    import flask
    monkeypatch.setattr(flask.Flask, "run", lambda self, **kw: chamado.update(kw))
    caminho = tmp_path / "servidor.json"
    configuracao.gerar_configuracao(caminho, iteracoes_pin=1_000, modo_local=True)  # --dev só no modo local
    assert main(["--banco", str(tmp_path / "b.sqlite3"), "--config", str(caminho), "rodar", "--dev"]) == 0
    assert chamado["port"] == 8080


# ----------------------------------------------------------------- 8. âncora

@pytest.fixture
def com_sessoes(com_pin):
    sessao = com_pin.login().json["sessao_id"]
    for _ in range(3):
        com_pin.relogio.avancar(seconds=60)
        com_pin.nb("POST", f"/api/notebook/sessoes/{sessao}/sinal")
    return com_pin


def test_gravar_ancora_acrescenta_linhas(com_sessoes, cfg):
    cadeia.gravar_ancora(com_sessoes.con, cfg.arquivo_ancora, "2026-11-18T12:00:00+00:00")
    com_sessoes.nb("POST", "/api/notebook/sessoes/1/sinal")
    cadeia.gravar_ancora(com_sessoes.con, cfg.arquivo_ancora, "2026-11-18T12:05:00+00:00")
    linhas = open(cfg.arquivo_ancora, encoding="utf-8").read().splitlines()
    assert len(linhas) == 2
    ultima = json.loads(linhas[-1])
    assert set(ultima["cadeias"]) == {"registros_sessao", "eventos", "ocorrencias", "auditoria"}
    assert ultima["cadeias"]["registros_sessao"]["ultimo_id"] == 5
    assert ultima["cadeias"]["eventos"] == {"ultimo_id": 0, "hash": cadeia.HASH_INICIAL}
    assert cadeia.verificar_tudo(com_sessoes.con, cfg.arquivo_ancora) == []


def test_reescrever_o_fim_da_cadeia_so_a_ancora_pega(com_sessoes, cfg):
    con = com_sessoes.con
    cadeia.gravar_ancora(con, cfg.arquivo_ancora, "2026-11-18T12:00:00+00:00")
    # Adulteração "perfeita": apaga o último sinal e acerta o contador do SQLite.
    ultimo = con.execute("SELECT MAX(id) FROM registros_sessao").fetchone()[0]
    con.execute("DELETE FROM registros_sessao WHERE id = ?", (ultimo,))
    con.execute("UPDATE sqlite_sequence SET seq = seq - 1 WHERE name = 'registros_sessao'")
    penultimo = con.execute("SELECT horario FROM registros_sessao WHERE tipo='sinal' ORDER BY id DESC LIMIT 1").fetchone()
    con.execute("UPDATE sessoes SET ultimo_sinal = ? WHERE id = 1", (penultimo[0],))

    assert cadeia.verificar_tudo(con) == []  # sem âncora, passa despercebido
    problemas = cadeia.verificar_tudo(con, cfg.arquivo_ancora)
    assert problemas == [{"tabela": "registros_sessao", "id": ultimo,
                          "problema": "registro ancorado em 2026-11-18T12:00:00+00:00 não existe mais (apagado)"}]


def test_registro_ancorado_reescrito_e_acusado(com_sessoes, cfg):
    con = com_sessoes.con
    cadeia.gravar_ancora(con, cfg.arquivo_ancora, "2026-11-18T12:00:00+00:00")
    ultimo = dict(con.execute("SELECT * FROM auditoria ORDER BY id DESC LIMIT 1").fetchone())
    ultimo["alvo"] = "outra coisa"
    novo = cadeia.calcular_hash("auditoria", ultimo["id"], ultimo["hash_anterior"], ultimo)
    con.execute("UPDATE auditoria SET alvo = ?, hash = ? WHERE id = ?", ("outra coisa", novo, ultimo["id"]))
    assert cadeia.verificar_tabela(con, "auditoria") == []  # a cadeia sozinha não vê
    problemas = cadeia.verificar_contra_ancora(con, cfg.arquivo_ancora)
    assert problemas[0]["id"] == ultimo["id"] and "reescrita" in problemas[0]["problema"]


def test_nao_grava_ancora_de_cadeia_quebrada(com_sessoes, cfg):
    com_sessoes.con.execute("UPDATE registros_sessao SET horario = 'x' WHERE id = 2")
    with pytest.raises(ValueError):
        cadeia.gravar_ancora(com_sessoes.con, cfg.arquivo_ancora, "2026-11-18T12:00:00+00:00")
    assert not os.path.exists(cfg.arquivo_ancora)


def test_comandos_gravar_ancora_e_verificar(com_sessoes, caminho_banco, tmp_path, capsys):
    ancora = str(tmp_path / "fora" / "ancoras.jsonl")
    base = ["--banco", str(caminho_banco)]
    assert main(base + ["verificar-cadeia", "--ancora", ancora]) == 0
    assert "Nenhuma âncora" in capsys.readouterr().out
    assert main(base + ["gravar-ancora", "--ancora", ancora]) == 0
    assert main(base + ["verificar-cadeia", "--ancora", ancora]) == 0
    assert "Comparado com a âncora" in capsys.readouterr().out

    ultimo = com_sessoes.con.execute("SELECT MAX(id) FROM auditoria").fetchone()[0]
    com_sessoes.con.execute("DELETE FROM auditoria WHERE id = ?", (ultimo,))
    com_sessoes.con.execute("UPDATE sqlite_sequence SET seq = seq - 1 WHERE name = 'auditoria'")
    assert main(base + ["verificar-cadeia", "--ancora", ancora]) == 2
    assert f"auditoria #{ultimo}" in capsys.readouterr().out


# --------------------------------------------------------- versão do banco

def test_banco_de_versao_antiga_e_recusado(tmp_path):
    import sqlite3
    caminho = tmp_path / "antigo.sqlite3"
    antigo = sqlite3.connect(caminho)
    antigo.execute("CREATE TABLE alunos (id INTEGER PRIMARY KEY)")
    antigo.close()
    from servidor.banco import ErroBanco
    with pytest.raises(ErroBanco):
        conectar(caminho)
