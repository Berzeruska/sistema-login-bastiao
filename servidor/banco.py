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
VERSAO_ESQUEMA = 9

TABELA_NAVEGACAO = """
-- Sites abertos no navegador do notebook (14/12/2026, autorizado pelo TI):
-- endereço, título e hora, ligados à sessão do Bastião que estava aberta
-- naquela máquina naquele momento (aluno, e-mail e turma). Sem sessão =
-- navegação sem login no Bastião. Em cadeia de hash, como o resto.
CREATE TABLE IF NOT EXISTS navegacao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recebido_em TEXT NOT NULL,
    maquina_id INTEGER NOT NULL REFERENCES maquinas(id),
    -- Hora da visita, corrigida pela diferença de relógios (UTC).
    horario TEXT NOT NULL,
    -- Hora bruta, pelo relógio do notebook (também serve para não gravar duas vezes).
    hora_notebook TEXT NOT NULL,
    navegador TEXT NOT NULL,
    url TEXT NOT NULL,
    titulo TEXT,
    sessao_id INTEGER REFERENCES sessoes(id),
    aluno_id INTEGER REFERENCES alunos(id),
    email TEXT,
    turma TEXT,
    hash_anterior TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_navegacao_maquina ON navegacao(maquina_id, horario);
CREATE INDEX IF NOT EXISTS idx_navegacao_sessao ON navegacao(sessao_id);
CREATE INDEX IF NOT EXISTS idx_navegacao_repetida ON navegacao(maquina_id, hora_notebook, url);
"""

