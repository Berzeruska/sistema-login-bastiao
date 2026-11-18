"""Regras de negócio do servidor.

Cada função recebe a conexão e o horário atual (`agora`, em UTC). Receber o
horário de fora, em vez de ler o relógio aqui dentro, deixa os testes
simularem "3 minutos depois" sem esperar 3 minutos.
"""

import csv
import io
import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from . import cadeia, seguranca
from .banco import para_texto, transacao

TAMANHO_MINIMO_SENHA_PROFESSOR = 8
TAMANHO_MINIMO_SENHA_ADM = 12
MAXIMO_PINS_ERRADOS = 5
DURACAO_LIBERACAO = timedelta(minutes=30)
LIMITE_SEM_SINAL = timedelta(minutes=3)

# Motivos de encerramento (gravados como código, para consulta fácil).
MOTIVO_NORMAL = "encerrado_no_notebook"
MOTIVO_SEM_SINAL = "sem_sinal_por_mais_de_3_minutos"
MOTIVO_NOVO_LOGIN_MAQUINA = "novo_login_na_mesma_maquina"
MOTIVO_NOVO_LOGIN_ALUNO = "novo_login_do_aluno_em_outra_maquina"

DESCRICAO_MOTIVO = {
    MOTIVO_NORMAL: "encerrado no notebook",
    MOTIVO_SEM_SINAL: "sem sinal por mais de 3 minutos",
    MOTIVO_NOVO_LOGIN_MAQUINA: "novo login na mesma máquina",
    MOTIVO_NOVO_LOGIN_ALUNO: "novo login do aluno em outra máquina",
}

_PIN_VALIDO = re.compile(r"[0-9]{4}")


class ErroRegra(Exception):
    """Recusa prevista pelas regras. `codigo` vai na resposta da API."""

    def __init__(self, codigo: str, mensagem: str, status: int = 400, **extras):
        super().__init__(mensagem)
        self.codigo = codigo
        self.mensagem = mensagem
        self.status = status
        self.extras = extras


# ---------------------------------------------------------------- auditoria

def registrar_auditoria(con, agora, ator_tipo, ator_id, acao, alvo=None, detalhes=None):
    """Grava uma ação de professor ou adm. Chamar dentro de `transacao()`."""
    cadeia.anexar(
        con, "auditoria",
        horario=para_texto(agora),
        ator_tipo=ator_tipo,
        ator_id=ator_id,
        acao=acao,
        alvo=alvo,
        detalhes=json.dumps(detalhes, ensure_ascii=False, sort_keys=True) if detalhes else None,
    )


# ---------------------------------------------------------------------- adm

def existe_adm(con) -> bool:
    return con.execute("SELECT 1 FROM adm WHERE id = 1").fetchone() is not None


def criar_adm(con, agora, senha: str) -> None:
    if len(senha) < TAMANHO_MINIMO_SENHA_ADM:
        raise ErroRegra("senha_curta", f"A senha do adm precisa ter pelo menos {TAMANHO_MINIMO_SENHA_ADM} caracteres.")
    with transacao(con):
        if existe_adm(con):
            raise ErroRegra("adm_ja_existe", "O adm já foi criado.", 409)
        con.execute(
            "INSERT INTO adm (id, senha_hash, criado_em) VALUES (1, ?, ?)",
            (seguranca.gerar_hash(senha), para_texto(agora)),
        )
        registrar_auditoria(con, agora, "adm", 1, "criar_adm")


def senha_adm_confere(con, senha: str) -> bool:
    linha = con.execute("SELECT senha_hash FROM adm WHERE id = 1").fetchone()
    if not linha:
        seguranca.gastar_tempo_como_conferencia(senha)
        return False
    return seguranca.conferir_hash(senha, linha["senha_hash"])


def exigir_adm(con, senha: str) -> None:
    if not senha_adm_confere(con, senha):
        raise ErroRegra("senha_adm_incorreta", "Senha do adm incorreta.", 401)


