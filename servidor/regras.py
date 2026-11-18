"""Regras de negócio do servidor.

Cada função recebe a conexão e o horário atual (`agora`, em UTC). Receber o
horário de fora, em vez de ler o relógio aqui dentro, deixa os testes
simularem "3 minutos depois" sem esperar 3 minutos.

Conferências de PIN e senha (lentas de propósito, ~100 ms) são feitas FORA da
transação de escrita. Assim, 30 logins quase juntos não ficam numa fila
esperando cada um terminar o seu PBKDF2 com o banco travado.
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
from .banco import de_texto, gravar_valor, obter_valor, para_texto, transacao
from .configuracao import Configuracao

TAMANHO_MINIMO_SENHA_PROFESSOR = 8
TAMANHO_MINIMO_SENHA_ADM = 12
MAXIMO_PINS_ERRADOS = 5
DURACAO_BLOQUEIO_ALUNO = timedelta(minutes=15)
MAXIMO_SENHAS_ERRADAS = 5
DURACAO_BLOQUEIO_SENHA = timedelta(minutes=15)
DURACAO_LIBERACAO = timedelta(minutes=30)
LIMITE_SEM_SINAL = timedelta(minutes=3)
CARENCIA_AO_LIGAR = timedelta(minutes=3)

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


class ErroBloqueioTemporario(ErroRegra):
    pass


def _minutos_ate(agora, bloqueado_ate: str) -> int:
    segundos = (de_texto(bloqueado_ate) - agora).total_seconds()
    return max(1, -(-int(segundos) // 60))  # arredonda para cima: 14min01s -> 15 min


def _bloqueado(linha, agora) -> bool:
    return bool(linha["bloqueado_ate"]) and agora < de_texto(linha["bloqueado_ate"])


def dados_nao_conferem() -> ErroRegra:
    """Resposta única para nome/sala inexistentes e PIN errado.

    Mesma mensagem, mesmo código e mesmo status: quem tenta não descobre
    se errou o nome, a sala ou o PIN.
    """
    return ErroRegra("dados_nao_conferem", "Dados não conferem.", 401)


# ------------------------------------------------------------ normalização

def _sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def chave_nome(texto) -> str:
    """'  JOÃO  da Silva ' -> 'joao da silva'."""
    return " ".join(_sem_acento(texto or "").casefold().split())


# º, ª e ° saem ANTES de tirar acentos: a normalização Unicode transformaria
# "º" em "o" e "ª" em "a", e "2º B" viraria "2ob".
_SALA_IGNORAR_ANTES = str.maketrans("", "", "ºª°")
_SALA_IGNORAR_DEPOIS = re.compile(r"[\s\-‐‑–—]+")


def chave_sala(texto) -> str:
    """'2º B', '2b', '2-B' e '2 º b' -> '2b'."""
    texto = (texto or "").translate(_SALA_IGNORAR_ANTES)
    return _SALA_IGNORAR_DEPOIS.sub("", _sem_acento(texto).casefold())


def _limpar(texto) -> str:
    return " ".join((texto or "").split())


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


# ---------------------------------------------- senhas com bloqueio temporário

def _conferir_senha_com_limite(con, agora, tabela, linha, senha, ator_tipo, alvo) -> bool:
    """Confere a senha de um professor ou do adm, contando erros seguidos.

    5 erros seguidos bloqueiam por 15 minutos. Passado o prazo, a contagem
    recomeça do zero: o bloqueio nunca é permanente. Toda tentativa errada,
    e toda tentativa durante o bloqueio, vai para a auditoria.
    """
    if _bloqueado(linha, agora):
        # Gasta o mesmo tempo de uma conferência: pelo tempo de resposta, não
        # dá para saber se o usuário está bloqueado.
        seguranca.gastar_tempo_como_conferencia(senha)
        with transacao(con):
            registrar_auditoria(con, agora, ator_tipo, linha["id"], "tentativa_durante_bloqueio", alvo,
                                {"bloqueado_ate": linha["bloqueado_ate"]})
        raise ErroBloqueioTemporario(
            "acesso_bloqueado_temporariamente",
            f"Muitas senhas erradas. Tente de novo em {_minutos_ate(agora, linha['bloqueado_ate'])} min.", 429,
            bloqueado_ate=linha["bloqueado_ate"])

    correta = seguranca.conferir_hash(senha, linha["senha_hash"])
    with transacao(con):
        if correta:
            con.execute(f"UPDATE {tabela} SET erros_seguidos = 0, bloqueado_ate = NULL WHERE id = ?",
                        (linha["id"],))
            return True
        # Se havia um bloqueio já vencido, a contagem recomeça.
        atual = con.execute(f"SELECT erros_seguidos, bloqueado_ate FROM {tabela} WHERE id = ?",
                            (linha["id"],)).fetchone()
        erros = 0 if atual["bloqueado_ate"] else atual["erros_seguidos"]
        erros += 1
        bloqueia = erros >= MAXIMO_SENHAS_ERRADAS
        bloqueado_ate = para_texto(agora + DURACAO_BLOQUEIO_SENHA) if bloqueia else None
        con.execute(f"UPDATE {tabela} SET erros_seguidos = ?, bloqueado_ate = ? WHERE id = ?",
                    (0 if bloqueia else erros, bloqueado_ate, linha["id"]))
        registrar_auditoria(con, agora, ator_tipo, linha["id"], "senha_errada", alvo,
                            {"erros_seguidos": erros, "bloqueado_ate": bloqueado_ate})
    return False


# ---------------------------------------------------------------------- adm

def existe_adm(con) -> bool:
    return con.execute("SELECT 1 FROM adm WHERE id = 1").fetchone() is not None


def criar_adm(con, agora, senha: str) -> None:
    if len(senha) < TAMANHO_MINIMO_SENHA_ADM:
        raise ErroRegra("senha_curta", f"A senha do adm precisa ter pelo menos {TAMANHO_MINIMO_SENHA_ADM} caracteres.")
    senha_hash = seguranca.gerar_hash(senha)
    with transacao(con):
        if existe_adm(con):
            raise ErroRegra("adm_ja_existe", "O adm já foi criado.", 409)
        con.execute("INSERT INTO adm (id, senha_hash, criado_em) VALUES (1, ?, ?)",
                    (senha_hash, para_texto(agora)))
        registrar_auditoria(con, agora, "adm", 1, "criar_adm")


def exigir_adm(con, agora, senha: str, contexto: str = "adm") -> None:
    """Confere a senha do adm (com o limite de erros). `contexto` diz de onde veio."""
    linha = con.execute("SELECT * FROM adm WHERE id = 1").fetchone()
    if linha is None:
        seguranca.gastar_tempo_como_conferencia(senha)
        raise ErroRegra("adm_inexistente", "O adm ainda não foi criado.", 401)
    if not _conferir_senha_com_limite(con, agora, "adm", linha, senha, "adm", contexto):
        raise ErroRegra("senha_adm_incorreta", "Senha do adm incorreta.", 401)


def trocar_senha_adm(con, agora, senha_atual: str, senha_nova: str) -> None:
    exigir_adm(con, agora, senha_atual, "trocar_senha_adm")
    if len(senha_nova) < TAMANHO_MINIMO_SENHA_ADM:
        raise ErroRegra("senha_curta", f"A senha do adm precisa ter pelo menos {TAMANHO_MINIMO_SENHA_ADM} caracteres.")
    if senha_nova == senha_atual:
        raise ErroRegra("senha_igual", "A senha nova é igual à atual.")
    senha_hash = seguranca.gerar_hash(senha_nova)
    with transacao(con):
        con.execute("UPDATE adm SET senha_hash = ?, erros_seguidos = 0, bloqueado_ate = NULL WHERE id = 1",
                    (senha_hash,))
        registrar_auditoria(con, agora, "adm", 1, "trocar_senha_adm")


# --------------------------------------------------------------- professores

def criar_professor(con, agora, senha_adm, usuario, nome, senha) -> int:
    exigir_adm(con, agora, senha_adm, "criar_professor")
    usuario = usuario.strip()
    nome = _limpar(nome)
    if not usuario or not nome:
        raise ErroRegra("dados_incompletos", "Informe usuário e nome.")
    if len(senha) < TAMANHO_MINIMO_SENHA_PROFESSOR:
        raise ErroRegra(
            "senha_curta",
            f"A senha do professor precisa ter pelo menos {TAMANHO_MINIMO_SENHA_PROFESSOR} caracteres.",
        )
    senha_hash = seguranca.gerar_hash(senha)
    with transacao(con):
        if con.execute("SELECT 1 FROM professores WHERE usuario = ?", (usuario,)).fetchone():
            raise ErroRegra("usuario_ja_existe", f"Já existe o usuário {usuario}.", 409)
        cursor = con.execute(
            "INSERT INTO professores (usuario, nome, senha_hash, criado_em) VALUES (?, ?, ?, ?)",
            (usuario, nome, senha_hash, para_texto(agora)),
        )
        registrar_auditoria(con, agora, "adm", 1, "criar_professor", f"professor:{usuario}", {"nome": nome})
    return cursor.lastrowid


def login_invalido() -> ErroRegra:
    return ErroRegra("login_invalido", "Usuário ou senha incorretos.", 401)


def autenticar_professor(con, agora, usuario, senha) -> sqlite3.Row:
    prof = con.execute("SELECT * FROM professores WHERE usuario = ?", (usuario,)).fetchone()
    if prof is None:
        seguranca.gastar_tempo_como_conferencia(senha)
        with transacao(con):
            registrar_auditoria(con, agora, "professor", None, "senha_errada", f"usuario:{usuario[:80]}",
                                {"usuario_inexistente": True})
        raise login_invalido()
    try:
        correta = _conferir_senha_com_limite(con, agora, "professores", prof, senha, "professor", "login")
    except ErroBloqueioTemporario:
        # Mesma resposta de usuário inexistente e senha errada: quem tenta não
        # descobre que o usuário existe. A auditoria registra o bloqueio.
        raise login_invalido()
    if not correta:
        raise login_invalido()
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
    sala_chave = chave_sala(sala)
    if not sala_chave or not con.execute("SELECT 1 FROM alunos WHERE sala_chave = ?", (sala_chave,)).fetchone():
        raise ErroRegra("sala_nao_encontrada", f"Não há alunos na sala {_limpar(sala)!r}.", 404)
    fim = agora + DURACAO_LIBERACAO
    with transacao(con):
        con.execute(
            "INSERT INTO liberacoes_cadastro (sala_chave, professor_id, inicio, fim) VALUES (?, ?, ?, ?)",
            (sala_chave, professor_id, para_texto(agora), para_texto(fim)),
        )
        registrar_auditoria(con, agora, "professor", professor_id, "liberar_cadastro_pin",
                            f"sala:{_limpar(sala)}", {"ate": para_texto(fim)})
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
        con.execute("UPDATE alunos SET bloqueado_ate = NULL, tentativas_erradas = 0 WHERE id = ?", (aluno_id,))
        registrar_auditoria(con, agora, "professor", professor_id, "desbloquear_aluno", _alvo_aluno(aluno),
                            {"estava_bloqueado": _bloqueado(aluno, agora)})


# ------------------------------------------------------------------ máquinas

def registrar_maquina(con, agora, senha_adm, nome, numero_fisico=None) -> str:
    """Cria a máquina e devolve o token. O token só é mostrado esta vez."""
    exigir_adm(con, agora, senha_adm, "registrar_maquina")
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


def _maquina_por_nome(con, nome) -> sqlite3.Row:
    maquina = con.execute("SELECT * FROM maquinas WHERE nome = ?", (nome,)).fetchone()
    if maquina is None:
        raise ErroRegra("maquina_nao_encontrada", f"Máquina {nome} não encontrada.", 404)
    return maquina


def revogar_maquina(con, agora, senha_adm, nome) -> None:
    """Invalida o token da máquina. Daí em diante, ela recebe recusa."""
    exigir_adm(con, agora, senha_adm, "revogar_maquina")
    with transacao(con):
        maquina = _maquina_por_nome(con, nome)
        if maquina["revogada_em"]:
            raise ErroRegra("maquina_ja_revogada", f"A máquina {nome} já foi revogada.", 409)
        con.execute("UPDATE maquinas SET revogada_em = ? WHERE id = ?", (para_texto(agora), maquina["id"]))
        registrar_auditoria(con, agora, "adm", 1, "revogar_maquina", f"maquina:{nome}",
                            {"numero_fisico": maquina["numero_fisico"]})


def reemitir_token(con, agora, senha_adm, nome) -> str:
    """Gera um token novo para uma máquina revogada e a reativa.

    Só vale para máquina revogada: assim, trocar o token é sempre um
    "revogar + reemitir", e o token antigo para de valer antes.
    """
    exigir_adm(con, agora, senha_adm, "reemitir_token")
    token = seguranca.gerar_token()
    with transacao(con):
        maquina = _maquina_por_nome(con, nome)
        if not maquina["revogada_em"]:
            raise ErroRegra("maquina_nao_revogada",
                            f"A máquina {nome} está ativa. Revogue-a antes de reemitir o token.", 409)
        con.execute("UPDATE maquinas SET token_hash = ?, revogada_em = NULL WHERE id = ?",
                    (seguranca.hash_token(token), maquina["id"]))
        registrar_auditoria(con, agora, "adm", 1, "reemitir_token", f"maquina:{nome}",
                            {"revogada_em": maquina["revogada_em"], "numero_fisico": maquina["numero_fisico"]})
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
    exigir_adm(con, agora, senha_adm, "alterar_numero_fisico")
    numero_fisico = (numero_fisico or "").strip() or None
    with transacao(con):
        maquina = _maquina_por_nome(con, nome_maquina)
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
    if maquina["revogada_em"]:
        raise ErroRegra("maquina_revogada", "Esta máquina foi revogada pelo adm.", 401)
    return maquina


def desbloqueio_maquina_pelo_adm(con, agora, maquina, senha) -> None:
    exigir_adm(con, agora, senha, f"desbloquear_maquina:{maquina['nome']}")
    with transacao(con):
        registrar_auditoria(con, agora, "adm", 1, "desbloquear_maquina", f"maquina:{maquina['nome']}",
                            {"numero_fisico": maquina["numero_fisico"]})


# -------------------------------------------------------------------- alunos

def importar_alunos(con, agora, senha_adm, arquivo: str | Path) -> dict:
    """Importa nome e sala de um CSV. Só adiciona quem ainda não existe.

    "Já existe" = mesmo nome e mesma sala depois de normalizados (assim,
    "Ana Souza; 2º B" e "ana souza; 2B" são a mesma pessoa).
    Aceita vírgula ou ponto e vírgula (o Excel em português salva com ";").
    Se qualquer linha estiver incompleta, nada é importado.
    """
    exigir_adm(con, agora, senha_adm, "importar_alunos")
    texto = Path(arquivo).read_text(encoding="utf-8-sig")
    primeira = texto.splitlines()[0] if texto.strip() else ""
    separador = ";" if primeira.count(";") > primeira.count(",") else ","
    leitor = csv.DictReader(io.StringIO(texto), delimiter=separador)
    colunas = {(c or "").strip().lower(): c for c in (leitor.fieldnames or [])}
    if "nome" not in colunas or "sala" not in colunas:
        raise ErroRegra("csv_sem_colunas", "O CSV precisa das colunas 'nome' e 'sala'.")

    linhas = {}
    for numero, linha in enumerate(leitor, start=2):
        nome, sala = _limpar(linha.get(colunas["nome"])), _limpar(linha.get(colunas["sala"]))
        if not nome and not sala:
            continue
        if not chave_nome(nome) or not chave_sala(sala):
            raise ErroRegra("csv_linha_incompleta", f"Linha {numero}: falta nome ou sala. Nada foi importado.")
        linhas.setdefault((chave_nome(nome), chave_sala(sala)), (nome, sala))  # repetidas contam uma vez

    adicionados, ja_existiam = 0, 0
    with transacao(con):
        for (n_chave, s_chave), (nome, sala) in linhas.items():
            cursor = con.execute(
                "INSERT OR IGNORE INTO alunos (nome, sala, nome_chave, sala_chave, criado_em) VALUES (?, ?, ?, ?, ?)",
                (nome, sala, n_chave, s_chave, para_texto(agora)),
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
    """Mesmo nome (normalizado) em salas diferentes."""
    grupos: dict[str, list] = {}
    for aluno in con.execute("SELECT id, nome, sala, nome_chave FROM alunos ORDER BY nome, sala"):
        grupos.setdefault(aluno["nome_chave"], []).append({k: aluno[k] for k in ("id", "nome", "sala")})
    return [
        {"nome": membros[0]["nome"], "alunos": membros}
        for membros in grupos.values()
        if len(membros) > 1
    ]


def _buscar_aluno(con, nome, sala) -> sqlite3.Row | None:
    return con.execute(
        "SELECT * FROM alunos WHERE nome_chave = ? AND sala_chave = ?", (chave_nome(nome), chave_sala(sala))
    ).fetchone()


def _validar_pin(pin) -> str:
    if not isinstance(pin, str) or not _PIN_VALIDO.fullmatch(pin):
        raise ErroRegra("pin_invalido", "O PIN precisa ter exatamente 4 dígitos.")
    return pin


def sala_liberada(con, agora, sala_chave) -> bool:
    momento = para_texto(agora)
    return con.execute(
        "SELECT 1 FROM liberacoes_cadastro WHERE sala_chave = ? AND inicio <= ? AND fim > ?",
        (sala_chave, momento, momento),
    ).fetchone() is not None


def cadastrar_pin(con, agora, cfg: Configuracao, nome, sala, pin, confirmacao) -> None:
    _validar_pin(pin)
    if pin != confirmacao:
        raise ErroRegra("pin_nao_confere", "Os dois PINs digitados são diferentes.")
    # A liberação é da sala (não revela nomes), por isso vem antes.
    if not sala_liberada(con, agora, chave_sala(sala)):
        raise ErroRegra("cadastro_nao_liberado", "O cadastro de PIN desta sala não está liberado.", 403)
    # O hash é calculado sempre, antes de procurar o aluno: assim a resposta
    # leva o mesmo tempo exista o nome ou não.
    pin_hash = seguranca.gerar_hash_pin(pin, cfg.pepper, cfg.iteracoes_pin)
    with transacao(con):
        aluno = _buscar_aluno(con, nome, sala)
        if aluno is None:
            raise dados_nao_conferem()
        if aluno["pin_hash"] is not None:
            raise ErroRegra("pin_ja_cadastrado",
                            "Este aluno já tem PIN. Peça ao professor para apagá-lo.", 409)
        con.execute("UPDATE alunos SET pin_hash = ?, tentativas_erradas = 0 WHERE id = ?",
                    (pin_hash, aluno["id"]))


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


def marcar_inicio_do_servidor(con, agora) -> None:
    gravar_valor(con, "servidor_iniciado_em", para_texto(agora))


def em_carencia(con, agora) -> bool:
    """Nos 3 primeiros minutos depois que o servidor liga, ninguém é encerrado
    por falta de sinal: os notebooks precisam de tempo para voltar a falar
    com ele (e esvaziar a fila) depois de uma queda."""
    iniciado = obter_valor(con, "servidor_iniciado_em")
    return bool(iniciado) and agora < de_texto(iniciado) + CARENCIA_AO_LIGAR


def encerrar_sessoes_sem_sinal(con, agora) -> int:
    """Fecha como 'sem aviso' as sessões sem sinal há mais de 3 minutos.

    A saída gravada é o horário do último sinal, não o de agora.
    """
    if em_carencia(con, agora):
        return 0
    limite = para_texto(agora - LIMITE_SEM_SINAL)
    consulta = "SELECT * FROM sessoes WHERE saida IS NULL AND ultimo_sinal < ? ORDER BY id"
    # Primeiro olha sem travar: quase sempre não há nada a fechar.
    if not con.execute(consulta, (limite,)).fetchone():
        return 0
    with transacao(con):
        vencidas = con.execute(consulta, (limite,)).fetchall()
        for sessao in vencidas:
            _fechar_sessao(con, sessao, sessao["ultimo_sinal"], "sem_aviso", MOTIVO_SEM_SINAL)
    return len(vencidas)


def _erro_aluno_bloqueado(agora, bloqueado_ate: str) -> ErroRegra:
    minutos = _minutos_ate(agora, bloqueado_ate)
    return ErroRegra("aluno_bloqueado",
                     f"PIN errado 5 vezes seguidas. Aluno bloqueado por {minutos} min; o professor pode liberar antes.",
                     403, bloqueado_ate=bloqueado_ate)


def _alvo_tentativa(aluno, maquina) -> str:
    return f"{_alvo_aluno(aluno)} na maquina:{maquina['nome']}"


def login_aluno(con, agora, cfg: Configuracao, maquina, nome, sala, pin) -> int:
    """Confere o PIN e abre a sessão. Devolve o id da sessão.

    5 PINs errados seguidos bloqueiam o aluno por 15 minutos (o professor
    pode liberar antes). Cada tentativa errada vai para a auditoria com a
    máquina de onde veio: se alguém bloquear um colega de propósito, dá para
    saber em qual notebook e quando.
    """
    _validar_pin(pin)
    aluno = _buscar_aluno(con, nome, sala)
    if aluno is None:
        seguranca.gastar_tempo_como_conferencia_pin(pin, cfg.pepper, cfg.iteracoes_pin)
        raise dados_nao_conferem()
    if _bloqueado(aluno, agora):
        with transacao(con):
            registrar_auditoria(con, agora, "maquina", maquina["id"], "pin_durante_bloqueio",
                                _alvo_tentativa(aluno, maquina),
                                {"maquina": maquina["nome"], "bloqueado_ate": aluno["bloqueado_ate"]})
        raise _erro_aluno_bloqueado(agora, aluno["bloqueado_ate"])
    if aluno["pin_hash"] is None:
        raise ErroRegra("pin_nao_cadastrado", "Este aluno ainda não cadastrou o PIN.", 409)

    correto = seguranca.conferir_hash_pin(pin, cfg.pepper, aluno["pin_hash"])  # fora da transação

    erro = None
    sessao_id = None
    with transacao(con):
        # Relê dentro da transação: outro login pode ter mudado o aluno
        # enquanto o PIN era conferido.
        atual = con.execute("SELECT * FROM alunos WHERE id = ?", (aluno["id"],)).fetchone()
        if atual["pin_hash"] != aluno["pin_hash"]:
            raise dados_nao_conferem()  # o PIN foi apagado/trocado no meio do caminho
        if _bloqueado(atual, agora):
            raise _erro_aluno_bloqueado(agora, atual["bloqueado_ate"])

        if not correto:
            # Bloqueio vencido: a contagem recomeça do zero.
            erros = (0 if atual["bloqueado_ate"] else atual["tentativas_erradas"]) + 1
            bloqueia = erros >= MAXIMO_PINS_ERRADOS
            bloqueado_ate = para_texto(agora + DURACAO_BLOQUEIO_ALUNO) if bloqueia else None
            con.execute("UPDATE alunos SET tentativas_erradas = ?, bloqueado_ate = ? WHERE id = ?",
                        (0 if bloqueia else erros, bloqueado_ate, aluno["id"]))
            registrar_auditoria(con, agora, "maquina", maquina["id"], "pin_errado",
                                _alvo_tentativa(aluno, maquina),
                                {"maquina": maquina["nome"], "erros_seguidos": erros,
                                 "bloqueado_ate": bloqueado_ate})
            # O erro só é lançado depois do COMMIT, fora do bloco, para a
            # tentativa errada ficar gravada.
            erro = _erro_aluno_bloqueado(agora, bloqueado_ate) if bloqueia else dados_nao_conferem()
        else:
            con.execute("UPDATE alunos SET tentativas_erradas = 0, bloqueado_ate = NULL WHERE id = ?",
                        (aluno["id"],))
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
