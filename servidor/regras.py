"""Regras de negócio do servidor.

Cada função recebe a conexão e o horário atual (`agora`, em UTC). Receber o
horário de fora, em vez de ler o relógio aqui dentro, deixa os testes
simularem "3 minutos depois" sem esperar 3 minutos.

Conferências de PIN e senha (lentas de propósito, ~100 ms) são feitas FORA da
transação de escrita. Assim, 30 logins quase juntos não ficam numa fila
esperando cada um terminar o seu PBKDF2 com o banco travado.
"""

import csv
import hashlib
import io
import json
import hmac
import math
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import cadeia, seguranca
from .banco import FUSO_TELA, de_texto, gravar_valor, obter_valor, para_texto, transacao
from .configuracao import DOMINIOS_PADRAO, Configuracao

TAMANHO_MINIMO_SENHA_PROFESSOR = 10  # sem bloqueio por erros, a senha é a defesa
TAMANHO_MINIMO_SENHA_ADM = 12
MAXIMO_PINS_ERRADOS = 5
ESPERA_DEPOIS_DE_ERROS = timedelta(seconds=30)
LIMITE_DIFERENCA_RELOGIO = timedelta(minutes=5)
DURACAO_LIBERACAO = timedelta(minutes=30)
LIMITE_SEM_SINAL = timedelta(minutes=3)
CARENCIA_AO_LIGAR = timedelta(minutes=3)

# Motivos de encerramento (gravados como código, para consulta fácil).
MOTIVO_NORMAL = "encerrado_no_notebook"
MOTIVO_SEM_SINAL = "sem_sinal_por_mais_de_3_minutos"
MOTIVO_INATIVIDADE = "encerrada_por_inatividade"
MOTIVO_NOVO_LOGIN_MAQUINA = "novo_login_na_mesma_maquina"
MOTIVO_NOVO_LOGIN_ALUNO = "novo_login_do_aluno_em_outra_maquina"
MOTIVO_TEMPO_MAXIMO = "tempo_maximo_de_50_minutos"
MOTIVO_PELO_PAINEL = "mandado_ao_login_pelo_painel"

DESCRICAO_MOTIVO = {
    MOTIVO_NORMAL: "encerrado no notebook",
    MOTIVO_SEM_SINAL: "sem sinal por mais de 3 minutos",
    MOTIVO_INATIVIDADE: "encerrada por inatividade",
    MOTIVO_NOVO_LOGIN_MAQUINA: "novo login na mesma máquina",
    MOTIVO_NOVO_LOGIN_ALUNO: "novo login do aluno em outra máquina",
    MOTIVO_TEMPO_MAXIMO: "50 minutos de sessão: login de novo",
    MOTIVO_PELO_PAINEL: "mandado ao login pelo painel",
}
# O que o notebook manda no encerramento -> motivo gravado.
MOTIVOS_DO_NOTEBOOK = {"tempo_maximo": MOTIVO_TEMPO_MAXIMO, "painel": MOTIVO_PELO_PAINEL}

_PIN_VALIDO = re.compile(r"[0-9]{4}")


class ErroRegra(Exception):
    """Recusa prevista pelas regras. `codigo` vai na resposta da API."""

    def __init__(self, codigo: str, mensagem: str, status: int = 400, **extras):
        super().__init__(mensagem)
        self.codigo = codigo
        self.mensagem = mensagem
        self.status = status
        self.extras = extras


MENSAGEM_ALUNO_DESATIVADO = "Este cadastro foi desativado. Fale com o responsável."


def aluno_desativado() -> ErroRegra:
    """Só para quem já tinha sessão aberta; no login, desativado = não cadastrado."""
    return ErroRegra("acesso_nao_autorizado", MENSAGEM_ALUNO_DESATIVADO, 403)


def dados_nao_conferem() -> ErroRegra:
    """Resposta para PIN errado de um aluno cadastrado."""
    return ErroRegra("dados_nao_conferem", "Dados não conferem.", 401)


MENSAGEM_ACESSO_NAO_AUTORIZADO = ("Acesso não autorizado: este e-mail não está cadastrado nesta turma. "
                                  "Confira a turma e o e-mail ou fale com o professor.")


def recusar_acesso_nao_autorizado(con, agora, maquina, email, turma, momento: "Momento | None" = None,
                                  etapa: str = "login") -> ErroRegra:
    """E-mail ou turma não cadastrados: recusa limpa (não é sessão suspeita).

    Regra geral: cadastrado = pode; não cadastrado = recusado. A recusa vai
    para a auditoria com o que foi digitado, a máquina e a hora. Devolve o
    erro para quem chamou lançar (depois do COMMIT).
    """
    email = _limpar(email if isinstance(email, str) else "")[:TAMANHO_MAXIMO_EMAIL]
    turma = _limpar(turma if isinstance(turma, str) else "")[:40]
    horario = momento.horario if momento is not None else agora
    with transacao(con):
        registrar_auditoria(
            con, agora, "maquina", maquina["id"] if maquina is not None else None, ACAO_ACESSO_NAO_AUTORIZADO,
            f"maquina:{maquina['nome']}" if maquina is not None else None,
            {"email_digitado": email, "turma_digitada": turma, "etapa": etapa,
             "maquina": maquina["nome"] if maquina is not None else None,
             "numero_fisico": maquina["numero_fisico"] if maquina is not None else None,
             "horario": para_texto(horario)})
    return ErroRegra("acesso_nao_autorizado", MENSAGEM_ACESSO_NAO_AUTORIZADO, 403)


ACAO_ACESSO_NAO_AUTORIZADO = "acesso_nao_autorizado"


# ------------------------------------------------------------ normalização

def _sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def chave_nome(texto) -> str:
    """'  JOÃO  da Silva ' -> 'joao da silva'."""
    return " ".join(_sem_acento(texto or "").casefold().split())


# º, ª e ° saem ANTES de tirar acentos: a normalização Unicode transformaria
# "º" em "o" e "ª" em "a", e "2º B" viraria "2ob".
_TURMA_IGNORAR_ANTES = str.maketrans("", "", "ºª°")
_TURMA_IGNORAR_DEPOIS = re.compile(r"[\s\-‐‑–—]+")


def chave_turma(texto) -> str:
    """'2º DS', '2ds', '2-DS' e '2 º ds' -> '2ds'."""
    texto = (texto if isinstance(texto, str) else "").translate(_TURMA_IGNORAR_ANTES)
    return _TURMA_IGNORAR_DEPOIS.sub("", _sem_acento(texto).casefold())


TAMANHO_MAXIMO_EMAIL = 254
_EMAIL_VALIDO = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+")


def chave_email(texto) -> str:
    """'  Ana.Souza@Escola.BR ' -> 'ana.souza@escola.br'."""
    return (texto if isinstance(texto, str) else "").strip().lower()


def dominio_aceito(email: str, dominios=None) -> bool:
    """`dominios` vem do servidor.json; sem ele, vale o padrão (nunca "qualquer um")."""
    return email.rpartition("@")[2] in (dominios or DOMINIOS_PADRAO)


def _lista_de_dominios(dominios) -> str:
    return " ou ".join("@" + d for d in (dominios or DOMINIOS_PADRAO))


def email_valido(email: str) -> bool:
    """Só ASCII: nem acento, nem letra parecida de outro alfabeto."""
    return len(email) <= TAMANHO_MAXIMO_EMAIL and _EMAIL_VALIDO.fullmatch(email) is not None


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


# -------------------------------------------------------------------- senhas

def _conferir_senha(con, agora, linha, senha, ator_tipo, alvo) -> bool:
    """Confere a senha de um professor ou do adm. Toda errada vai para a auditoria.

    Não há bloqueio por erros: bloqueio é para segredo fraco (o PIN). Aqui a
    defesa é a senha forte e o limite de tentativas da rede (limites.py).
    """
    if seguranca.conferir_hash(senha, linha["senha_hash"]):
        return True
    with transacao(con):
        registrar_auditoria(con, agora, ator_tipo, linha["id"], "senha_errada", alvo)
    return False


# ---------------------------------------------------------------------- adm

def hash_senha_adm(con) -> str:
    """Só para o painel perceber que a senha mudou. Nunca sai do servidor."""
    linha = con.execute("SELECT senha_hash FROM adm WHERE id = 1").fetchone()
    if linha is None:
        raise ErroRegra("adm_inexistente", "O adm ainda não foi criado.", 404)
    return linha["senha_hash"]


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


class _AdmAutenticado:
    """Marca usada pelo painel: o adm já entrou com a senha, na sessão dele.

    Não é uma string: nada que chegue por HTTP consegue se passar por ela.
    """

    def __repr__(self):
        return "ADM_AUTENTICADO"


ADM_AUTENTICADO = _AdmAutenticado()
USUARIO_ADM = "adm"  # reservado: é o nome com que o adm entra no painel


def exigir_adm(con, agora, senha, contexto: str = "adm") -> None:
    """Confere a senha do adm. `contexto` diz de onde veio.

    No painel, o adm já autenticado passa ADM_AUTENTICADO no lugar da senha.
    """
    if senha is ADM_AUTENTICADO:
        if not existe_adm(con):
            raise ErroRegra("adm_inexistente", "O adm ainda não foi criado.", 401)
        return
    if not isinstance(senha, str):
        raise ErroRegra("senha_adm_incorreta", "Senha do adm incorreta.", 401)
    linha = con.execute("SELECT * FROM adm WHERE id = 1").fetchone()
    if linha is None:
        seguranca.gastar_tempo_como_conferencia(senha)
        raise ErroRegra("adm_inexistente", "O adm ainda não foi criado.", 401)
    if not _conferir_senha(con, agora, linha, senha, "adm", contexto):
        raise ErroRegra("senha_adm_incorreta", "Senha do adm incorreta.", 401)


def trocar_senha_adm(con, agora, senha_atual: str, senha_nova: str) -> None:
    exigir_adm(con, agora, senha_atual, "trocar_senha_adm")
    if len(senha_nova) < TAMANHO_MINIMO_SENHA_ADM:
        raise ErroRegra("senha_curta", f"A senha do adm precisa ter pelo menos {TAMANHO_MINIMO_SENHA_ADM} caracteres.")
    if senha_nova == senha_atual:
        raise ErroRegra("senha_igual", "A senha nova é igual à atual.")
    senha_hash = seguranca.gerar_hash(senha_nova)
    with transacao(con):
        con.execute("UPDATE adm SET senha_hash = ? WHERE id = 1", (senha_hash,))
        registrar_auditoria(con, agora, "adm", 1, "trocar_senha_adm")


# ---------------------------------------------------- professores e operadores

PAPEIS = ("professor", "operador")  # o adm fica fora: é único, em tabela própria