# --------------------------------------------------------------- professores

def criar_professor(con, agora, senha_adm, usuario, nome, senha) -> int:
    exigir_adm(con, senha_adm)
    usuario = usuario.strip()
    nome = " ".join(nome.split())
    if not usuario or not nome:
        raise ErroRegra("dados_incompletos", "Informe usuário e nome.")
    if len(senha) < TAMANHO_MINIMO_SENHA_PROFESSOR:
        raise ErroRegra(
            "senha_curta",
            f"A senha do professor precisa ter pelo menos {TAMANHO_MINIMO_SENHA_PROFESSOR} caracteres.",
        )
    with transacao(con):
        if con.execute("SELECT 1 FROM professores WHERE usuario = ?", (usuario,)).fetchone():
            raise ErroRegra("usuario_ja_existe", f"Já existe o usuário {usuario}.", 409)
        cursor = con.execute(
            "INSERT INTO professores (usuario, nome, senha_hash, criado_em) VALUES (?, ?, ?, ?)",
            (usuario, nome, seguranca.gerar_hash(senha), para_texto(agora)),
        )
        registrar_auditoria(con, agora, "adm", 1, "criar_professor", f"professor:{usuario}", {"nome": nome})
    return cursor.lastrowid


def autenticar_professor(con, agora, usuario, senha) -> sqlite3.Row:
    prof = con.execute("SELECT * FROM professores WHERE usuario = ?", (usuario,)).fetchone()
    if prof is None:
        seguranca.gastar_tempo_como_conferencia(senha)
        raise ErroRegra("login_invalido", "Usuário ou senha incorretos.", 401)
    if not seguranca.conferir_hash(senha, prof["senha_hash"]):
        raise ErroRegra("login_invalido", "Usuário ou senha incorretos.", 401)
    if not prof["ativo"]:
        raise ErroRegra("professor_inativo", "Este login foi desativado pelo adm.", 403)
    with transacao(con):
        registrar_auditoria(con, agora, "professor", prof["id"], "login")
    return prof


def _aluno(con, aluno_id) -> sqlite3.Row:
    aluno = con.execute("SELECT * FROM alunos WHERE id = ?", (aluno_id,)).fetchone()
    if aluno is None:
        raise ErroRegra("aluno_nao_encontrado", "Aluno não encontrado.", 404)
    return aluno


def _alvo_aluno(aluno) -> str:
    return f"aluno:{aluno['id']} {aluno['nome']} ({aluno['sala']})"


def liberar_cadastro(con, agora, professor_id, sala) -> datetime:
    sala = " ".join((sala or "").split())
    if not con.execute("SELECT 1 FROM alunos WHERE sala = ?", (sala,)).fetchone():
        raise ErroRegra("sala_nao_encontrada", f"Não há alunos na sala {sala!r}.", 404)
    fim = agora + DURACAO_LIBERACAO
    with transacao(con):
        con.execute(
            "INSERT INTO liberacoes_cadastro (sala, professor_id, inicio, fim) VALUES (?, ?, ?, ?)",
            (sala, professor_id, para_texto(agora), para_texto(fim)),
        )
        registrar_auditoria(con, agora, "professor", professor_id, "liberar_cadastro_pin",
                            f"sala:{sala}", {"ate": para_texto(fim)})
    return fim


def apagar_pin(con, agora, professor_id, aluno_id) -> None:
    with transacao(con):
        aluno = _aluno(con, aluno_id)
        con.execute("UPDATE alunos SET pin_hash = NULL, tentativas_erradas = 0 WHERE id = ?", (aluno_id,))
        registrar_auditoria(con, agora, "professor", professor_id, "apagar_pin", _alvo_aluno(aluno),
                            {"tinha_pin": aluno["pin_hash"] is not None})


