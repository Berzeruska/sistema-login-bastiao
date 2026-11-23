import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Os testes NUNCA abrem janelas nem diálogos.
# 1. Sem display: mesmo que algo tente desenhar, não há tela para usar.
# 2. tkinter bloqueado: qualquer import dele num teste falha na hora, com uma
#    mensagem clara, em vez de abrir algo na tela de quem roda a suíte.
# A tela do cliente é testada por um dublê da Interface (cliente/interface.py).
# ---------------------------------------------------------------------------
for _variavel in ("DISPLAY", "WAYLAND_DISPLAY"):
    os.environ.pop(_variavel, None)


class _TkinterProibido:
    def find_spec(self, nome, caminho=None, alvo=None):
        if nome in ("tkinter", "_tkinter") or nome.startswith("tkinter."):
            raise ImportError("tkinter é proibido nos testes: use um dublê de cliente.interface.Interface")
        return None


sys.meta_path.insert(0, _TkinterProibido())
for _modulo in [m for m in sys.modules if m in ("tkinter", "_tkinter") or m.startswith("tkinter.")]:
    del sys.modules[_modulo]

from servidor import regras, seguranca
from servidor.api import criar_app
from servidor.banco import conectar
from servidor.configuracao import Configuracao

SENHA_ADM = "senha-do-adm-123"
BRUNO = "bruno.lima@escola.example"
SENHA_PROF = "senha-prof-1"
INICIO = datetime(2026, 11, 18, 11, 0, 0, tzinfo=timezone.utc)  # 08:00 em Brasília
CSV_EXEMPLO = Path(__file__).resolve().parent.parent / "dados_exemplo" / "alunos_exemplo.csv"


@pytest.fixture(autouse=True)
def hash_rapido(monkeypatch):
    # Nos testes, poucas iterações de PBKDF2 para rodar rápido.
    monkeypatch.setattr(seguranca, "ITERACOES", 1_000)
    # Os dados de teste usam um domínio reservado; o domínio real é testado na etapa 3.
    monkeypatch.setattr(regras, "DOMINIOS_PADRAO", ("escola.example",))


class Relogio:
    """Relógio falso: os testes avançam o tempo à mão."""

    def __init__(self, inicio=INICIO):
        self.atual = inicio

    def __call__(self):
        return self.atual

    def avancar(self, **kwargs):
        self.atual += timedelta(**kwargs)


@pytest.fixture
def relogio():
    return Relogio()


@pytest.fixture
def cfg(tmp_path):
    return Configuracao(pepper=b"p" * 32, iteracoes_pin=1_000, chave_secreta="chave-de-teste",
                        arquivo_ancora=str(tmp_path / "ancoras.jsonl"),
                        dominios_email=("escola.example",),
                        modo_local=True)  # HTTP no 127.0.0.1; o HTTPS é testado em test_online_etapa1.py


@pytest.fixture
def caminho_banco(tmp_path):
    return tmp_path / "teste.sqlite3"


@pytest.fixture
def con(caminho_banco, relogio):
    """Banco com adm, um professor, duas máquinas e os alunos do CSV de exemplo."""
    con = conectar(caminho_banco)
    regras.criar_adm(con, relogio(), SENHA_ADM)
    prof_id = regras.criar_professor(con, relogio(), SENHA_ADM, "prof.maria", "Maria Professora", "senha-inicial-1")
    regras.trocar_senha_professor(con, relogio(), prof_id, "senha-inicial-1", SENHA_PROF)  # já fez o 1º acesso
    regras.importar_alunos(con, relogio(), SENHA_ADM, CSV_EXEMPLO)
    yield con
    con.close()


class Cenario:
    def __init__(self, con, app, relogio):
        self.con = con
        self.cliente = app.test_client()
        self.relogio = relogio
        self.token_nb1 = regras.registrar_maquina(con, relogio(), SENHA_ADM, "NB-ESC-01")
        self.token_nb2 = regras.registrar_maquina(con, relogio(), SENHA_ADM, "NB-ESC-02", "02")

    # --- ajudantes HTTP
    def nb(self, metodo, url, json=None, token=None):
        token = self.token_nb1 if token is None else token
        return self.cliente.open(url, method=metodo, json=json, headers={"Authorization": f"Bearer {token}"})

    def token_professor(self, usuario="prof.maria", senha=SENHA_PROF):
        r = self.cliente.post("/api/professor/login", json={"usuario": usuario, "senha": senha})
        assert r.status_code == 200, r.json
        return r.json["token"]

    def prof(self, metodo, url, json=None, token=None):
        token = token or self.token_professor()
        return self.cliente.open(url, method=metodo, json=json, headers={"Authorization": f"Bearer {token}"})

    def aluno_id(self, nome, turma):
        return self.aluno(nome, turma)["id"]

    def aluno(self, nome, turma):
        return self.con.execute(regras.SQL_ALUNO + " WHERE a.nome = ? AND t.nome = ?", (nome, turma)).fetchone()

    def liberar(self, turma="2º B"):
        r = self.prof("POST", "/api/professor/liberacoes", {"turma": turma})
        assert r.status_code == 201, r.json
        return r

    def cadastrar(self, email=BRUNO, turma="2º B", pin="1234", confirmacao=None, token=None):
        return self.nb("POST", "/api/notebook/cadastro-pin",
                       {"email": email, "turma": turma, "pin": pin, "confirmacao": confirmacao or pin}, token)

    def login(self, email=BRUNO, turma="2º B", pin="1234", token=None):
        return self.nb("POST", "/api/notebook/login", {"email": email, "turma": turma, "pin": pin}, token)

    def sessao(self, sessao_id):
        return self.con.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()

    def auditoria(self, acao=None):
        if acao:
            return self.con.execute("SELECT * FROM auditoria WHERE acao = ? ORDER BY id", (acao,)).fetchall()
        return self.con.execute("SELECT * FROM auditoria ORDER BY id").fetchall()


@pytest.fixture
def cenario(con, caminho_banco, relogio, cfg):
    app = criar_app(caminho_banco, cfg, relogio=relogio)
    return Cenario(con, app, relogio)


@pytest.fixture
def com_pin(cenario):
    """Bruno (2º B) já com PIN 1234."""
    cenario.liberar()
    assert cenario.cadastrar().status_code == 201
    return cenario