def criar_professor(con, agora, senha_adm, usuario, nome, senha, papel: str = "professor") -> int:
    """Cria um professor ou um operador (o leigo da sala dos PCs)."""
    if papel not in PAPEIS:
        raise ErroRegra("papel_invalido", "Escolha professor ou operador.")
    exigir_adm(con, agora, senha_adm, f"criar_{papel}")
    usuario = (usuario or "").strip()
    nome = _limpar(nome)
    if not usuario or not nome:
        raise ErroRegra("dados_incompletos", "Informe usuário e nome.")
    if usuario.casefold() == USUARIO_ADM:
        raise ErroRegra("usuario_reservado", f"O usuário {USUARIO_ADM!r} é reservado para o adm.")
    if len(senha) < TAMANHO_MINIMO_SENHA_PROFESSOR:
        raise ErroRegra(
            "senha_curta",
            f"A senha do {papel} precisa ter pelo menos {TAMANHO_MINIMO_SENHA_PROFESSOR} caracteres.",
        )
    senha_hash = seguranca.gerar_hash(senha)
    with transacao(con):
        if con.execute("SELECT 1 FROM professores WHERE usuario = ?", (usuario,)).fetchone():
            raise ErroRegra("usuario_ja_existe", f"Já existe o usuário {usuario}.", 409)
        cursor = con.execute(
            "INSERT INTO professores (usuario, nome, senha_hash, papel, criado_em) VALUES (?, ?, ?, ?, ?)",
            (usuario, nome, senha_hash, papel, para_texto(agora)),
        )
        registrar_auditoria(con, agora, "adm", 1, f"criar_{papel}", f"{papel}:{usuario}", {"nome": nome})
    return cursor.lastrowid


def _conferir_senha_nova(nova: str, atual: str, minimo: int) -> None:
    if len(nova) < minimo:
        raise ErroRegra("senha_curta", f"A senha nova precisa ter pelo menos {minimo} caracteres.")
    if nova == atual:
        raise ErroRegra("senha_igual", "A senha nova precisa ser diferente da atual.")


def trocar_senha_professor(con, agora, professor_id, senha_atual: str, senha_nova: str) -> None:
    """O professor troca a própria senha (obrigatório no primeiro acesso)."""
    prof = con.execute("SELECT * FROM professores WHERE id = ?", (professor_id,)).fetchone()
    if prof is None or not prof["ativo"]:
        raise ErroRegra("professor_inativo", "Este login foi desativado pelo adm.", 403)
    if not _conferir_senha(con, agora, prof, senha_atual, prof["papel"], "trocar_senha"):
        raise ErroRegra("senha_atual_incorreta", "A senha atual não confere.", 401)
    _conferir_senha_nova(senha_nova, senha_atual, TAMANHO_MINIMO_SENHA_PROFESSOR)
    if senha_nova.casefold() == prof["usuario"].casefold():
        raise ErroRegra("senha_fraca", "A senha não pode ser igual ao usuário.")
    senha_hash = seguranca.gerar_hash(senha_nova)
    with transacao(con):
        con.execute("UPDATE professores SET senha_hash = ?, trocar_senha = 0 WHERE id = ?", (senha_hash, professor_id))
        registrar_auditoria(con, agora, prof["papel"], professor_id, "trocar_senha",
                            detalhes={"primeiro_acesso": bool(prof["trocar_senha"])})


def redefinir_senha_professor(con, agora, senha_adm, professor_id, senha_inicial: str) -> None:
    """O adm define uma senha inicial nova (professor esqueceu ou ela vazou).
    O professor terá de trocá-la no próximo acesso."""
    exigir_adm(con, agora, senha_adm, "redefinir_senha_professor")
    if len(senha_inicial) < TAMANHO_MINIMO_SENHA_PROFESSOR:
        raise ErroRegra("senha_curta", f"A senha inicial precisa ter pelo menos {TAMANHO_MINIMO_SENHA_PROFESSOR} caracteres.")
    prof = _professor(con, professor_id)
    senha_hash = seguranca.gerar_hash(senha_inicial)
    with transacao(con):
        con.execute("UPDATE professores SET senha_hash = ?, trocar_senha = 1 WHERE id = ?", (senha_hash, professor_id))
        registrar_auditoria(con, agora, "adm", 1, "redefinir_senha_professor",
                            f"{prof['papel']}:{prof['usuario']}")


def definir_professor_ativo(con, agora, senha_adm, professor_id, ativo: bool) -> None:
    exigir_adm(con, agora, senha_adm, "ativar_professor" if ativo else "desativar_professor")
    prof = _professor(con, professor_id)
    with transacao(con):
        con.execute("UPDATE professores SET ativo = ? WHERE id = ?", (int(bool(ativo)), professor_id))
        registrar_auditoria(con, agora, "adm", 1, "ativar_professor" if ativo else "desativar_professor",
                            f"{prof['papel']}:{prof['usuario']}")


def _professor(con, professor_id) -> sqlite3.Row:
    prof = con.execute("SELECT * FROM professores WHERE id = ?", (professor_id,)).fetchone()
    if prof is None:
        raise ErroRegra("professor_nao_encontrado", "Professor não encontrado.", 404)
    return prof


def listar_professores(con, busca: str = "") -> list[sqlite3.Row]:
    linhas = con.execute("SELECT * FROM professores ORDER BY ativo DESC, nome").fetchall()
    chave = chave_nome(busca)
    if not chave:
        return linhas
    return [p for p in linhas if chave in chave_nome(p["nome"]) or chave in p["usuario"].casefold()]


def autenticar_adm(con, agora, senha) -> None:
    """Login do adm no painel (usuário fixo "adm")."""
    exigir_adm(con, agora, senha, "login_painel")
    with transacao(con):
        registrar_auditoria(con, agora, "adm", 1, "login_painel")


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
    # Mesma resposta de usuário inexistente: quem tenta não descobre que ele existe.
    if not _conferir_senha(con, agora, prof, senha, prof["papel"], "login"):
        raise login_invalido()
    if not prof["ativo"]:
        raise ErroRegra("professor_inativo", "Este login foi desativado pelo adm.", 403)
    with transacao(con):
        registrar_auditoria(con, agora, prof["papel"], prof["id"], "login")
    return prof


# Aluno sempre com o nome da turma: a["turma"].
SQL_ALUNO = "SELECT a.*, t.nome AS turma, t.chave AS turma_chave FROM alunos a JOIN turmas t ON t.id = a.turma_id"


def _aluno(con, aluno_id) -> sqlite3.Row:
    aluno = con.execute(SQL_ALUNO + " WHERE a.id = ?", (aluno_id,)).fetchone()
    if aluno is None:
        raise ErroRegra("aluno_nao_encontrado", "Aluno não encontrado.", 404)
    return aluno


def _alvo_aluno(aluno) -> str:
    return f"aluno:{aluno['id']} {aluno['nome']} ({aluno['turma']})"


def _ator(con, professor_id) -> tuple[str, int]:
    """Quem faz a ação: professor ou operador (id), ou o adm (None)."""
    return ("adm", 1) if professor_id is None else (_professor(con, professor_id)["papel"], professor_id)


def _recusar_operador(con, professor_id) -> None:
    """Além da tela: a própria regra recusa o que não é do operador."""
    if _ator(con, professor_id)[0] == "operador":
        raise ErroRegra("sem_permissao", "O operador não pode fazer isto. Peça a um professor ou ao adm.", 403)