def desbloquear_aluno(con, agora, professor_id, aluno_id) -> None:
    with transacao(con):
        aluno = _aluno(con, aluno_id)
        con.execute("UPDATE alunos SET bloqueado = 0, tentativas_erradas = 0 WHERE id = ?", (aluno_id,))
        registrar_auditoria(con, agora, "professor", professor_id, "desbloquear_aluno", _alvo_aluno(aluno),
                            {"estava_bloqueado": bool(aluno["bloqueado"])})


# ------------------------------------------------------------------ máquinas

def registrar_maquina(con, agora, senha_adm, nome, numero_fisico=None) -> str:
    """Cria a máquina e devolve o token. O token só é mostrado esta vez."""
    exigir_adm(con, senha_adm)
    nome = nome.strip()
    numero_fisico = (numero_fisico or "").strip() or None
    if not nome:
        raise ErroRegra("dados_incompletos", "Informe o nome da máquina.")
    token = seguranca.gerar_token()
    with transacao(con):
        if con.execute("SELECT 1 FROM maquinas WHERE nome = ?", (nome,)).fetchone():
            raise ErroRegra("maquina_ja_existe", f"Já existe a máquina {nome}.", 409)
        _conferir_numero_livre(con, numero_fisico)
        con.execute(
            "INSERT INTO maquinas (nome, token_hash, numero_fisico, criado_em) VALUES (?, ?, ?, ?)",
            (nome, seguranca.hash_token(token), numero_fisico, para_texto(agora)),
        )
        registrar_auditoria(con, agora, "adm", 1, "registrar_maquina", f"maquina:{nome}",
                            {"numero_fisico": numero_fisico})
    return token


def _conferir_numero_livre(con, numero_fisico, exceto_id=None):
    if numero_fisico is None:
        return
    outra = con.execute(
        "SELECT nome FROM maquinas WHERE numero_fisico = ? AND id IS NOT ?", (numero_fisico, exceto_id)
    ).fetchone()
    if outra:
        raise ErroRegra("numero_fisico_em_uso", f"O número {numero_fisico} já é da máquina {outra['nome']}.", 409)


def alterar_numero_fisico(con, agora, senha_adm, nome_maquina, numero_fisico) -> None:
    exigir_adm(con, senha_adm)
    numero_fisico = (numero_fisico or "").strip() or None
    with transacao(con):
        maquina = con.execute("SELECT * FROM maquinas WHERE nome = ?", (nome_maquina,)).fetchone()
        if maquina is None:
            raise ErroRegra("maquina_nao_encontrada", f"Máquina {nome_maquina} não encontrada.", 404)
        _conferir_numero_livre(con, numero_fisico, maquina["id"])
        con.execute("UPDATE maquinas SET numero_fisico = ? WHERE id = ?", (numero_fisico, maquina["id"]))
        registrar_auditoria(con, agora, "adm", 1, "alterar_numero_fisico", f"maquina:{nome_maquina}",
                            {"antes": maquina["numero_fisico"], "depois": numero_fisico})


def maquina_pelo_token(con, token: str | None) -> sqlite3.Row:
    if not token:
        raise ErroRegra("token_ausente", "Envie o token da máquina.", 401)
    maquina = con.execute(
        "SELECT * FROM maquinas WHERE token_hash = ?", (seguranca.hash_token(token),)
    ).fetchone()
    if maquina is None:
        raise ErroRegra("token_invalido", "Token de máquina inválido.", 401)
    return maquina


def desbloqueio_maquina_pelo_adm(con, agora, maquina, senha) -> None:
    exigir_adm(con, senha)
    with transacao(con):
        registrar_auditoria(con, agora, "adm", 1, "desbloquear_maquina", f"maquina:{maquina['nome']}",
                            {"numero_fisico": maquina["numero_fisico"]})


# -------------------------------------------------------------------- alunos

def _limpar(texto) -> str:
    return " ".join((texto or "").split())


