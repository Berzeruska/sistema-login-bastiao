"""Conexão com o SQLite e criação das tabelas.

Datas são guardadas em UTC, como texto ISO 8601 ("2026-11-18T13:05:00+00:00").
Como o formato é sempre o mesmo, comparar texto equivale a comparar datas.
"""

import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

FUSO_TELA = ZoneInfo("America/Sao_Paulo")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS configuracao (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alunos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    sala TEXT NOT NULL,
    pin_hash TEXT,
    tentativas_erradas INTEGER NOT NULL DEFAULT 0,
    bloqueado INTEGER NOT NULL DEFAULT 0 CHECK (bloqueado IN (0, 1)),
    criado_em TEXT NOT NULL,
    UNIQUE (nome, sala)
);

CREATE TABLE IF NOT EXISTS professores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    senha_hash TEXT NOT NULL,
    ativo INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)),
    criado_em TEXT NOT NULL
);

-- Há um único adm do software; o CHECK garante isso.
CREATE TABLE IF NOT EXISTS adm (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    senha_hash TEXT NOT NULL,
    criado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS maquinas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    numero_fisico TEXT UNIQUE,
    criado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS liberacoes_cadastro (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sala TEXT NOT NULL,
    professor_id INTEGER NOT NULL REFERENCES professores(id),
    inicio TEXT NOT NULL,
    fim TEXT NOT NULL
);

-- Estado atual de cada sessão, para consulta rápida (painel).
-- A prova contra adulteração está em registros_sessao (cadeia de hash);
-- a verificação confere se esta tabela bate com a cadeia.
CREATE TABLE IF NOT EXISTS sessoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    aluno_id INTEGER NOT NULL REFERENCES alunos(id),
    maquina_id INTEGER NOT NULL REFERENCES maquinas(id),
    entrada TEXT NOT NULL,
    ultimo_sinal TEXT NOT NULL,
    saida TEXT,
    tipo_encerramento TEXT CHECK (tipo_encerramento IN ('normal', 'sem_aviso')),
    motivo_encerramento TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessoes_saida ON sessoes(saida);
CREATE INDEX IF NOT EXISTS idx_sessoes_motivo ON sessoes(motivo_encerramento);

-- Cadeia de hash das sessões: entrada, cada sinal de vida e a saída.
CREATE TABLE IF NOT EXISTS registros_sessao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sessao_id INTEGER NOT NULL REFERENCES sessoes(id),
    tipo TEXT NOT NULL CHECK (tipo IN ('entrada', 'sinal', 'saida')),
    horario TEXT NOT NULL,
    aluno_id INTEGER NOT NULL,
    maquina_id INTEGER NOT NULL,
    tipo_encerramento TEXT,
    motivo_encerramento TEXT,
    hash_anterior TEXT NOT NULL,
    hash TEXT NOT NULL
);

-- Eventos do Windows (logon, logoff, desligamento). Preenchida no módulo 4.
CREATE TABLE IF NOT EXISTS eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recebido_em TEXT NOT NULL,
    maquina_id INTEGER NOT NULL REFERENCES maquinas(id),
    codigo INTEGER NOT NULL,
    horario_maquina TEXT,
    detalhes TEXT,
    hash_anterior TEXT NOT NULL,
    hash TEXT NOT NULL
);

-- Toda ação de professor e adm.
CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    horario TEXT NOT NULL,
    ator_tipo TEXT NOT NULL CHECK (ator_tipo IN ('professor', 'adm')),
    ator_id INTEGER,
    acao TEXT NOT NULL,
    alvo TEXT,
    detalhes TEXT,
    hash_anterior TEXT NOT NULL,
    hash TEXT NOT NULL
);
"""


def conectar(caminho: str | Path) -> sqlite3.Connection:
    """Abre o banco, cria as tabelas que faltarem e devolve a conexão.

    isolation_level=None desliga as transações automáticas do módulo sqlite3;
    as transações são abertas à mão com `transacao()`.
    """
    caminho = str(caminho)
    if caminho != ":memory:":
        Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(caminho, isolation_level=None, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    if caminho != ":memory:":
        con.execute("PRAGMA journal_mode = WAL")
    con.executescript(ESQUEMA)
    if not obter_config(con, "chave_secreta"):
        with transacao(con):
            con.execute(
                "INSERT OR IGNORE INTO configuracao (chave, valor) VALUES ('chave_secreta', ?)",
                (secrets.token_hex(32),),
            )
    return con


@contextmanager
def transacao(con: sqlite3.Connection):
    """Transação exclusiva para escrita.

    BEGIN IMMEDIATE trava a escrita logo no início. Isso importa para a cadeia:
    dois pedidos simultâneos não podem ler o mesmo "último hash" e gravar dois
    registros apontando para ele.
    """
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    else:
        con.execute("COMMIT")


def obter_config(con: sqlite3.Connection, chave: str) -> str | None:
    linha = con.execute("SELECT valor FROM configuracao WHERE chave = ?", (chave,)).fetchone()
    return linha["valor"] if linha else None


def agora_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def para_texto(momento: datetime) -> str:
    return momento.astimezone(timezone.utc).isoformat(timespec="seconds")


def de_texto(texto: str) -> datetime:
    return datetime.fromisoformat(texto)


def para_tela(texto: str | None) -> str:
    """Converte um horário do banco (UTC) para a hora de Brasília."""
    if not texto:
        return "-"
    return de_texto(texto).astimezone(FUSO_TELA).strftime("%d/%m/%Y %H:%M:%S")