def _gravar_liberacao(con, agora, professor_id, turma_id, aluno_id, acao, alvo) -> datetime:
    fim = agora + DURACAO_LIBERACAO
    with transacao(con):
        ator = _ator(con, professor_id)
        con.execute("INSERT INTO liberacoes_cadastro (turma_id, aluno_id, ator_tipo, professor_id, inicio, fim) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (turma_id, aluno_id, ator[0], professor_id, para_texto(agora), para_texto(fim)))
        registrar_auditoria(con, agora, *ator, acao, alvo, {"ate": para_texto(fim)})
    return fim


def _chave_liberacao_adm(turma_id) -> str:
    return f"liberacao_adm:turma:{turma_id}"


def liberar_cadastro(con, agora, professor_id, turma) -> datetime:
    """Cadastro INICIAL: a turma inteira, para quem nunca teve PIN.

    Professor, operador ou o adm (desde 09/12/2026). A do adm fica na tabela de
    configuração (a de liberações só aceita professor e operador) e na auditoria.
    """
    linha = buscar_turma(con, turma)
    if linha is None or not con.execute("SELECT 1 FROM alunos WHERE turma_id = ? AND ativo = 1",
                                        (linha["id"],)).fetchone():
        raise ErroRegra("turma_nao_encontrada", f"Não há alunos na turma {_limpar(turma)!r}.", 404)
    if professor_id is None:
        fim = agora + DURACAO_LIBERACAO
        with transacao(con):
            con.execute("INSERT INTO configuracao (chave, valor) VALUES (?, ?) "
                        "ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor",
                        (_chave_liberacao_adm(linha["id"]), para_texto(fim)))
            registrar_auditoria(con, agora, "adm", 1, "liberar_cadastro_pin", f"turma:{linha['nome']}",
                                {"ate": para_texto(fim)})
        return fim
    return _gravar_liberacao(con, agora, professor_id, linha["id"], None, "liberar_cadastro_pin",
                             f"turma:{linha['nome']}")


def apagar_pin(con, agora, professor_id, aluno_id) -> None:
    """"Excluir PIN" no painel (adm, professor ou operador). Já libera: o aluno cria
    outro na hora, em "Primeiro acesso", sem outra liberação. Na auditoria a ação
    continua gravada como "apagar_pin" (a chave entra no hash e não muda)."""
    with transacao(con):
        aluno = _aluno(con, aluno_id)
        con.execute("UPDATE alunos SET pin_hash = NULL, tentativas_erradas = 0, ultimo_erro_em = NULL WHERE id = ?",
                    (aluno_id,))
        if aluno["pin_hash"] is not None:
            con.execute("UPDATE alunos SET pin_excluido_em = ? WHERE id = ?", (para_texto(agora), aluno_id))
        registrar_auditoria(con, agora, *_ator(con, professor_id), "apagar_pin", _alvo_aluno(aluno),
                            {"tinha_pin": aluno["pin_hash"] is not None})


def refazer_pin_da_turma(con, agora, senha_adm, turma_id) -> int:
    """"Refazer PIN da turma" (só o adm): exclui o PIN de TODOS os alunos ativos da
    turma, e todos criam outro em "Crie seu PIN" no próximo acesso. É o "Excluir
    PIN" de cada um (mesma chave na auditoria, aluno por aluno), mais uma linha
    da turma. Não mexe em outras turmas. Devolve quantos PINs foram excluídos."""
    exigir_adm(con, agora, senha_adm, "refazer_pin_da_turma")
    with transacao(con):
        turma = con.execute("SELECT * FROM turmas WHERE id = ?", (turma_id,)).fetchone()
        if turma is None:
            raise ErroRegra("turma_nao_encontrada", "Turma não encontrada.", 404)
        alunos = con.execute(SQL_ALUNO + " WHERE a.turma_id = ? AND a.ativo = 1 AND a.pin_hash IS NOT NULL "
                             "ORDER BY a.id", (turma_id,)).fetchall()
        for aluno in alunos:
            con.execute("UPDATE alunos SET pin_hash = NULL, tentativas_erradas = 0, ultimo_erro_em = NULL, "
                        "pin_excluido_em = ? WHERE id = ?", (para_texto(agora), aluno["id"]))
            registrar_auditoria(con, agora, "adm", 1, "apagar_pin", _alvo_aluno(aluno),
                                {"tinha_pin": True, "turma_inteira": True})
        registrar_auditoria(con, agora, "adm", 1, "refazer_pin_da_turma", f"turma:{turma['nome']}",
                            {"pins_excluidos": len(alunos)})
    return len(alunos)


def quantos_com_pin(con, turma_id) -> int:
    return con.execute("SELECT COUNT(*) FROM alunos WHERE turma_id = ? AND ativo = 1 AND pin_hash IS NOT NULL",
                       (turma_id,)).fetchone()[0]


def zerar_tentativas_aluno(con, agora, professor_id, aluno_id) -> None:
    """O professor zera a contagem de PINs errados (acaba com a espera de 30 s e com a marca amarela)."""
    _recusar_operador(con, professor_id)
    with transacao(con):
        aluno = _aluno(con, aluno_id)
        con.execute("UPDATE alunos SET tentativas_erradas = 0, ultimo_erro_em = NULL WHERE id = ?", (aluno_id,))
        registrar_auditoria(con, agora, *_ator(con, professor_id), "zerar_tentativas_pin", _alvo_aluno(aluno),
                            {"tentativas_antes": aluno["tentativas_erradas"]})


def alunos_para_redefinir_pin(con) -> list[sqlite3.Row]:
    """Marca AMARELA: 5 ou mais PINs errados seguidos. É aviso, não incidente
    (quase sempre, aluno que esqueceu o PIN). Sai sozinha com o PIN certo, com
    "Excluir PIN" ou com a contagem zerada."""
    return con.execute(SQL_ALUNO + " WHERE a.ativo = 1 AND a.pin_hash IS NOT NULL AND a.tentativas_erradas >= ? "
                       "ORDER BY a.ultimo_erro_em DESC, a.nome", (MAXIMO_PINS_ERRADOS,)).fetchall()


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


# ------------------------------------------------- desligar o bloqueio (adm)

_CHAVE_BLOQUEIO = "bloqueio_desligado"  # {"todas": bool, "maquinas": [id, ...]}


def estado_do_bloqueio(con) -> dict:
    try:
        dados = json.loads(obter_valor(con, _CHAVE_BLOQUEIO) or "{}")
    except ValueError:
        dados = {}
    maquinas = dados.get("maquinas") if isinstance(dados, dict) else None
    return {"todas": bool(isinstance(dados, dict) and dados.get("todas") is True),
            "maquinas": sorted({m for m in (maquinas or []) if type(m) is int})}


def bloqueio_desligado(con, maquina) -> bool:
    """O adm desligou o bloqueio deste notebook (ou de todos)? Então o programa se fecha sozinho."""
    estado = estado_do_bloqueio(con)
    return estado["todas"] or maquina["id"] in estado["maquinas"]


def mudar_bloqueio(con, agora, senha_adm, ligado: bool, nome_maquina: str | None = None) -> None:
    """Desliga (ou religa) o bloqueio de todos os notebooks, ou de um só.

    Desligado, o programa do notebook se fecha sozinho em até 1 minuto (com
    internet), e ao abrir de novo também se fecha: dá para testar, configurar
    e até apagar a pasta. Religado, volta a travar na próxima abertura (logon).
    """
    exigir_adm(con, agora, senha_adm, "mudar_bloqueio")
    with transacao(con):
        estado = estado_do_bloqueio(con)
        if nome_maquina is None:
            estado = {"todas": not ligado, "maquinas": [] if ligado else estado["maquinas"]}
            alvo = "maquinas:todas"
        else:
            maquina = _maquina_por_nome(con, nome_maquina)
            ids = set(estado["maquinas"]) - {maquina["id"]} if ligado else set(estado["maquinas"]) | {maquina["id"]}
            estado = {"todas": estado["todas"], "maquinas": sorted(ids)}
            alvo = f"maquina:{maquina['nome']}"
        con.execute("INSERT INTO configuracao (chave, valor) VALUES (?, ?) "
                    "ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor", (_CHAVE_BLOQUEIO, json.dumps(estado)))
        registrar_auditoria(con, agora, "adm", 1, "ligar_bloqueio" if ligado else "desligar_bloqueio", alvo)


# ------------------------------------------- mandar ao login (adm e professor)

_CHAVE_ORDEM_LOGIN = "ordem_login"  # {"todas": n, "maquinas": {"<id>": n}}


def _ordens_login(con) -> dict:
    try:
        dados = json.loads(obter_valor(con, _CHAVE_ORDEM_LOGIN) or "{}")
    except ValueError:
        dados = {}
    if not isinstance(dados, dict):
        dados = {}
    todas = dados.get("todas") if type(dados.get("todas")) is int else 0
    maquinas = {str(k): v for k, v in (dados.get("maquinas") or {}).items() if type(v) is int} \
        if isinstance(dados.get("maquinas"), dict) else {}
    return {"todas": todas, "maquinas": maquinas}


def ordem_login(con, maquina) -> int:
    """Contador de ordens deste notebook. O notebook guarda o último que viu e,
    quando ele sobe, encerra a sessão aberta (não depende do relógio dele)."""
    ordens = _ordens_login(con)
    return ordens["todas"] + ordens["maquinas"].get(str(maquina["id"]), 0)


def mandar_ao_login(con, agora, professor_id, nome_maquina: str | None = None) -> None:
    """Encerra a sessão aberta em todos os notebooks (ou num só) e os deixa no
    login. Adm ou professor; o operador não. O aluno pode entrar de novo logo
    depois (não é desligar o bloqueio). O notebook vê a ordem na consulta de
    cada minuto: até ~70 s, com internet."""
    _recusar_operador(con, professor_id)
    with transacao(con):
        ordens = _ordens_login(con)
        if nome_maquina is None:
            ordens["todas"] += 1
            alvo = "maquinas:todas"
        else:
            maquina = _maquina_por_nome(con, nome_maquina)
            ordens["maquinas"][str(maquina["id"])] = ordens["maquinas"].get(str(maquina["id"]), 0) + 1
            alvo = f"maquina:{maquina['nome']}"
        con.execute("INSERT INTO configuracao (chave, valor) VALUES (?, ?) "
                    "ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor", (_CHAVE_ORDEM_LOGIN, json.dumps(ordens)))
        registrar_auditoria(con, agora, *_ator(con, professor_id), "mandar_ao_login", alvo)


# ----------------------------------------------- senha mestra (por máquina)

# Sem letras e números que se confundem (O/0, I/1, L).
_ALFABETO_SENHA_MESTRA = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
TAMANHO_SENHA_MESTRA = 10
ITERACOES_SENHA_MESTRA = 300_000
_CHAVE_GERACAO_MESTRA = "senha_mestra_geracao"  # {"<maquina_id>": n}


def _geracoes_mestra(con) -> dict:
    try:
        dados = json.loads(obter_valor(con, _CHAVE_GERACAO_MESTRA) or "{}")
    except ValueError:
        dados = {}
    return {str(k): v for k, v in dados.items() if type(v) is int} if isinstance(dados, dict) else {}


def geracao_da_senha_mestra(con, maquina_id: int) -> int:
    return _geracoes_mestra(con).get(str(maquina_id), 0)


def senha_mestra(chave_secreta: str, maquina_id: int, geracao: int) -> str:
    """Senha mestra de UMA máquina, "ABCDE-FGHJK". Não fica guardada: sai da chave
    secreta do servidor.json, da máquina e do número da troca (recuperável, por
    isso o painel do adm a mostra). Usada, a troca sobe e a senha muda."""
    bruto = hmac.new(chave_secreta.encode(), f"senha-mestra:{maquina_id}:{geracao}".encode(), hashlib.sha256).digest()
    letras = "".join(_ALFABETO_SENHA_MESTRA[b % len(_ALFABETO_SENHA_MESTRA)] for b in bruto[:TAMANHO_SENHA_MESTRA])
    return f"{letras[:5]}-{letras[5:]}"


def impressao_da_senha_mestra(chave_secreta: str, maquina_id: int, geracao: int) -> str:
    """O que vai para o notebook: PBKDF2 da senha (sem o hífen), lenta de propósito.
    Mesmo formato de cliente/senha_mestra.py. O sal sai da chave: a impressão de
    uma geração é sempre a mesma."""
    senha = senha_mestra(chave_secreta, maquina_id, geracao).replace("-", "")
    sal = hmac.new(chave_secreta.encode(), f"sal-senha-mestra:{maquina_id}:{geracao}".encode(),
                   hashlib.sha256).digest()[:16]
    impressao = hashlib.pbkdf2_hmac("sha256", senha.encode(), sal, ITERACOES_SENHA_MESTRA).hex()
    return f"pbkdf2_sha256${ITERACOES_SENHA_MESTRA}${sal.hex()}${impressao}"


def senha_mestra_para_o_notebook(con, cfg: Configuracao, maquina, geracao_do_notebook) -> dict | None:
    """Só manda a impressão quando o notebook não tem a atual (é cara de calcular)."""
    geracao = geracao_da_senha_mestra(con, maquina["id"])
    if geracao_do_notebook == geracao:
        return None
    return {"geracao": geracao, "impressao": impressao_da_senha_mestra(cfg.chave_secreta, maquina["id"], geracao)}


def senhas_mestras(con, chave_secreta: str) -> list[dict]:
    """Lista do painel do adm: número da máquina <-> senha mestra atual."""
    geracoes = _geracoes_mestra(con)
    linhas = con.execute("SELECT id, nome, numero_fisico FROM maquinas WHERE revogada_em IS NULL "
                         "ORDER BY numero_fisico, nome").fetchall()
    return [{"nome": m["nome"], "numero_fisico": m["numero_fisico"],
             "senha": senha_mestra(chave_secreta, m["id"], geracoes.get(str(m["id"]), 0)),
             "geracao": geracoes.get(str(m["id"]), 0)} for m in linhas]


def _trocar_senha_mestra(con, maquina, geracao_usada) -> None:
    """Dentro de `transacao()`. Só troca se a usada for a atual (aviso repetido não troca duas vezes)."""
    geracoes = _geracoes_mestra(con)
    atual = geracoes.get(str(maquina["id"]), 0)
    if geracao_usada != atual:
        return
    geracoes[str(maquina["id"])] = atual + 1
    con.execute("INSERT INTO configuracao (chave, valor) VALUES (?, ?) "
                "ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor", (_CHAVE_GERACAO_MESTRA, json.dumps(geracoes)))


def usos_da_senha_mestra(con, limite: int = 30) -> list[sqlite3.Row]:
    """MANUTENÇÃO no painel do adm: quando cada notebook foi desativado com a senha mestra."""
    return con.execute("SELECT o.*, m.nome AS maquina_nome, m.numero_fisico FROM ocorrencias o "
                       "JOIN maquinas m ON m.id = o.maquina_id WHERE o.tipo = ? "
                       "ORDER BY o.horario DESC, o.id DESC LIMIT ?", (TIPO_SENHA_MESTRA_USADA, limite)).fetchall()


_NUMERO_DA_MAQUINA = re.compile(r"[A-Za-z0-9-]{1,20}")


def configurar_notebook(con, agora, numero) -> tuple[str, str]:
    """O notebook se cadastra sozinho, só com o número escrito atrás dele.

    Número novo: cria a máquina NB-<número>. Número que já existe: gera um token
    novo para ela, e o antigo para de valer (é o mesmo notebook reinstalado, ou
    outro que assumiu o número; fica na auditoria). Devolve (nome, token).

    Não pede senha de propósito: o token só deixa a máquina pedir login, e o
    login continua exigindo o e-mail e o PIN do aluno, que têm limite próprio.
    """
    numero = (numero if isinstance(numero, str) else "").strip().upper()
    if not _NUMERO_DA_MAQUINA.fullmatch(numero):
        raise ErroRegra("numero_invalido", "Digite o número da máquina (o que está escrito atrás do notebook).")
    token = seguranca.gerar_token()
    with transacao(con):
        maquina = con.execute("SELECT * FROM maquinas WHERE numero_fisico = ?", (numero,)).fetchone()
        if maquina:
            con.execute("UPDATE maquinas SET token_hash = ?, revogada_em = NULL WHERE id = ?",
                        (seguranca.hash_token(token), maquina["id"]))
            nome, maquina_id, acao = maquina["nome"], maquina["id"], "notebook_reconfigurado"
        else:
            nome, sufixo = f"NB-{numero}", 1
            while con.execute("SELECT 1 FROM maquinas WHERE nome = ?", (nome,)).fetchone():
                sufixo += 1
                nome = f"NB-{numero}-{sufixo}"
            cursor = con.execute(
                "INSERT INTO maquinas (nome, token_hash, numero_fisico, criado_em) VALUES (?, ?, ?, ?)",
                (nome, seguranca.hash_token(token), numero, para_texto(agora)))
            maquina_id, acao = cursor.lastrowid, "notebook_configurado"
        registrar_auditoria(con, agora, "maquina", maquina_id, acao, f"maquina:{nome}", {"numero_fisico": numero})
    return nome, token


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


# -------------------------------------------------------------------- turmas

def buscar_turma(con, nome) -> sqlite3.Row | None:
    chave = chave_turma(nome)
    return con.execute("SELECT * FROM turmas WHERE chave = ?", (chave,)).fetchone() if chave else None


def listar_turmas(con) -> list[sqlite3.Row]:
    return con.execute("""SELECT t.*, COUNT(a.id) AS alunos, COALESCE(SUM(a.pin_hash IS NOT NULL), 0) AS com_pin
                            FROM turmas t LEFT JOIN alunos a ON a.turma_id = t.id AND a.ativo = 1
                           GROUP BY t.id ORDER BY t.nome""").fetchall()


def _validar_nome_turma(nome) -> str:
    nome = _limpar(nome if isinstance(nome, str) else "")
    if not chave_turma(nome) or len(nome) > 40:
        raise ErroRegra("turma_invalida", "Informe o nome da turma (até 40 caracteres).")
    return nome


def _criar_turma(con, agora, nome: str) -> int:
    """Dentro de `transacao()`."""
    cursor = con.execute("INSERT INTO turmas (nome, chave, criada_em) VALUES (?, ?, ?)",
                         (nome, chave_turma(nome), para_texto(agora)))
    registrar_auditoria(con, agora, "adm", 1, "criar_turma", f"turma:{nome}")
    return cursor.lastrowid


def criar_turma(con, agora, senha_adm, nome) -> int:
    exigir_adm(con, agora, senha_adm, "criar_turma")
    nome = _validar_nome_turma(nome)
    with transacao(con):
        if buscar_turma(con, nome):
            raise ErroRegra("turma_ja_existe", f"Já existe a turma {nome}.", 409)
        return _criar_turma(con, agora, nome)


def excluir_turma(con, agora, senha_adm, turma_id) -> None:
    """Só turma sem alunos e nunca usada (ex.: criada com o nome errado).
    Turma que já teve liberação de PIN fica: registro não se apaga."""
    exigir_adm(con, agora, senha_adm, "excluir_turma")
    with transacao(con):
        turma = con.execute("SELECT * FROM turmas WHERE id = ?", (turma_id,)).fetchone()
        if turma is None:
            raise ErroRegra("turma_nao_encontrada", "Turma não encontrada.", 404)
        if con.execute("SELECT 1 FROM alunos WHERE turma_id = ?", (turma_id,)).fetchone():
            raise ErroRegra("turma_com_alunos", f"A turma {turma['nome']} tem alunos; mude-os de turma antes.", 409)
        if con.execute("SELECT 1 FROM liberacoes_cadastro WHERE turma_id = ?", (turma_id,)).fetchone():
            raise ErroRegra("turma_ja_usada", f"A turma {turma['nome']} já teve cadastro de PIN liberado; "
                                              "ela fica, para manter o registro.", 409)
        con.execute("DELETE FROM turmas WHERE id = ?", (turma_id,))
        registrar_auditoria(con, agora, "adm", 1, "excluir_turma", f"turma:{turma['nome']}")


# -------------------------------------------------------------------- alunos

def _validar_aluno(con, nome, email, turma, dominios, email_atual=None) -> tuple[str, str, sqlite3.Row]:
    nome, email = _limpar(nome if isinstance(nome, str) else ""), chave_email(email)
    if not chave_nome(nome):
        raise ErroRegra("dados_incompletos", "Informe o nome do aluno.")
    if not email_valido(email):
        raise ErroRegra("email_invalido", f"E-mail inválido: {email[:80]!r}.")
    if email != email_atual and not dominio_aceito(email, dominios):
        raise ErroRegra("dominio_nao_aceito", f"O e-mail precisa ser {_lista_de_dominios(dominios)}.")
    linha = buscar_turma(con, turma)
    if linha is None:
        raise ErroRegra("turma_nao_encontrada", "Escolha uma turma cadastrada.", 404)
    return nome, email, linha


def _exigir_email_livre(con, email, exceto_id=None) -> None:
    if con.execute("SELECT 1 FROM alunos WHERE email = ? AND id IS NOT ?", (email, exceto_id)).fetchone():
        raise ErroRegra("email_ja_cadastrado", f"O e-mail {email} já é de outro aluno.", 409)


def criar_aluno(con, agora, senha_adm, nome, email, turma, dominios=None) -> int:
    exigir_adm(con, agora, senha_adm, "criar_aluno")
    with transacao(con):
        nome, email, linha = _validar_aluno(con, nome, email, turma, dominios)
        _exigir_email_livre(con, email)
        aluno_id = con.execute("INSERT INTO alunos (nome, nome_chave, email, turma_id, criado_em) "
                               "VALUES (?, ?, ?, ?, ?)",
                               (nome, chave_nome(nome), email, linha["id"], para_texto(agora))).lastrowid
        registrar_auditoria(con, agora, "adm", 1, "criar_aluno", _alvo_aluno(_aluno(con, aluno_id)), {"email": email})
    return aluno_id


def alterar_aluno(con, agora, senha_adm, aluno_id, nome, email, turma, dominios=None) -> None:
    """Corrige nome ou e-mail, ou muda de turma. O PIN e as sessões ficam."""
    exigir_adm(con, agora, senha_adm, "alterar_aluno")
    with transacao(con):
        antes = _aluno(con, aluno_id)
        nome, email, linha = _validar_aluno(con, nome, email, turma, dominios, antes["email"])
        _exigir_email_livre(con, email, aluno_id)
        con.execute("UPDATE alunos SET nome = ?, nome_chave = ?, email = ?, turma_id = ? WHERE id = ?",
                    (nome, chave_nome(nome), email, linha["id"], aluno_id))
        novo = {"nome": nome, "email": email, "turma": linha["nome"]}
        mudou = {c: {"antes": antes[c], "depois": v} for c, v in novo.items() if antes[c] != v}
        if mudou:
            registrar_auditoria(con, agora, "adm", 1, "alterar_aluno", _alvo_aluno(antes), mudou)


def definir_aluno_ativo(con, agora, senha_adm, aluno_id, ativo: bool) -> None:
    """Desativa quem saiu da escola (ou reativa). Nada é apagado: cadastro, PIN,
    sessões e auditoria ficam. Desativado é tratado como não cadastrado: não
    entra, não volta da tela bloqueada e não retoma sessão."""
    acao = "ativar_aluno" if ativo else "desativar_aluno"
    exigir_adm(con, agora, senha_adm, acao)
    with transacao(con):
        aluno = _aluno(con, aluno_id)
        if bool(aluno["ativo"]) == bool(ativo):
            return
        con.execute("UPDATE alunos SET ativo = ? WHERE id = ?", (int(bool(ativo)), aluno_id))
        registrar_auditoria(con, agora, "adm", 1, acao, _alvo_aluno(aluno), {"email": aluno["email"]})


def ler_csv_de_alunos(texto: str, dominios=None) -> dict:
    """Lê o CSV (nome, email, turma) e devolve {email: (nome, turma)}.

    Aceita vírgula ou ponto e vírgula (o Excel em português salva com ";").
    Qualquer linha com problema recusa o arquivo todo.
    """
    texto = texto.lstrip("\ufeff")
    primeira = texto.splitlines()[0] if texto.strip() else ""
    separador = ";" if primeira.count(";") > primeira.count(",") else ","
    leitor = csv.DictReader(io.StringIO(texto), delimiter=separador)
    colunas = {(c or "").strip().lower().replace("e-mail", "email"): c for c in (leitor.fieldnames or [])}
    if not {"nome", "email", "turma"} <= set(colunas):
        raise ErroRegra("csv_sem_colunas", "O CSV precisa das colunas 'nome', 'email' e 'turma'.")
    linhas = {}
    for numero, linha in enumerate(leitor, start=2):
        nome, turma = _limpar(linha.get(colunas["nome"])), _limpar(linha.get(colunas["turma"]))
        email = chave_email(linha.get(colunas["email"]))
        if not nome and not turma and not email:
            continue
        if not chave_nome(nome) or not chave_turma(turma) or not email:
            raise ErroRegra("csv_linha_incompleta", f"Linha {numero}: falta nome, e-mail ou turma. Nada foi importado.")
        if len(turma) > 40:
            raise ErroRegra("csv_turma_invalida", f"Linha {numero}: nome de turma longo demais. Nada foi importado.")
        if not email_valido(email):
            raise ErroRegra("csv_email_invalido", f"Linha {numero}: e-mail inválido ({email[:80]}). Nada foi importado.")
        if not dominio_aceito(email, dominios):
            raise ErroRegra("csv_dominio_nao_aceito", f"Linha {numero}: o e-mail {email[:80]} não é "
                                                      f"{_lista_de_dominios(dominios)}. Nada foi importado.")
        anterior = linhas.get(email)
        if anterior and (chave_nome(anterior[0]), chave_turma(anterior[1])) != (chave_nome(nome), chave_turma(turma)):
            raise ErroRegra("csv_email_repetido",
                            f"Linha {numero}: o e-mail {email} aparece com outro nome ou turma. Nada foi importado.")
        linhas.setdefault(email, (nome, turma))  # linhas iguais contam uma vez
    return linhas


def previa_importacao(con, texto: str, dominios=None) -> dict:
    """O que a importação faria, sem gravar nada."""
    linhas = ler_csv_de_alunos(texto, dominios)
    existentes = {a["email"]: a for a in con.execute(SQL_ALUNO)}
    turmas = {t["chave"] for t in con.execute("SELECT chave FROM turmas")}
    novos = [{"nome": n, "email": e, "turma": t} for e, (n, t) in linhas.items() if e not in existentes]
    turmas_novas = {}
    for aluno in novos:
        if chave_turma(aluno["turma"]) not in turmas:
            turmas_novas.setdefault(chave_turma(aluno["turma"]), aluno["turma"])
    turma_diferente = [
        {"nome": existentes[e]["nome"], "email": e, "turma_atual": existentes[e]["turma"], "turma_arquivo": t}
        for e, (_, t) in linhas.items() if e in existentes and existentes[e]["turma_chave"] != chave_turma(t)]
    grupos: dict[str, list] = {}
    for aluno in existentes.values():
        grupos.setdefault(aluno["nome_chave"], []).append(
            {"nome": aluno["nome"], "email": aluno["email"], "turma": aluno["turma"], "novo": False})
    for aluno in novos:
        grupos.setdefault(chave_nome(aluno["nome"]), []).append({**aluno, "novo": True})
    duplicados = [{"nome": membros[0]["nome"], "alunos": membros} for membros in grupos.values()
                  if len(membros) > 1 and any(m["novo"] for m in membros)]
    return {"novos": novos, "ja_existiam": len(linhas) - len(novos), "turmas_novas": list(turmas_novas.values()),
            "turma_diferente": turma_diferente, "possiveis_duplicados": duplicados,
            "desativados": [{"nome": existentes[e]["nome"], "email": e} for e in linhas
                            if e in existentes and not existentes[e]["ativo"]]}


def importar_alunos(con, agora, senha_adm, arquivo: str | Path | None = None, texto: str | None = None,
                    nome_arquivo: str | None = None, dominios=None) -> dict:
    """Importa nome, e-mail e turma de um CSV. Só adiciona quem ainda não existe.

    "Já existe" = mesmo e-mail: fica como está, mesmo que o arquivo traga outra
    turma (o resultado avisa; a mudança de turma é feita no painel). Turma que
    ainda não existe é criada.
    """
    exigir_adm(con, agora, senha_adm, "importar_alunos")
    if texto is None:
        texto = Path(arquivo).read_text(encoding="utf-8-sig")
        nome_arquivo = nome_arquivo or Path(arquivo).name
    linhas = ler_csv_de_alunos(texto, dominios)

    adicionados, ja_existiam, turmas_criadas, turma_diferente, desativados = 0, 0, [], [], []
    with transacao(con):
        for email, (nome, turma) in linhas.items():
            atual = con.execute(SQL_ALUNO + " WHERE a.email = ?", (email,)).fetchone()
            if atual is not None:
                ja_existiam += 1
                if not atual["ativo"]:
                    desativados.append({"nome": atual["nome"], "email": email})
                if atual["turma_chave"] != chave_turma(turma):
                    turma_diferente.append({"nome": atual["nome"], "email": email, "turma_atual": atual["turma"],
                                            "turma_arquivo": turma})
                continue
            linha = buscar_turma(con, turma)
            if linha is None:
                turma_id = _criar_turma(con, agora, turma)
                turmas_criadas.append(turma)
            else:
                turma_id = linha["id"]
            con.execute("INSERT INTO alunos (nome, nome_chave, email, turma_id, criado_em) VALUES (?, ?, ?, ?, ?)",
                        (nome, chave_nome(nome), email, turma_id, para_texto(agora)))
            adicionados += 1
        registrar_auditoria(con, agora, "adm", 1, "importar_alunos", f"arquivo:{nome_arquivo or 'painel'}",
                            {"adicionados": adicionados, "ja_existiam": ja_existiam,
                             "turmas_criadas": turmas_criadas})

    return {
        "adicionados": adicionados,
        "ja_existiam": ja_existiam,
        "turmas_criadas": turmas_criadas,
        "turma_diferente": turma_diferente,
        "desativados": desativados,
        "possiveis_duplicados": possiveis_duplicados(con),
    }


def possiveis_duplicados(con) -> list[dict]:
    """Mesmo nome (normalizado) com e-mails diferentes."""
    grupos: dict[str, list] = {}
    for aluno in con.execute(SQL_ALUNO + " ORDER BY a.nome, t.nome, a.email"):
        grupos.setdefault(aluno["nome_chave"], []).append({k: aluno[k] for k in ("id", "nome", "email", "turma")})
    return [
        {"nome": membros[0]["nome"], "alunos": membros}
        for membros in grupos.values()
        if len(membros) > 1
    ]


def _buscar_aluno(con, email, turma) -> sqlite3.Row | None:
    """Precisa bater tudo: o e-mail existe, está ativo E é daquela turma."""
    return con.execute(SQL_ALUNO + " WHERE a.email = ? AND t.chave = ? AND a.ativo = 1",
                       (chave_email(email), chave_turma(turma))).fetchone()


def _validar_pin(pin) -> str:
    if not isinstance(pin, str) or not _PIN_VALIDO.fullmatch(pin):
        raise ErroRegra("pin_invalido", "O PIN precisa ter exatamente 4 dígitos.")
    return pin


def liberacao_ativa(con, agora, turma_id) -> str | None:
    """Até quando a turma está liberada para cadastro de PIN (ou None)."""
    momento = para_texto(agora)
    linha = con.execute("SELECT MAX(fim) AS fim FROM liberacoes_cadastro WHERE turma_id = ? AND aluno_id IS NULL "
                        "AND inicio <= ? AND fim > ?", (turma_id, momento, momento)).fetchone()
    do_adm = obter_valor(con, _chave_liberacao_adm(turma_id))
    fins = [f for f in (linha["fim"], do_adm if do_adm and do_adm > momento else None) if f]
    return max(fins) if fins else None


def turma_liberada(con, agora, turma) -> bool:
    linha = buscar_turma(con, turma)
    return linha is not None and liberacao_ativa(con, agora, linha["id"]) is not None


def cadastrar_pin(con, agora, cfg: Configuracao, email, turma, pin, confirmacao, maquina=None) -> None:
    _validar_pin(pin)
    if pin != confirmacao:
        raise ErroRegra("pin_nao_confere", "Os dois PINs digitados são diferentes.")
    aluno = _buscar_aluno(con, email, turma)
    if aluno is not None and aluno["pin_excluido_em"]:
        pass  # PIN excluído no painel: a exclusão já libera este aluno a criar outro
    elif not turma_liberada(con, agora, turma):
        raise ErroRegra("cadastro_nao_liberado", "O cadastro de PIN desta turma não está liberado.", 403)
    if aluno is None:
        raise recusar_acesso_nao_autorizado(con, agora, maquina, email, turma, etapa="primeiro_acesso")
    # O hash (lento) é calculado fora da transação, para não travar o banco.
    pin_hash = seguranca.gerar_hash_pin(pin, cfg.pepper, cfg.iteracoes_pin)
    with transacao(con):
        aluno = _buscar_aluno(con, email, turma)
        if aluno is None:  # mudou de turma no meio do caminho
            raise ErroRegra("acesso_nao_autorizado", MENSAGEM_ACESSO_NAO_AUTORIZADO, 403)
        if aluno["pin_hash"] is not None:
            raise ErroRegra("pin_ja_cadastrado",
                            "Este aluno já tem PIN. Se esqueceu, peça para excluírem o PIN no painel.", 409)
        con.execute("UPDATE alunos SET pin_hash = ?, tentativas_erradas = 0, pin_excluido_em = NULL WHERE id = ?",
                    (pin_hash, aluno["id"]))


# ------------------------------------------------------------------- sessões

# ---------------------------------------------------- hora vinda do notebook

@dataclass(frozen=True)
class Momento:
    """Horário de um evento vindo do notebook.

    O notebook manda a hora do evento e a hora do envio, as duas pelo relógio
    dele. A diferença entre o relógio do servidor (agora) e a hora do envio é
    o quanto o relógio do notebook está adiantado ou atrasado; o evento é
    deslocado por ela. Assim, um evento que ficou 40 min na fila chega com a
    hora certa, e um relógio errado (ou mexido antes da sessão) é compensado.
    A compensação não cobre quem muda o relógio DURANTE a sessão: para isso
    as horas brutas ficam guardadas.
    """

    horario: datetime
    hora_evento: str | None = None
    hora_envio: str | None = None
    diferenca_s: float | None = None

    @property
    def relogio_divergente(self) -> bool:
        return self.diferenca_s is not None and abs(self.diferenca_s) > LIMITE_DIFERENCA_RELOGIO.total_seconds()

    def bruto(self) -> dict | None:
        if self.hora_evento is None:
            return None
        return {"hora_evento": self.hora_evento, "hora_envio": self.hora_envio,
                "diferenca_s": round(self.diferenca_s, 1)}


def _ler_hora(texto, campo) -> datetime:
    try:
        momento = datetime.fromisoformat(texto)
    except (TypeError, ValueError):
        raise ErroRegra("hora_invalida", f"{campo} inválida.")
    if momento.tzinfo is None:
        raise ErroRegra("hora_invalida", f"{campo} precisa do fuso horário.")
    return momento


def momento_do_evento(agora, hora_evento=None, hora_envio=None) -> Momento:
    if not hora_evento:
        return Momento(agora)
    evento = _ler_hora(hora_evento, "hora_evento")
    envio = _ler_hora(hora_envio, "hora_envio") if hora_envio else evento
    diferenca = agora - envio
    # Nunca no futuro: no máximo, a hora em que chegou.
    horario = min(evento + diferenca, agora).astimezone(timezone.utc).replace(microsecond=0)
    return Momento(horario, hora_evento, hora_envio or hora_evento, diferenca.total_seconds())


def _json(dados) -> str | None:
    return json.dumps(dados, ensure_ascii=False, sort_keys=True) if dados else None


# --------------------------------------------------------------- ocorrências

TIPO_SENHA_MESTRA_USADA = "senha_mestra_usada"
TIPOS_OCORRENCIA_DO_CLIENTE = {
    "fila_adulterada",            # a fila não decifrou (arquivo mexido)
    "fila_apagada",               # a fila sumiu do disco
    "cliente_encerrado_a_forca",  # o cliente parou sem encerrar direito (antiga; aceita pela cadeia)
    "uso_sem_sessao",             # tela de verificação empurrada para trás com a máquina em uso
    "janela_contornada",          # tela de verificação minimizada/escondida com a máquina em uso
    "fechado_a_forca",            # 14/12: o Bastião morreu sem saída autorizada e sem o Windows desligar
    "desligamento_inesperado",    # 14/12: idem, mas o Windows registrou queda (luz, bateria) ou não deixou ler
    TIPO_SENHA_MESTRA_USADA,      # 14/12: o adm desativou o notebook com a senha mestra (MANUTENÇÃO)
}

# BURLA DO LOGIN: a máquina usada por cima da tela de verificação, detectada
# pelo cliente vivo. As chaves são as gravadas na cadeia de hash (não mudam);
# o nome "BURLA DO LOGIN" é só o que o painel mostra.
# "cliente_encerrado_a_forca" (antiga) NÃO entra. "fechado_a_forca" (14/12) entra:
# o cliente só a manda quando separou o caso de queda de energia/bateria (o
# Windows não reiniciou, ou reiniciou sem registrar queda; ver cliente/pendentes.py).
# Sem conseguir ler os eventos do Windows, ele manda "desligamento_inesperado", comum.
TIPOS_BURLA_DO_LOGIN = ("uso_sem_sessao", "janela_contornada", "fechado_a_forca")
AVISO_BURLA_DO_LOGIN = ("BURLA DO LOGIN registrada neste notebook: a tela de verificação foi empurrada para trás "
                        "ou minimizada com a máquina em uso. O responsável foi avisado.")
AVISO_FECHADO_A_FORCA = ("BURLA DO LOGIN registrada neste notebook: o Bastião foi fechado à força. "
                         "O responsável foi avisado.")
ACAO_VERIFICAR_BURLA = "verificar_burla_do_login"


def severidade_da_ocorrencia(tipo: str) -> str:
    """alta = BURLA DO LOGIN (vermelho); manutencao = senha mestra (cinza/azul, nunca vermelho)."""
    if tipo in TIPOS_BURLA_DO_LOGIN:
        return "alta"
    return "manutencao" if tipo == TIPO_SENHA_MESTRA_USADA else "normal"


def aviso_da_ocorrencia(tipo: str) -> str | None:
    """Texto mostrado na tela do próprio notebook (só para BURLA)."""
    if tipo == "fechado_a_forca":
        return AVISO_FECHADO_A_FORCA
    return AVISO_BURLA_DO_LOGIN if tipo in TIPOS_BURLA_DO_LOGIN else None


def _alvo_ocorrencia(ocorrencia_id: int) -> str:
    return f"ocorrencia:{int(ocorrencia_id)}"


def ocorrencias_de_burla(con, so_nao_verificadas: bool = False, limite: int = 500) -> list[sqlite3.Row]:
    """Casos de BURLA DO LOGIN, com quem verificou e quando (da auditoria)."""
    sql = f"""SELECT o.*, m.nome AS maquina_nome, m.numero_fisico, a.nome AS aluno_nome, s.turma AS aluno_turma,
                     v.horario AS verificado_em, v.ator_tipo AS verificado_por_tipo,
                     p.nome AS verificado_por_professor
                FROM ocorrencias o
                JOIN maquinas m ON m.id = o.maquina_id
                LEFT JOIN alunos a ON a.id = o.aluno_id
                LEFT JOIN sessoes s ON s.id = o.sessao_id
                LEFT JOIN auditoria v ON v.acao = ? AND v.alvo = 'ocorrencia:' || o.id
                LEFT JOIN professores p ON v.ator_tipo IN ('professor', 'operador') AND p.id = v.ator_id
               WHERE o.tipo IN ({",".join("?" * len(TIPOS_BURLA_DO_LOGIN))})"""
    if so_nao_verificadas:
        sql += " AND v.id IS NULL"
    parametros = [ACAO_VERIFICAR_BURLA, *TIPOS_BURLA_DO_LOGIN]
    return con.execute(sql + f" ORDER BY o.horario DESC, o.id DESC LIMIT {int(limite)}", parametros).fetchall()


def burlas_nao_verificadas(con) -> int:
    return len(ocorrencias_de_burla(con, so_nao_verificadas=True, limite=100_000))


def verificar_burla_do_login(con, agora, professor_id, ocorrencia_id) -> None:
    """Marca um caso como verificado (um clique). Grava quem e quando na
    auditoria (cadeia de hash); o caso sai da faixa vermelha do painel.
    `professor_id` None = o adm."""
    with transacao(con):
        ocorrencia = con.execute("SELECT o.*, m.nome AS maquina_nome FROM ocorrencias o "
                                 "JOIN maquinas m ON m.id = o.maquina_id WHERE o.id = ?", (ocorrencia_id,)).fetchone()
        if ocorrencia is None or ocorrencia["tipo"] not in TIPOS_BURLA_DO_LOGIN:
            raise ErroRegra("burla_nao_encontrada", "Caso de BURLA DO LOGIN não encontrado.", 404)
        if con.execute("SELECT 1 FROM auditoria WHERE acao = ? AND alvo = ?",
                       (ACAO_VERIFICAR_BURLA, _alvo_ocorrencia(ocorrencia_id))).fetchone():
            raise ErroRegra("burla_ja_verificada", "Este caso já foi marcado como verificado.", 409)
        registrar_auditoria(con, agora, *_ator(con, professor_id), ACAO_VERIFICAR_BURLA, _alvo_ocorrencia(ocorrencia_id),
                            {"tipo": ocorrencia["tipo"], "maquina": ocorrencia["maquina_nome"],
                             "horario_do_caso": ocorrencia["horario"]})


def acessos_nao_autorizados(con, limite: int = 200) -> list[dict]:
    """Recusas de e-mail ou turma não cadastrados, da mais recente para a mais antiga."""
    linhas = con.execute("SELECT * FROM auditoria WHERE acao = ? ORDER BY id DESC LIMIT ?",
                         (ACAO_ACESSO_NAO_AUTORIZADO, int(limite))).fetchall()
    return [{"id": linha["id"], "recebido_em": linha["horario"], **json.loads(linha["detalhes"] or "{}")}
            for linha in linhas]


def _ocorrencia(con, agora, maquina, tipo, momento: Momento, sessao_id=None, detalhes=None) -> int:
    """Grava uma ocorrência de adulteração na cadeia. Chamar dentro de `transacao()`."""
    aluno_id = None
    if sessao_id is not None:
        linha = con.execute("SELECT aluno_id FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
        aluno_id = linha["aluno_id"] if linha else None
    detalhes = dict(detalhes or {})
    if momento.bruto():
        detalhes["hora_bruta"] = momento.bruto()
    return cadeia.anexar(
        con, "ocorrencias",
        recebido_em=para_texto(agora), maquina_id=maquina["id"], tipo=tipo,
        horario=para_texto(momento.horario), hora_notebook=momento.hora_evento,
        sessao_id=sessao_id, aluno_id=aluno_id, detalhes=_json(detalhes),
    )


def registrar_ocorrencia_do_cliente(con, agora, maquina, tipo, momento: Momento, sessao_id=None, detalhes=None) -> int:
    if tipo not in TIPOS_OCORRENCIA_DO_CLIENTE:
        raise ErroRegra("ocorrencia_invalida", f"Tipo de ocorrência desconhecido: {tipo}.")
    if sessao_id is not None and not con.execute(
        "SELECT 1 FROM sessoes WHERE id = ? AND maquina_id = ?", (sessao_id, maquina["id"])
    ).fetchone():
        sessao_id = None  # sessão de outra máquina: não vincula
    if not isinstance(detalhes, (dict, type(None))):
        detalhes = {"texto": str(detalhes)[:500]}
    with transacao(con):
        if tipo == TIPO_SENHA_MESTRA_USADA:
            geracao = (detalhes or {}).get("geracao")
            if type(geracao) is int:
                _trocar_senha_mestra(con, maquina, geracao)  # a usada deixa de valer
        return _ocorrencia(con, agora, maquina, tipo, momento, sessao_id, detalhes)


# -------------------------------------------------------- versão do cliente

def registrar_versao_cliente(con, agora, senha_adm, hash_versao: str, descricao: str | None = None) -> None:
    exigir_adm(con, agora, senha_adm, "registrar_versao_cliente")
    hash_versao = (hash_versao or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", hash_versao):
        raise ErroRegra("hash_invalido", "O hash da versão precisa ter 64 caracteres hexadecimais (SHA-256).")
    with transacao(con):
        con.execute(
            "INSERT INTO versoes_cliente (hash, descricao, registrada_em) VALUES (?, ?, ?) "
            "ON CONFLICT (hash) DO UPDATE SET ativa = 1, descricao = COALESCE(excluded.descricao, descricao)",
            (hash_versao, descricao, para_texto(agora)),
        )
        registrar_auditoria(con, agora, "adm", 1, "registrar_versao_cliente", f"versao:{hash_versao[:16]}",
                            {"hash": hash_versao, "descricao": descricao})


NOME_DO_PACOTE = "Bastiao.zip"


def _pasta_do_pacote(banco: str | Path) -> Path:
    return Path(banco).resolve().parent / "cliente"


def publicar_cliente(con, agora, senha_adm, banco, arquivo, versao: str, conteudo: bytes | None = None) -> dict:
    """Põe o .zip do programa para download no painel e registra como oficial o hash
    da pasta que sai dele. Devolve o que foi publicado. As versões anteriores
    continuam reconhecidas."""
    from . import pacote
    exigir_adm(con, agora, senha_adm, "publicar_cliente")
    versao = _limpar(versao)
    if not re.fullmatch(r"[0-9A-Za-z.-]{1,30}", versao):
        raise ErroRegra("versao_invalida", "Informe a versão, ex.: 1.0.0")
    if conteudo is None:
        try:
            with Path(arquivo).open("rb") as aberto:
                conteudo = aberto.read(pacote.MAXIMO_ZIP + 1)
        except OSError as erro:
            raise ErroRegra("arquivo_ilegivel", f"Não consegui ler {arquivo}: {erro}") from erro
    try:
        conferido = pacote.conferir(conteudo)
    except pacote.ErroPacote as erro:
        raise ErroRegra("pacote_invalido", f"{arquivo} não é o pacote do Bastião: {erro}.") from erro
    pasta = _pasta_do_pacote(banco)
    pasta.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporario = pasta / (NOME_DO_PACOTE + ".tmp")
    temporario.write_bytes(conteudo)
    temporario.replace(pasta / NOME_DO_PACOTE)  # quem está baixando recebe um ou outro, nunca a metade
    registrar_versao_cliente(con, agora, ADM_AUTENTICADO, conferido.versao_hash, f"v{versao}")
    publicado = {"versao": versao, **vars(conferido), "publicado_em": para_texto(agora)}
    gravar_valor(con, "cliente_publicado", json.dumps(publicado))
    with transacao(con):
        registrar_auditoria(con, agora, "adm", 1, "publicar_cliente", f"versao:{versao}", {
            "sha256": conferido.sha256, "exe_sha256": conferido.exe_sha256, "versao_hash": conferido.versao_hash})
    return publicado


def cliente_publicado(con) -> dict | None:
    valor = obter_valor(con, "cliente_publicado")
    publicado = json.loads(valor) if valor else None
    # O formato antigo (um .exe só) não tem o hash da pasta: precisa publicar o .zip.
    return publicado if publicado and "versao_hash" in publicado else None


def ler_cliente_publicado(con, banco) -> bytes:
    """O .zip, só se for exatamente o publicado (arquivo trocado no disco é recusado)."""
    publicado = cliente_publicado(con)
    try:
        conteudo = (_pasta_do_pacote(banco) / NOME_DO_PACOTE).read_bytes() if publicado else b""
    except OSError:
        conteudo = b""
    if not publicado or hashlib.sha256(conteudo).hexdigest() != publicado["sha256"]:
        raise ErroRegra("cliente_indisponivel", "O programa não está disponível ou foi alterado no servidor. "
                                                "Publique-o de novo.", 404)
    return conteudo


def conferir_versao(con, agora, maquina, hash_versao: str | None) -> str:
    """Confere o hash dos arquivos que o cliente apresenta a cada conexão.

    Máquina ativa com hash desconhecido OU sem hash nenhum fica suspeita: as
    duas coisas indicam um cliente que não é o oficial. A ocorrência é gravada
    quando a situação muda (não a cada sinal).
    """
    hash_versao = (hash_versao or "").strip().lower() or None
    if hash_versao is None:
        status = "ausente"
    elif con.execute("SELECT 1 FROM versoes_cliente WHERE hash = ? AND ativa = 1", (hash_versao,)).fetchone():
        status = "ok"
    else:
        status = "desconhecida"
    if (status, hash_versao) == (maquina["versao_status"], maquina["versao_hash"]):
        return status
    with transacao(con):
        con.execute("UPDATE maquinas SET versao_status = ?, versao_hash = ?, versao_conferida_em = ? WHERE id = ?",
                    (status, hash_versao, para_texto(agora), maquina["id"]))
        if status != "ok":
            _ocorrencia(con, agora, maquina, f"versao_{status}", Momento(agora),
                        detalhes={"hash_apresentado": hash_versao, "hash_anterior": maquina["versao_hash"]})
    return status


def maquinas_suspeitas(con) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM maquinas WHERE versao_status IN ('ausente', 'desconhecida') ORDER BY nome"
    ).fetchall()


# ------------------------------------------------------------------- fila

def conferir_fila(con, maquina, fila) -> dict | None:
    """Reconhece item reenviado pela fila do notebook ({instancia, seq}).

    Devolve a resposta guardada se o item já foi processado (a resposta
    anterior se perdeu no caminho); senão, None. A fila vive só na memória do
    cliente: instância nova a cada abertura e números pulados (itens de uma
    sessão que acabou) são normais, e não indício de adulteração.
    """
    if not fila:
        return None
    if not isinstance(fila, dict):
        raise ErroRegra("fila_invalida", "Item de fila sem instância ou sequência válida.")
    instancia, seq = str(fila.get("instancia") or ""), fila.get("seq")
    if not instancia or not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        raise ErroRegra("fila_invalida", "Item de fila sem instância ou sequência válida.")
    linha = con.execute(
        "SELECT resposta FROM fila_processados WHERE maquina_id = ? AND instancia = ? AND seq = ?",
        (maquina["id"], instancia, seq),
    ).fetchone()
    return json.loads(linha["resposta"]) if linha else None


def marcar_processado(con, maquina, fila, resposta: dict) -> None:
    if not fila:
        return
    with transacao(con):
        con.execute(
            "INSERT OR IGNORE INTO fila_processados (maquina_id, instancia, seq, resposta) VALUES (?, ?, ?, ?)",
            (maquina["id"], str(fila["instancia"]), fila["seq"], json.dumps(resposta)),
        )


# ------------------------------------------------------------------- sessões

def _registro_sessao(con, sessao, tipo, horario: str, **extras) -> None:
    cadeia.anexar(con, "registros_sessao", sessao_id=sessao["id"], tipo=tipo, horario=horario,
                  aluno_id=sessao["aluno_id"], maquina_id=sessao["maquina_id"], **extras)


def _sessao(con, sessao_id) -> sqlite3.Row:
    return con.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()


def _fechar_sessao(con, sessao, saida: str, tipo: str, motivo: str, momento: Momento | None = None) -> None:
    con.execute(
        "UPDATE sessoes SET saida = ?, tipo_encerramento = ?, motivo_encerramento = ? WHERE id = ?",
        (saida, tipo, motivo, sessao["id"]),
    )
    _registro_sessao(con, sessao, "saida", saida, tipo_encerramento=tipo, motivo_encerramento=motivo,
                     hora_notebook=momento.hora_evento if momento else None,
                     detalhe=_json(momento.bruto()) if momento else None)


def _marcar_suspeita(con, sessao_id, horario: str, motivo: str, detalhes=None) -> None:
    sessao = _sessao(con, sessao_id)
    con.execute("UPDATE sessoes SET suspeita = 1, motivo_suspeita = COALESCE(motivo_suspeita, ?) WHERE id = ?",
                (motivo, sessao_id))
    _registro_sessao(con, sessao, "suspeita", horario, detalhe=_json({"motivo": motivo, **(detalhes or {})}))


def _conferir_relogio(con, sessao_id, momento: Momento) -> None:
    """Relógio do notebook a mais de 5 min do servidor: marca a sessão (uma vez)."""
    if not momento.relogio_divergente:
        return
    sessao = _sessao(con, sessao_id)
    if sessao["revisar_relogio"]:
        return
    con.execute("UPDATE sessoes SET revisar_relogio = 1 WHERE id = ?", (sessao_id,))
    _registro_sessao(con, sessao, "revisar_relogio", para_texto(momento.horario),
                     hora_notebook=momento.hora_evento, detalhe=_json(momento.bruto()))


def marcar_inicio_do_servidor(con, agora) -> None:
    gravar_valor(con, "servidor_iniciado_em", para_texto(agora))


def em_carencia(con, agora) -> bool:
    """Nos 3 primeiros minutos depois que o servidor liga, ninguém é encerrado
    por falta de sinal: os notebooks precisam de tempo para voltar a falar
    com ele (e esvaziar a fila) depois de uma queda."""
    iniciado = obter_valor(con, "servidor_iniciado_em")
    if not iniciado:
        return False
    return de_texto(iniciado) <= agora < de_texto(iniciado) + CARENCIA_AO_LIGAR


def encerrar_sessoes_sem_sinal(con, agora) -> int:
    """Fecha como 'sem aviso' as sessões sem contato há mais de 3 minutos.

    Quem decide é o último CONTATO (hora do servidor). A saída gravada é o
    último sinal (hora do evento), não o momento da varredura.
    """
    if em_carencia(con, agora):
        return 0
    limite = para_texto(agora - LIMITE_SEM_SINAL)
    consulta = "SELECT * FROM sessoes WHERE saida IS NULL AND ultimo_contato < ? ORDER BY id"
    # Primeiro olha sem travar: quase sempre não há nada a fechar.
    if not con.execute(consulta, (limite,)).fetchone():
        return 0
    with transacao(con):
        vencidas = con.execute(consulta, (limite,)).fetchall()
        for sessao in vencidas:
            _fechar_sessao(con, sessao, sessao["ultimo_sinal"], "sem_aviso", MOTIVO_SEM_SINAL)
    return len(vencidas)


def _hash_token_sessao(token) -> str | None:
    if token is None:
        return None
    if not isinstance(token, str) or len(token) < 20:
        raise ErroRegra("token_sessao_invalido", "Token de sessão inválido.")
    return seguranca.hash_token(token)


def _abrir_sessao(con, agora, momento: Momento, maquina, aluno, origem, token_sessao, anterior=None) -> int:
    """Abre a sessão (dentro de `transacao()`), fechando antes as abertas da
    mesma máquina e as do mesmo aluno em outras máquinas."""
    entrada = para_texto(momento.horario)
    if anterior is not None and anterior["saida"]:
        entrada = max(entrada, anterior["saida"])
    aluno_id = aluno["id"] if aluno is not None else None
    if anterior is not None:  # retomada: continua a mesma sessão, com os dados dela
        email, turma = anterior["email"], anterior["turma"]
    else:
        email, turma = aluno["email"], aluno["turma"]
    abertas = con.execute(
        "SELECT * FROM sessoes WHERE saida IS NULL AND (maquina_id = ? OR (aluno_id IS NOT NULL AND aluno_id = ?)) "
        "ORDER BY id", (maquina["id"], aluno_id),
    ).fetchall()
    for sessao in abertas:
        motivo = MOTIVO_NOVO_LOGIN_MAQUINA if sessao["maquina_id"] == maquina["id"] else MOTIVO_NOVO_LOGIN_ALUNO
        saida = max(sessao["entrada"], min(sessao["ultimo_sinal"], entrada))
        _fechar_sessao(con, sessao, saida, "sem_aviso", motivo)

    cursor = con.execute(
        """INSERT INTO sessoes (aluno_id, maquina_id, origem, sessao_anterior_id, email, turma,
                                token_hash, entrada, ultimo_sinal, ultimo_contato)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (aluno_id, maquina["id"], origem, anterior["id"] if anterior is not None else None,
         email, turma, _hash_token_sessao(token_sessao), entrada, entrada, para_texto(agora)),
    )
    sessao_id = cursor.lastrowid
    detalhe = {k: v for k, v in {
        "email": email,
        "turma": turma,
        "numero_da_maquina": maquina["numero_fisico"],
        "sessao_anterior_id": anterior["id"] if anterior is not None else None,
        "hora_bruta": momento.bruto(),
    }.items() if v is not None}
    _registro_sessao(con, _sessao(con, sessao_id), "entrada", entrada, origem=origem,
                     hora_notebook=momento.hora_evento, detalhe=_json(detalhe))
    _conferir_relogio(con, sessao_id, momento)
    return sessao_id


def _alvo_tentativa(aluno, maquina) -> str:
    return f"{_alvo_aluno(aluno)} na maquina:{maquina['nome']}"


def _segundos_de_espera(aluno, agora) -> int:
    if aluno["tentativas_erradas"] < MAXIMO_PINS_ERRADOS or not aluno["ultimo_erro_em"]:
        return 0
    falta = (de_texto(aluno["ultimo_erro_em"]) + ESPERA_DEPOIS_DE_ERROS - agora).total_seconds()
    return max(0, math.ceil(falta))


def _erro_aguarde(segundos: int) -> ErroRegra:
    return ErroRegra("aguarde_para_tentar",
                     f"PIN errado 5 vezes seguidas. Aguarde {segundos} s para tentar de novo.",
                     429, segundos_restantes=segundos)


def _conferir_pin_ao_vivo(con, agora, cfg: Configuracao, maquina, aluno, pin, ao_acertar):
    """Confere o PIN na hora, com a regra de espera.

    A partir do 5º PIN errado seguido, cada nova tentativa só é aceita 30 s
    depois do último erro; a resposta diz quantos segundos faltam. O acerto
    zera a contagem. Cada erro vai para a auditoria com a máquina de origem.
    `ao_acertar(con)` roda dentro da mesma transação que zera a contagem.
    """
    espera = _segundos_de_espera(aluno, agora)
    if espera:
        with transacao(con):
            registrar_auditoria(con, agora, "maquina", maquina["id"], "pin_durante_espera",
                                _alvo_tentativa(aluno, maquina),
                                {"maquina": maquina["nome"], "segundos_restantes": espera})
        raise _erro_aguarde(espera)
    if aluno["pin_hash"] is None:
        raise ErroRegra("pin_nao_cadastrado", "Este aluno ainda não cadastrou o PIN.", 409)

    correto = seguranca.conferir_hash_pin(pin, cfg.pepper, aluno["pin_hash"])  # fora da transação

    erro, resultado = None, None
    with transacao(con):
        # Relê dentro da transação: outro pedido pode ter mudado o aluno
        # enquanto o PIN era conferido.
        atual = con.execute("SELECT * FROM alunos WHERE id = ?", (aluno["id"],)).fetchone()
        if atual["pin_hash"] != aluno["pin_hash"]:
            raise dados_nao_conferem()  # o PIN foi apagado ou trocado no meio do caminho
        espera = _segundos_de_espera(atual, agora)
        if espera:
            raise _erro_aguarde(espera)
        if not correto:
            erros = atual["tentativas_erradas"] + 1
            con.execute("UPDATE alunos SET tentativas_erradas = ?, ultimo_erro_em = ? WHERE id = ?",
                        (erros, para_texto(agora), aluno["id"]))
            registrar_auditoria(con, agora, "maquina", maquina["id"], "pin_errado", _alvo_tentativa(aluno, maquina),
                                {"maquina": maquina["nome"], "erros_seguidos": erros})
            # O erro só é lançado depois do COMMIT, para a tentativa ficar gravada.
            erro = (_erro_aguarde(math.ceil(ESPERA_DEPOIS_DE_ERROS.total_seconds()))
                    if erros >= MAXIMO_PINS_ERRADOS else dados_nao_conferem())
        else:
            con.execute("UPDATE alunos SET tentativas_erradas = 0, ultimo_erro_em = NULL WHERE id = ?", (aluno["id"],))
            resultado = ao_acertar(con)
    if erro:
        raise erro
    return resultado


def login_aluno(con, agora, cfg: Configuracao, maquina, email, turma, pin, token_sessao=None,
                momento: Momento | None = None) -> int:
    """Login com rede: confere o PIN na hora e abre a sessão. Devolve o id."""
    _validar_pin(pin)
    momento = momento or Momento(agora)
    aluno = _buscar_aluno(con, email, turma)
    if aluno is None:
        raise recusar_acesso_nao_autorizado(con, agora, maquina, email, turma, momento)
    _hash_token_sessao(token_sessao)  # valida antes de conferir o PIN
    return _conferir_pin_ao_vivo(
        con, agora, cfg, maquina, aluno, pin,
        lambda con: _abrir_sessao(con, agora, momento, maquina, aluno, "online", token_sessao),
    )


def _sessao_da_maquina(con, maquina, sessao_id) -> sqlite3.Row:
    sessao = con.execute(
        "SELECT * FROM sessoes WHERE id = ? AND maquina_id = ?", (sessao_id, maquina["id"])
    ).fetchone()
    if sessao is None:
        raise ErroRegra("sessao_nao_encontrada", "Sessão não encontrada nesta máquina.", 404)
    return sessao


def _exigir_aberta(sessao) -> None:
    if sessao["saida"] is not None:
        raise ErroRegra("sessao_encerrada", "Esta sessão já foi encerrada.", 409,
                        tipo_encerramento=sessao["tipo_encerramento"],
                        motivo_encerramento=sessao["motivo_encerramento"])


def registrar_sinal(con, agora, maquina, sessao_id, momento: Momento | None = None, bloqueada: bool = False) -> None:
    """`bloqueada`: a tela estava pedindo o PIN (a máquina está viva, mas sem uso)."""
    momento = momento or Momento(agora)
    with transacao(con):
        sessao = _sessao_da_maquina(con, maquina, sessao_id)
        _exigir_aberta(sessao)
        horario = max(para_texto(momento.horario), sessao["ultimo_sinal"])  # nunca anda para trás
        con.execute("UPDATE sessoes SET ultimo_sinal = ?, ultimo_contato = ? WHERE id = ?",
                    (horario, para_texto(agora), sessao["id"]))
        _registro_sessao(con, sessao, "sinal", horario, hora_notebook=momento.hora_evento,
                         detalhe=_json({"tela": "bloqueada"}) if bloqueada else None)
        _conferir_relogio(con, sessao["id"], momento)


def encerrar_sessao(con, agora, maquina, sessao_id, momento: Momento | None = None,
                    motivo: str = MOTIVO_NORMAL) -> None:
    """Encerramento normal. `motivo`: no notebook (Sair, Outro aluno), 50 min ou pelo painel."""
    momento = momento or Momento(agora)
    with transacao(con):
        sessao = _sessao_da_maquina(con, maquina, sessao_id)
        _exigir_aberta(sessao)
        saida = max(para_texto(momento.horario), sessao["ultimo_sinal"])
        _fechar_sessao(con, sessao, saida, "normal", motivo, momento)
        _conferir_relogio(con, sessao["id"], momento)


def encerrar_por_inatividade(con, agora, maquina, sessao_id, momento: Momento) -> None:
    """30 min na tela bloqueada. A saída é o momento do BLOQUEIO, não o de agora.
    Não é burla nem suspeita. Quem voltar faz login novo.

    A saída nunca fica antes do último sinal com a tela em uso: o notebook não
    consegue "encurtar" o tempo em que a máquina foi usada de fato.
    """
    with transacao(con):
        sessao = _sessao_da_maquina(con, maquina, sessao_id)
        _exigir_aberta(sessao)
        em_uso = con.execute("SELECT MAX(horario) AS h FROM registros_sessao WHERE sessao_id = ? AND tipo = 'sinal' "
                             "AND detalhe IS NULL", (sessao_id,)).fetchone()["h"]
        saida = max(sessao["entrada"], em_uso or "", min(para_texto(momento.horario), para_texto(agora)))
        _fechar_sessao(con, sessao, saida, "inatividade", MOTIVO_INATIVIDADE, momento)
        _conferir_relogio(con, sessao["id"], momento)


def confirmar_pin(con, agora, cfg: Configuracao, maquina, sessao_id, pin) -> None:
    """PIN pedido de novo depois que a tela apagou.

    Sempre conferido na hora (não há conferência "depois"), com a regra de
    espera; a sessão precisa estar aberta. Sem servidor, o notebook continua
    bloqueado.
    """
    sessao = _sessao_da_maquina(con, maquina, sessao_id)
    aluno = con.execute(SQL_ALUNO + " WHERE a.id = ?", (sessao["aluno_id"],)).fetchone() \
        if sessao["aluno_id"] is not None else None
    _validar_pin(pin)
    _exigir_aberta(sessao)
    if aluno is None or not aluno["ativo"]:
        raise aluno_desativado()

    def ao_acertar(con):
        con.execute("UPDATE sessoes SET ultimo_contato = ? WHERE id = ?", (para_texto(agora), sessao_id))

    _conferir_pin_ao_vivo(con, agora, cfg, maquina, aluno, pin, ao_acertar)


def retomar_sessao(con, agora, cfg: Configuracao, maquina, token_anterior, token_novo, momento: Momento,
                   pin=None) -> dict:
    """Retoma, com o token de sessão, uma sessão que o servidor fechou por
    falta de sinal enquanto o notebook seguia em uso (servidor ou rede fora).

    Cria uma sessão nova, marcada como 'retomada', ligada à anterior. Só vale
    para sessões fechadas por falta de sinal: uma sessão encerrada porque o
    mesmo aluno entrou em outra máquina NÃO pode ser retomada (desfaria o
    indício de PIN compartilhado).
    """
    if not token_anterior:
        raise ErroRegra("token_sessao_invalido", "Envie o token da sessão.")
    _hash_token_sessao(token_novo)
    anterior = con.execute("SELECT * FROM sessoes WHERE token_hash = ? AND maquina_id = ?",
                           (_hash_token_sessao(token_anterior), maquina["id"])).fetchone()
    if anterior is None:
        raise ErroRegra("sessao_nao_encontrada", "Sessão não encontrada nesta máquina.", 404)
    if anterior["saida"] is None:
        with transacao(con):
            con.execute("UPDATE sessoes SET ultimo_contato = ? WHERE id = ?", (para_texto(agora), anterior["id"]))
        return {"sessao_id": anterior["id"], "ja_aberta": True}
    if anterior["motivo_encerramento"] != MOTIVO_SEM_SINAL:
        raise ErroRegra("retomada_recusada",
                        "Esta sessão foi encerrada e não pode ser retomada. Faça login de novo.", 409,
                        motivo_encerramento=anterior["motivo_encerramento"])

    ja = con.execute("SELECT * FROM sessoes WHERE sessao_anterior_id = ? AND origem = 'retomada'",
                     (anterior["id"],)).fetchone()
    if ja is not None:
        # Retomada repetida (a resposta anterior se perdeu): devolve a mesma.
        with transacao(con):
            con.execute("UPDATE sessoes SET token_hash = ?, ultimo_contato = ? WHERE id = ?",
                        (_hash_token_sessao(token_novo), para_texto(agora), ja["id"]))
        return {"sessao_id": ja["id"], "ja_retomada": True}

    if con.execute("SELECT 1 FROM sessoes WHERE id > ? AND (aluno_id = ? OR maquina_id = ?)",
                   (anterior["id"], anterior["aluno_id"], maquina["id"])).fetchone():
        # Depois daquela sessão, o aluno entrou em outra máquina (ou outra pessoa
        # nesta): retomar, sem PIN, derrubaria uma sessão verificada.
        raise ErroRegra("retomada_recusada", "Houve outro login depois desta sessão. Faça login de novo.", 409)

    aluno = con.execute(SQL_ALUNO + " WHERE a.id = ?", (anterior["aluno_id"],)).fetchone() \
        if anterior["aluno_id"] is not None else None

    if aluno is None or not aluno["ativo"]:
        raise ErroRegra("retomada_recusada", MENSAGEM_ALUNO_DESATIVADO, 403)

    def criar(con):
        sessao_id = _abrir_sessao(con, agora, momento, maquina, aluno, "retomada", token_novo, anterior=anterior)
        if anterior["suspeita"]:
            _marcar_suspeita(con, sessao_id, para_texto(momento.horario), "retomada_de_sessao_suspeita",
                             {"sessao_anterior_id": anterior["id"]})
        return sessao_id

    if pin is None:
        with transacao(con):
            return {"sessao_id": criar(con)}
    _validar_pin(pin)
    return {"sessao_id": _conferir_pin_ao_vivo(con, agora, cfg, maquina, aluno, pin, criar)}


def sessoes_com_pin_compartilhado(con) -> list[sqlite3.Row]:
    """Sessões fechadas porque o mesmo aluno entrou em outra máquina."""
    return con.execute(
        """
        SELECT s.id, s.entrada, s.saida, s.turma, a.nome, m.nome AS maquina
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


# ------------------------------------------------------------- navegação
# 14/12/2026, autorizado pelo TI: os sites abertos no navegador do notebook,
# ligados ao aluno da sessão aberta naquela máquina naquele horário. O aviso
# fica fixo na tela de login do notebook.

NAVEGADORES = ("edge", "chrome", "firefox")
MAX_VISITAS_POR_PEDIDO = 500
MAX_URL = 2000
MAX_TITULO = 300


def sessao_no_horario(con, maquina_id: int, horario: datetime):
    """A sessão do Bastião que estava aberta na máquina naquele momento (ou None)."""
    texto = para_texto(horario)
    return con.execute(
        """SELECT id, aluno_id, email, turma FROM sessoes
            WHERE maquina_id = ? AND entrada <= ? AND (saida IS NULL OR saida >= ?)
            ORDER BY entrada DESC LIMIT 1""",
        (maquina_id, texto, texto),
    ).fetchone()


def registrar_navegacao(con, agora: datetime, maquina, visitas, hora_envio: str | None) -> int:
    """Grava as visitas mandadas pelo notebook. Devolve quantas eram novas.

    Cada visita: {"navegador", "horario" (ISO com fuso, relógio do notebook),
    "url" (só http/https), "titulo"}. A hora é corrigida pela diferença de
    relógios, como os sinais. Reenvio da mesma visita não grava de novo.
    """
    if not isinstance(visitas, list) or len(visitas) > MAX_VISITAS_POR_PEDIDO:
        raise ErroRegra("visitas_invalidas", f"Mande uma lista de até {MAX_VISITAS_POR_PEDIDO} visitas.", 422)
    limpas = []
    for v in visitas:
        if not isinstance(v, dict):
            raise ErroRegra("visitas_invalidas", "Visita inválida.", 422)
        navegador, url, titulo = v.get("navegador"), v.get("url"), v.get("titulo") or None
        if navegador not in NAVEGADORES:
            raise ErroRegra("visitas_invalidas", "Navegador desconhecido.", 422)
        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
            raise ErroRegra("visitas_invalidas", "Só endereços http e https.", 422)
        if titulo is not None and not isinstance(titulo, str):
            raise ErroRegra("visitas_invalidas", "Título inválido.", 422)
        if not v.get("horario"):
            raise ErroRegra("visitas_invalidas", "Visita sem horário.", 422)
        momento = momento_do_evento(agora, v.get("horario"), hora_envio)
        limpas.append((navegador, url[:MAX_URL], titulo[:MAX_TITULO] if titulo else None, momento))

    novas = 0
    with transacao(con):
        for navegador, url, titulo, momento in limpas:
            if con.execute("SELECT 1 FROM navegacao WHERE maquina_id = ? AND hora_notebook = ? AND url = ? "
                           "AND navegador = ?", (maquina["id"], momento.hora_evento, url, navegador)).fetchone():
                continue
            sessao = sessao_no_horario(con, maquina["id"], momento.horario)
            cadeia.anexar(
                con, "navegacao",
                recebido_em=para_texto(agora), maquina_id=maquina["id"], horario=para_texto(momento.horario),
                hora_notebook=momento.hora_evento, navegador=navegador, url=url, titulo=titulo,
                sessao_id=sessao["id"] if sessao else None, aluno_id=sessao["aluno_id"] if sessao else None,
                email=sessao["email"] if sessao else None, turma=sessao["turma"] if sessao else None,
            )
            novas += 1
    return novas