def _normalizar_nome(nome: str) -> str:
    """Para comparar nomes: sem acento, sem diferença de maiúsculas e espaços."""
    sem_acento = unicodedata.normalize("NFKD", nome)
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return " ".join(sem_acento.casefold().split())


def importar_alunos(con, agora, senha_adm, arquivo: str | Path) -> dict:
    """Importa nome e sala de um CSV. Só adiciona quem ainda não existe.

    Aceita vírgula ou ponto e vírgula (o Excel em português salva com ";").
    Se qualquer linha estiver incompleta, nada é importado.
    """
    exigir_adm(con, senha_adm)
    texto = Path(arquivo).read_text(encoding="utf-8-sig")
    primeira = texto.splitlines()[0] if texto.strip() else ""
    separador = ";" if primeira.count(";") > primeira.count(",") else ","
    leitor = csv.DictReader(io.StringIO(texto), delimiter=separador)
    colunas = {(c or "").strip().lower(): c for c in (leitor.fieldnames or [])}
    if "nome" not in colunas or "sala" not in colunas:
        raise ErroRegra("csv_sem_colunas", "O CSV precisa das colunas 'nome' e 'sala'.")

    linhas = []
    for numero, linha in enumerate(leitor, start=2):
        nome, sala = _limpar(linha.get(colunas["nome"])), _limpar(linha.get(colunas["sala"]))
        if not nome and not sala:
            continue
        if not nome or not sala:
            raise ErroRegra("csv_linha_incompleta", f"Linha {numero}: falta nome ou sala. Nada foi importado.")
        linhas.append((nome, sala))

    adicionados, ja_existiam = 0, 0
    with transacao(con):
        for nome, sala in dict.fromkeys(linhas):  # tira repetições, mantendo a ordem
            cursor = con.execute(
                "INSERT OR IGNORE INTO alunos (nome, sala, criado_em) VALUES (?, ?, ?)",
                (nome, sala, para_texto(agora)),
            )
            if cursor.rowcount:
                adicionados += 1
            else:
                ja_existiam += 1
        registrar_auditoria(con, agora, "adm", 1, "importar_alunos", f"arquivo:{Path(arquivo).name}",
                            {"adicionados": adicionados, "ja_existiam": ja_existiam})

    return {
        "adicionados": adicionados,
        "ja_existiam": ja_existiam,
        "possiveis_duplicados": possiveis_duplicados(con),
    }


def possiveis_duplicados(con) -> list[dict]:
    """Mesmo nome (ignorando acento e maiúsculas) em salas diferentes."""
    grupos: dict[str, list] = {}
    for aluno in con.execute("SELECT id, nome, sala FROM alunos ORDER BY nome, sala"):
        grupos.setdefault(_normalizar_nome(aluno["nome"]), []).append(dict(aluno))
    return [
        {"nome": membros[0]["nome"], "alunos": membros}
        for membros in grupos.values()
        if len({m["sala"] for m in membros}) > 1
    ]


def _aluno_por_nome_sala(con, nome, sala) -> sqlite3.Row:
    aluno = con.execute(
        "SELECT * FROM alunos WHERE nome = ? AND sala = ?", (_limpar(nome), _limpar(sala))
    ).fetchone()
    if aluno is None:
        raise ErroRegra("aluno_nao_encontrado", "Nome e sala não estão na lista de alunos.", 401)
    return aluno


def _validar_pin(pin) -> str:
    if not isinstance(pin, str) or not _PIN_VALIDO.fullmatch(pin):
        raise ErroRegra("pin_invalido", "O PIN precisa ter exatamente 4 dígitos.")
    return pin


def sala_liberada(con, agora, sala) -> bool:
    momento = para_texto(agora)
    return con.execute(
        "SELECT 1 FROM liberacoes_cadastro WHERE sala = ? AND inicio <= ? AND fim > ?",
        (sala, momento, momento),
    ).fetchone() is not None