ESQUEMA = """
CREATE TABLE IF NOT EXISTS configuracao (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turmas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    -- Nome normalizado (sem acento, maiúsculas, º, ª, hífen e espaço).
    chave TEXT NOT NULL UNIQUE,
    criada_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alunos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    nome_chave TEXT NOT NULL,  -- para busca e aviso de possíveis duplicados
    -- O e-mail escolar (em minúsculas) é o identificador único do aluno.
    email TEXT NOT NULL UNIQUE,
    turma_id INTEGER NOT NULL REFERENCES turmas(id),
    pin_hash TEXT,
    tentativas_erradas INTEGER NOT NULL DEFAULT 0,
    -- Hora do último PIN errado. A partir do 5º erro seguido, a próxima
    -- tentativa só é aceita 30 s depois dele.
    ultimo_erro_em TEXT,
    -- Preenchido por "Excluir PIN"; limpo quando o aluno cria outro. Enquanto
    -- estiver preenchido, só uma liberação DESTE aluno deixa recriar o PIN.
    pin_excluido_em TEXT,
    -- 0 = desativado (saiu da escola): não entra, mas o histórico fica. Nunca se apaga aluno.
    ativo INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)),
    criado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alunos_turma ON alunos(turma_id);

-- Senha não tem bloqueio por erros (só o limite por IP, em limites.py): com o
-- painel na internet, o bloqueio deixaria qualquer um trancar a conta alheia.
CREATE TABLE IF NOT EXISTS professores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    senha_hash TEXT NOT NULL,
    papel TEXT NOT NULL DEFAULT 'professor' CHECK (papel IN ('professor', 'operador')),
    ativo INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)),
    -- 1 = senha inicial (definida pelo adm): o professor troca antes de usar.
    trocar_senha INTEGER NOT NULL DEFAULT 1 CHECK (trocar_senha IN (0, 1)),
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
    revogada_em TEXT,
    -- Versão do cliente apresentada: 'ok', 'desconhecida' ou 'ausente'.
    versao_hash TEXT,
    versao_status TEXT,
    versao_conferida_em TEXT,
    criado_em TEXT NOT NULL
);

-- Versões oficiais do cliente (hash dos arquivos), registradas pelo adm.
CREATE TABLE IF NOT EXISTS versoes_cliente (
    hash TEXT PRIMARY KEY,
    descricao TEXT,
    registrada_em TEXT NOT NULL,
    ativa INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1))
);

-- Itens da fila já processados, para que um reenvio não seja aplicado duas vezes.
CREATE TABLE IF NOT EXISTS fila_processados (
    maquina_id INTEGER NOT NULL REFERENCES maquinas(id),
    instancia TEXT NOT NULL,
    seq INTEGER NOT NULL,
    resposta TEXT NOT NULL,
    PRIMARY KEY (maquina_id, instancia, seq)
);

CREATE TABLE IF NOT EXISTS liberacoes_cadastro (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    turma_id INTEGER NOT NULL REFERENCES turmas(id),
    -- NULL = a turma inteira (cadastro inicial); preenchido = só este aluno (PIN excluído).
    aluno_id INTEGER REFERENCES alunos(id),
    -- Quem liberou, sempre com o login próprio: nunca a conta adm, que é compartilhada.
    ator_tipo TEXT NOT NULL CHECK (ator_tipo IN ('professor', 'operador')),
    professor_id INTEGER NOT NULL REFERENCES professores(id),
    inicio TEXT NOT NULL,
    fim TEXT NOT NULL
);

-- Estado atual de cada sessão, para consulta rápida (painel).
-- A prova contra adulteração está em registros_sessao (cadeia de hash);
-- a verificação confere se esta tabela bate com a cadeia.
CREATE TABLE IF NOT EXISTS sessoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Sempre um aluno da lista desde 20/11/2026 (sem login provisório); NULL só em
    -- dados antigos.
    aluno_id INTEGER REFERENCES alunos(id),
    maquina_id INTEGER NOT NULL REFERENCES maquinas(id),
    -- 'online' (conferido na hora) ou 'retomada' (continuação de uma sessão
    -- fechada por falta de sinal). 'provisoria' não é mais criada (login só
    -- online desde 20/11/2026); fica aceita só por compatibilidade.
    origem TEXT NOT NULL DEFAULT 'online' CHECK (origem IN ('online', 'provisoria', 'retomada')),
    sessao_anterior_id INTEGER REFERENCES sessoes(id),
    -- E-mail e turma do aluno NAQUELE momento (também na cadeia): se ele mudar
    -- de turma depois, o registro antigo não muda junto.
    email TEXT,
    turma TEXT,
    -- Hash do token de sessão (gerado pelo notebook), usado para retomar.
    token_hash TEXT,
    entrada TEXT NOT NULL,
    ultimo_sinal TEXT NOT NULL,
    -- Hora do SERVIDOR do último contato. É ela que decide os 3 min sem sinal:
    -- sinais atrasados pela fila trazem a hora do evento, que pode ser antiga.
    ultimo_contato TEXT NOT NULL,
    saida TEXT,
    tipo_encerramento TEXT CHECK (tipo_encerramento IN ('normal', 'sem_aviso', 'inatividade')),
    motivo_encerramento TEXT,
    suspeita INTEGER NOT NULL DEFAULT 0 CHECK (suspeita IN (0, 1)),
    motivo_suspeita TEXT,
    -- Relógio do notebook diferente do servidor em mais de 5 min: o adm revisa.
    revisar_relogio INTEGER NOT NULL DEFAULT 0 CHECK (revisar_relogio IN (0, 1))
);
CREATE INDEX IF NOT EXISTS idx_sessoes_saida ON sessoes(saida);
CREATE INDEX IF NOT EXISTS idx_sessoes_motivo ON sessoes(motivo_encerramento);
CREATE INDEX IF NOT EXISTS idx_sessoes_token ON sessoes(token_hash);
CREATE INDEX IF NOT EXISTS idx_sessoes_suspeita ON sessoes(suspeita);

-- Cadeia de hash das sessões: entrada, sinais, saída e marcações
-- (suspeita, relógio a revisar). hora_notebook guarda a hora bruta do
-- notebook; horario é a hora já corrigida pela diferença de relógios.
CREATE TABLE IF NOT EXISTS registros_sessao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sessao_id INTEGER NOT NULL REFERENCES sessoes(id),
    tipo TEXT NOT NULL CHECK (tipo IN ('entrada', 'sinal', 'saida', 'suspeita', 'revisar_relogio')),
    horario TEXT NOT NULL,
    aluno_id INTEGER,
    maquina_id INTEGER NOT NULL,
    tipo_encerramento TEXT,
    motivo_encerramento TEXT,
    origem TEXT,
    detalhe TEXT,
    hora_notebook TEXT,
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

-- Sinais de adulteração: arquivos do cliente, fila, cliente fechado à força,
-- uso sem sessão. Aparecem no painel do adm (módulo 3).
CREATE TABLE IF NOT EXISTS ocorrencias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recebido_em TEXT NOT NULL,
    maquina_id INTEGER NOT NULL REFERENCES maquinas(id),
    tipo TEXT NOT NULL,
    horario TEXT NOT NULL,
    hora_notebook TEXT,
    sessao_id INTEGER,
    aluno_id INTEGER,
    detalhes TEXT,
    hash_anterior TEXT NOT NULL,
    hash TEXT NOT NULL
);

-- Sites abertos no navegador do notebook (14/12/2026, autorizado pelo TI):
-- endereço, título e hora, ligados à sessão do Bastião que estava aberta
-- naquela máquina naquele momento (aluno, e-mail e turma). Sem sessão =
-- navegação sem login no Bastião. Em cadeia de hash, como o resto.
CREATE TABLE IF NOT EXISTS navegacao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recebido_em TEXT NOT NULL,
    maquina_id INTEGER NOT NULL REFERENCES maquinas(id),
    -- Hora da visita, corrigida pela diferença de relógios (UTC).
    horario TEXT NOT NULL,
    -- Hora bruta, pelo relógio do notebook (também serve para não gravar duas vezes).
    hora_notebook TEXT NOT NULL,
    navegador TEXT NOT NULL,
    url TEXT NOT NULL,
    titulo TEXT,
    sessao_id INTEGER REFERENCES sessoes(id),
    aluno_id INTEGER REFERENCES alunos(id),
    email TEXT,
    turma TEXT,
    hash_anterior TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_navegacao_maquina ON navegacao(maquina_id, horario);
CREATE INDEX IF NOT EXISTS idx_navegacao_sessao ON navegacao(sessao_id);
CREATE INDEX IF NOT EXISTS idx_navegacao_repetida ON navegacao(maquina_id, hora_notebook, url);

-- Toda ação de professor e adm, e as tentativas erradas de senha e de PIN.
CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    horario TEXT NOT NULL,
    -- 'maquina': tentativa de PIN errado vinda de um notebook.
    ator_tipo TEXT NOT NULL CHECK (ator_tipo IN ('professor', 'operador', 'adm', 'maquina')),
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
    if tem_tabelas and versao == 8:
        # Única migração aceita: a 9 só acrescenta a tabela navegacao (nada muda nem some).
        con.executescript(TABELA_NAVEGACAO)
        con.execute(f"PRAGMA user_version = {VERSAO_ESQUEMA}")
        versao = VERSAO_ESQUEMA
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


def copiar_banco(con: sqlite3.Connection, destino: str | Path, agora: datetime) -> Path:
    """Cópia segura do banco em uso, pela API de backup do próprio SQLite.

    Copiar o arquivo direto, com o servidor gravando, pode gerar uma cópia
    corrompida (e o WAL fica de fora). Se `destino` for uma pasta, o nome do
    arquivo leva data e hora. Nunca sobrescreve: um backup antigo não some.
    """
    destino = Path(destino)
    if destino.is_dir() or str(destino).endswith(("/", "\\")):
        destino = destino / f"bastiao-{agora.astimezone(FUSO_TELA).strftime('%Y-%m-%d-%H%M%S')}.sqlite3"
    if destino.exists():
        raise FileExistsError(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    copia = sqlite3.connect(str(destino))
    try:
        con.backup(copia)
        resultado = copia.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        copia.close()
    if resultado != "ok":
        raise ErroBanco(f"A cópia em {destino} não passou na verificação do SQLite: {resultado}")
    return destino


def para_tela(texto: str | None) -> str:
    """Converte um horário do banco (UTC) para a hora de Brasília."""
    if not texto:
        return "-"
    return de_texto(texto).astimezone(FUSO_TELA).strftime("%d/%m/%Y %H:%M:%S")
