"""Conexão com o SQLite e criação das tabelas.

Datas são guardadas em UTC, como texto ISO 8601 ("2026-11-18T13:05:00+00:00").
Como o formato é sempre o mesmo, comparar texto equivale a comparar datas.
"""

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

FUSO_TELA = ZoneInfo("America/Sao_Paulo")

# Sobe quando o esquema muda. Um banco de versão diferente é recusado, para
# não rodar o servidor sobre tabelas antigas.
VERSAO_ESQUEMA = 3

ESQUEMA = """
CREATE TABLE IF NOT EXISTS configuracao (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alunos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    sala TEXT NOT NULL,
    -- Versões normalizadas (sem acento, maiúsculas, espaços; na sala, sem
    -- º, ª, hífen e espaço). É por elas que o login confere.
    nome_chave TEXT NOT NULL,
    sala_chave TEXT NOT NULL,
    pin_hash TEXT,
    tentativas_erradas INTEGER NOT NULL DEFAULT 0,
    -- Bloqueio temporário (15 min) após 5 PINs errados; NULL = não bloqueado.
    bloqueado_ate TEXT,
    criado_em TEXT NOT NULL,
    UNIQUE (nome_chave, sala_chave)
);

CREATE TABLE IF NOT EXISTS professores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    senha_hash TEXT NOT NULL,
    ativo INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)),
    erros_seguidos INTEGER NOT NULL DEFAULT 0,
    bloqueado_ate TEXT,
    criado_em TEXT NOT NULL
);

-- Há um único adm do software; o CHECK garante isso.
CREATE TABLE IF NOT EXISTS adm (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    senha_hash TEXT NOT NULL,
    erros_seguidos INTEGER NOT NULL DEFAULT 0,
    bloqueado_ate TEXT,
    criado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS maquinas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    numero_fisico TEXT UNIQUE,
    revogada_em TEXT,
    criado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS liberacoes_cadastro (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sala_chave TEXT NOT NULL,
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

-- Toda ação de professor e adm, e as tentativas erradas de senha e de PIN.
CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    horario TEXT NOT NULL,
    -- 'maquina': tentativa de PIN errado vinda de um notebook.
    ator_tipo TEXT NOT NULL CHECK (ator_tipo IN ('professor', 'adm', 'maquina')),
    ator_id INTEGER,
    acao TEXT NOT NULL,
    alvo TEXT,
    detalhes TEXT,
    hash_anterior TEXT NOT NULL,
    hash TEXT NOT NULL
);
"""


class ErroBanco(Exception):
    pass


def abrir(caminho: str | Path) -> sqlite3.Connection:
    """Conexão leve, para cada pedido da API (não mexe no esquema).

    isolation_level=None desliga as transações automáticas do módulo sqlite3;
    as transações são abertas à mão com `transacao()`.
    timeout=10: se outra conexão estiver escrevendo, espera até 10 s pela vez
    em vez de falhar na hora com "database is locked".
    """
    con = sqlite3.connect(str(caminho), isolation_level=None, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def conectar(caminho: str | Path) -> sqlite3.Connection:
    """Abre o banco, criando as tabelas na primeira vez."""
    caminho = str(caminho)
    if caminho != ":memory:":
        Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    con = abrir(caminho)
    versao = con.execute("PRAGMA user_version").fetchone()[0]
    tem_tabelas = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'alunos'").fetchone()
    if tem_tabelas and versao != VERSAO_ESQUEMA:
        con.close()
        raise ErroBanco(
            f"O banco {caminho} tem o esquema versão {versao}, e este servidor usa a "
            f"versão {VERSAO_ESQUEMA}. Use um banco novo ou migre os dados."
        )
    if caminho != ":memory:":
        # WAL: leitores não esperam o escritor, e o escritor não espera leitores.
        con.execute("PRAGMA journal_mode = WAL")
    if not tem_tabelas:
        con.executescript(ESQUEMA)
        con.execute(f"PRAGMA user_version = {VERSAO_ESQUEMA}")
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


def obter_valor(con: sqlite3.Connection, chave: str) -> str | None:
    linha = con.execute("SELECT valor FROM configuracao WHERE chave = ?", (chave,)).fetchone()
    return linha["valor"] if linha else None


def gravar_valor(con: sqlite3.Connection, chave: str, valor: str) -> None:
    with transacao(con):
        con.execute(
            "INSERT INTO configuracao (chave, valor) VALUES (?, ?) "
            "ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor",
            (chave, valor),
        )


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