def cadastrar_pin(con, agora, nome, sala, pin, confirmacao) -> None:
    _validar_pin(pin)
    if pin != confirmacao:
        raise ErroRegra("pin_nao_confere", "Os dois PINs digitados são diferentes.")
    with transacao(con):
        aluno = _aluno_por_nome_sala(con, nome, sala)
        if not sala_liberada(con, agora, aluno["sala"]):
            raise ErroRegra("cadastro_nao_liberado", "O cadastro de PIN desta sala não está liberado.", 403)
        if aluno["pin_hash"] is not None:
            raise ErroRegra("pin_ja_cadastrado",
                            "Este aluno já tem PIN. Peça ao professor para apagá-lo.", 409)
        con.execute(
            "UPDATE alunos SET pin_hash = ?, tentativas_erradas = 0 WHERE id = ?",
            (seguranca.gerar_hash(pin), aluno["id"]),
        )


# ------------------------------------------------------------------- sessões

def _fechar_sessao(con, sessao, saida: str, tipo: str, motivo: str) -> None:
    con.execute(
        "UPDATE sessoes SET saida = ?, tipo_encerramento = ?, motivo_encerramento = ? WHERE id = ?",
        (saida, tipo, motivo, sessao["id"]),
    )
    cadeia.anexar(
        con, "registros_sessao",
        sessao_id=sessao["id"], tipo="saida", horario=saida,
        aluno_id=sessao["aluno_id"], maquina_id=sessao["maquina_id"],
        tipo_encerramento=tipo, motivo_encerramento=motivo,
    )


def encerrar_sessoes_sem_sinal(con, agora) -> int:
    """Fecha como 'sem aviso' as sessões sem sinal há mais de 3 minutos.

    A saída gravada é o horário do último sinal, não o de agora.
    """
    limite = para_texto(agora - LIMITE_SEM_SINAL)
    with transacao(con):
        vencidas = con.execute(
            "SELECT * FROM sessoes WHERE saida IS NULL AND ultimo_sinal < ? ORDER BY id", (limite,)
        ).fetchall()
        for sessao in vencidas:
            _fechar_sessao(con, sessao, sessao["ultimo_sinal"], "sem_aviso", MOTIVO_SEM_SINAL)
    return len(vencidas)


def login_aluno(con, agora, maquina, nome, sala, pin) -> int:
    """Confere o PIN e abre a sessão. Devolve o id da sessão."""
    _validar_pin(pin)
    erro = None
    sessao_id = None
    with transacao(con):
        aluno = _aluno_por_nome_sala(con, nome, sala)
        if aluno["bloqueado"]:
            raise ErroRegra("aluno_bloqueado", "Aluno bloqueado por PINs errados. Chame o professor.", 403)
        if aluno["pin_hash"] is None:
            raise ErroRegra("pin_nao_cadastrado", "Este aluno ainda não cadastrou o PIN.", 409)

        if not seguranca.conferir_hash(pin, aluno["pin_hash"]):
            # A tentativa errada precisa ser gravada; por isso o erro só é
            # lançado depois do COMMIT, fora do bloco da transação.
            tentativas = aluno["tentativas_erradas"] + 1
            bloqueou = tentativas >= MAXIMO_PINS_ERRADOS
            con.execute(
                "UPDATE alunos SET tentativas_erradas = ?, bloqueado = ? WHERE id = ?",
                (tentativas, int(bloqueou), aluno["id"]),
            )
            if bloqueou:
                erro = ErroRegra("aluno_bloqueado",
                                 "PIN errado 5 vezes seguidas. Aluno bloqueado; chame o professor.", 403)
            else:
                erro = ErroRegra("pin_incorreto", "PIN incorreto.", 401,
                                 tentativas_restantes=MAXIMO_PINS_ERRADOS - tentativas)
        else:
            con.execute("UPDATE alunos SET tentativas_erradas = 0 WHERE id = ?", (aluno["id"],))
            abertas = con.execute(
                "SELECT * FROM sessoes WHERE saida IS NULL AND (maquina_id = ? OR aluno_id = ?) ORDER BY id",
                (maquina["id"], aluno["id"]),
            ).fetchall()
            for sessao in abertas:
                motivo = (MOTIVO_NOVO_LOGIN_MAQUINA if sessao["maquina_id"] == maquina["id"]
                          else MOTIVO_NOVO_LOGIN_ALUNO)
                _fechar_sessao(con, sessao, sessao["ultimo_sinal"], "sem_aviso", motivo)

            entrada = para_texto(agora)
            cursor = con.execute(
                "INSERT INTO sessoes (aluno_id, maquina_id, entrada, ultimo_sinal) VALUES (?, ?, ?, ?)",
                (aluno["id"], maquina["id"], entrada, entrada),
            )
            sessao_id = cursor.lastrowid
            cadeia.anexar(con, "registros_sessao", sessao_id=sessao_id, tipo="entrada", horario=entrada,
                          aluno_id=aluno["id"], maquina_id=maquina["id"])
    if erro:
        raise erro
    return sessao_id


def _sessao_aberta_da_maquina(con, maquina, sessao_id) -> sqlite3.Row:
    sessao = con.execute(
        "SELECT * FROM sessoes WHERE id = ? AND maquina_id = ?", (sessao_id, maquina["id"])
    ).fetchone()
    if sessao is None:
        raise ErroRegra("sessao_nao_encontrada", "Sessão não encontrada nesta máquina.", 404)
    if sessao["saida"] is not None:
        raise ErroRegra("sessao_encerrada", "Esta sessão já foi encerrada.", 409,
                        tipo_encerramento=sessao["tipo_encerramento"],
                        motivo_encerramento=sessao["motivo_encerramento"])
    return sessao


def registrar_sinal(con, agora, maquina, sessao_id) -> None:
    with transacao(con):
        sessao = _sessao_aberta_da_maquina(con, maquina, sessao_id)
        horario = para_texto(agora)
        con.execute("UPDATE sessoes SET ultimo_sinal = ? WHERE id = ?", (horario, sessao["id"]))
        cadeia.anexar(con, "registros_sessao", sessao_id=sessao["id"], tipo="sinal", horario=horario,
                      aluno_id=sessao["aluno_id"], maquina_id=sessao["maquina_id"])


def encerrar_sessao(con, agora, maquina, sessao_id) -> None:
    with transacao(con):
        sessao = _sessao_aberta_da_maquina(con, maquina, sessao_id)
        _fechar_sessao(con, sessao, para_texto(agora), "normal", MOTIVO_NORMAL)


def sessoes_com_pin_compartilhado(con) -> list[sqlite3.Row]:
    """Sessões fechadas porque o mesmo aluno entrou em outra máquina."""
    return con.execute(
        """
        SELECT s.id, s.entrada, s.saida, a.nome, a.sala, m.nome AS maquina
          FROM sessoes s
          JOIN alunos a ON a.id = s.aluno_id
          JOIN maquinas m ON m.id = s.maquina_id
         WHERE s.motivo_encerramento = ?
         ORDER BY s.entrada DESC
        """,
        (MOTIVO_NOVO_LOGIN_ALUNO,),
    ).fetchall()


# ------------------------------------------------------------------- eventos

def registrar_evento(con, agora, maquina_id, codigo, horario_maquina=None, detalhes=None) -> int:
    """Grava um evento do Windows na cadeia. A API que usa isto vem no módulo 4."""
    with transacao(con):
        return cadeia.anexar(
            con, "eventos",
            recebido_em=para_texto(agora), maquina_id=maquina_id, codigo=int(codigo),
            horario_maquina=horario_maquina,
            detalhes=json.dumps(detalhes, ensure_ascii=False, sort_keys=True) if detalhes else None,
        )
