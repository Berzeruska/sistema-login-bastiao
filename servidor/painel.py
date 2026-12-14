"""Painel web (módulo 3): Flask + Jinja, sem framework de front-end.

- Login de professor e adm (usuário fixo "adm") por cookie de sessão assinado.
- Proteção CSRF em todo formulário: cada sessão tem um token, que vai num
  campo oculto e é conferido em todo POST.
- Professor com senha inicial troca a senha antes de usar qualquer outra tela.
- Tudo o que muda dados passa pelas mesmas funções de `regras`, que gravam
  na auditoria. O painel só lê o banco e chama essas funções.
"""

import hashlib
import hmac
import io
import json
import re
import secrets
import uuid
from datetime import datetime, time, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import (Blueprint, abort, current_app, flash, g, make_response, redirect, render_template, request,
                   send_file, session, url_for)

from . import regras
from .banco import FUSO_TELA, de_texto, obter_valor, para_tela, para_texto
from .regras import ADM_AUTENTICADO, ErroRegra, chave_nome

painel = Blueprint("painel", __name__, url_prefix="/painel")

LIMITE_LINHAS = 500

ROTULOS_OCORRENCIA = {
    "fila_adulterada": "Fila do notebook alterada",
    "fila_apagada": "Fila do notebook apagada",
    "fila_reiniciada": "Fila do notebook trocada por outra",
    "fila_com_lacuna": "Itens da fila faltando",
    # Chaves = tipos gravados na cadeia de hash (não mudam); só o texto mostrado muda.
    "cliente_encerrado_a_forca": "Cliente encerrado sem aviso (bateria, falta de energia ou à força)",
    "uso_sem_sessao": "Tela de verificação empurrada para trás com a máquina em uso",
    "janela_contornada": "Tela de verificação minimizada ou escondida com a máquina em uso",
    "versao_desconhecida": "Cliente com versão não reconhecida",
    "versao_ausente": "Máquina ativa sem versão do cliente",
    "fechado_a_forca": "Bastião fechado à força (sem a senha mestra e sem o Windows desligar)",
    "desligamento_inesperado": "Desligamento inesperado (falta de energia, bateria ou botão segurado)",
    "senha_mestra_usada": "MANUTENÇÃO — senha mestra usada",
}

ROTULOS_SUSPEITA = {
    "retomada_de_sessao_suspeita": "Retomada de uma sessão suspeita",
}

TITULO_BURLA = "BURLA DO LOGIN"
INSTRUCAO_BURLA = "BURLA DO LOGIN — verifique a sala, investigue quem burlou e cheque o notebook."

NOMES_TURNO = {"manha": "Manhã", "tarde": "Tarde", "noite": "Noite"}


# ================================================================ apoio

def banco():
    from .api import banco as banco_da_api
    return banco_da_api()


def limitar_por_ip(nome: str) -> None:
    from .api import limitar_por_ip as limitar_na_api
    limitar_na_api(nome)


def tentativa_de_senha():
    from .api import tentativa_de_senha as tentativa_na_api
    return tentativa_na_api()


def agora():
    return current_app.config["RELOGIO"]()


def _versao(senha_hash: str) -> str:
    return hashlib.sha256(senha_hash.encode()).hexdigest()[:16]


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def usuario_atual() -> dict | None:
    """Quem está logado, conferido no banco a cada pedido: professor
    desativado ou senha trocada em outro lugar derrubam a sessão."""
    tipo = session.get("tipo")
    if tipo == "adm":
        linha = banco().execute("SELECT senha_hash FROM adm WHERE id = 1").fetchone()
        if linha and hmac.compare_digest(session.get("v", ""), _versao(linha["senha_hash"])):
            return {"tipo": "adm", "id": None, "nome": "Adm", "trocar_senha": False}
    elif tipo == "professor":
        prof = banco().execute("SELECT * FROM professores WHERE id = ?", (session.get("id"),)).fetchone()
        if prof and prof["ativo"] and hmac.compare_digest(session.get("v", ""), _versao(prof["senha_hash"])):
            return {"tipo": prof["papel"], "id": prof["id"], "nome": prof["nome"],
                    "trocar_senha": bool(prof["trocar_senha"])}
    return None


def exigir_login(*papeis: str):
    """Sem papéis: qualquer pessoa logada (adm, professor ou operador)."""
    def decorador(visao):
        @wraps(visao)
        def envolvida(*args, **kwargs):
            usuario = usuario_atual()
            if usuario is None:
                session.clear()
                return redirect(url_for("painel.login"))
            if usuario["trocar_senha"] and request.endpoint != "painel.trocar_senha":
                flash("Primeiro acesso: troque a senha inicial antes de continuar.", "aviso")
                return redirect(url_for("painel.trocar_senha"))
            if papeis and usuario["tipo"] not in papeis:
                abort(403)
            g.usuario = usuario
            return visao(*args, **kwargs)
        return envolvida
    return decorador


def ator_id() -> int | None:
    """Id do professor ou operador; None quando é o adm."""
    return g.usuario["id"]


def executar(funcao, *args, sucesso: str | None = None, **kwargs):
    """Chama uma regra; recusa vira mensagem na tela, não erro 500."""
    try:
        resultado = funcao(*args, **kwargs)
    except ErroRegra as erro:
        flash(erro.mensagem, "erro")
        return None, False
    if sucesso:
        flash(sucesso, "ok")
    return resultado, True


def sem_cache(resposta):
    resposta = make_response(resposta)
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@painel.before_request
def conferir_csrf():
    if request.endpoint == "painel.publicar_programa" and (usuario_atual() or {}).get("tipo") == "adm":
        from . import pacote
        # O .zip do programa passa de 2 MB: só aqui, e só com o adm logado, o limite sobe.
        request.max_content_length = pacote.MAXIMO_ZIP + 1024 * 1024
    if request.method == "POST":
        enviado = request.form.get("csrf", "")
        esperado = session.get("csrf", "")
        if not enviado or not esperado or not hmac.compare_digest(enviado, esperado):
            abort(400, "Formulário expirado ou inválido. Volte e tente de novo.")


@painel.after_request
def cabecalhos_de_seguranca(resposta):
    resposta.headers.setdefault("X-Frame-Options", "DENY")
    resposta.headers.setdefault("X-Content-Type-Options", "nosniff")
    resposta.headers.setdefault("Referrer-Policy", "same-origin")
    resposta.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; style-src 'self'; script-src 'none'; form-action 'self'")
    return resposta




@painel.app_context_processor
def contexto():
    usuario = getattr(g, "usuario", None)
    return {"csrf_token": csrf_token, "usuario": usuario,
            "banco_demo": obter_valor(banco(), "banco_demo") == "1",
            # Faixa vermelha no topo: só os casos de BURLA DO LOGIN ainda não verificados.
            "burlas_pendentes": regras.burlas_nao_verificadas(banco()) if usuario else 0,
            # Faixa amarela: alunos com 5 PINs errados seguidos (aviso, não incidente).
            "pins_a_redefinir": len(regras.alunos_para_redefinir_pin(banco())) if usuario else 0,
            "instrucao_burla": INSTRUCAO_BURLA, "titulo_burla": TITULO_BURLA}


@painel.app_template_filter("hora")
def filtro_hora(texto):
    return para_tela(texto)


# ================================================================ login

@painel.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        if usuario_atual():
            return redirect(url_for("painel.sessoes"))
        csrf_token()
        return render_template("painel/login.html")

    usuario = request.form.get("usuario", "").strip()
    senha = request.form.get("senha", "")
    try:
        limitar_por_ip("painel_ip")
    except ErroRegra as erro:
        flash(erro.mensagem, "erro")
        return render_template("painel/login.html", usuario_digitado=usuario), erro.status
    try:
        with tentativa_de_senha():
            if usuario.casefold() == regras.USUARIO_ADM:
                regras.autenticar_adm(banco(), agora(), senha)
                dados = {"tipo": "adm", "v": _versao(regras.hash_senha_adm(banco()))}
            else:
                prof = regras.autenticar_professor(banco(), agora(), usuario, senha)
                dados = {"tipo": "professor", "id": prof["id"], "v": _versao(prof["senha_hash"])}
    except ErroRegra as erro:
        mensagem = erro.mensagem if erro.codigo in ("limite_de_pedidos", "professor_inativo") \
            else "Usuário ou senha incorretos."
        flash(mensagem, "erro")
        return render_template("painel/login.html", usuario_digitado=usuario), 429 if erro.status == 429 else 401
    session.clear()  # nova sessão a cada login (evita fixação de sessão)
    session.permanent = True
    session.update(dados)
    csrf_token()
    return redirect(url_for("painel.sessoes"))


@painel.post("/sair")
def sair():
    session.clear()
    flash("Você saiu do painel.", "ok")
    return redirect(url_for("painel.login"))


@painel.route("/trocar-senha", methods=["GET", "POST"])
@exigir_login()
def trocar_senha():
    if request.method == "POST":
        atual, nova = request.form.get("atual", ""), request.form.get("nova", "")
        try:
            limitar_por_ip("painel_ip")  # aqui também se confere a senha atual
        except ErroRegra as erro:
            flash(erro.mensagem, "erro")
            return redirect(url_for("painel.trocar_senha"))
        if nova != request.form.get("confirmacao", ""):
            flash("A confirmação não bate com a senha nova.", "erro")
        elif g.usuario["tipo"] == "adm":
            _, ok = executar(regras.trocar_senha_adm, banco(), agora(), atual, nova, sucesso="Senha do adm trocada.")
            if ok:
                session["v"] = _versao(regras.hash_senha_adm(banco()))
                return redirect(url_for("painel.sessoes"))
        else:
            _, ok = executar(regras.trocar_senha_professor, banco(), agora(), g.usuario["id"], atual, nova,
                             sucesso="Senha trocada.")
            if ok:
                prof = banco().execute("SELECT senha_hash FROM professores WHERE id = ?", (g.usuario["id"],)).fetchone()
                session["v"] = _versao(prof["senha_hash"])
                return redirect(url_for("painel.sessoes"))
    minimo = regras.TAMANHO_MINIMO_SENHA_ADM if g.usuario["tipo"] == "adm" else regras.TAMANHO_MINIMO_SENHA_PROFESSOR
    return render_template("painel/trocar_senha.html", minimo=minimo)


@painel.get("/")
def inicio():
    return redirect(url_for("painel.sessoes"))


# ============================================================== sessões

def _faixa_do_dia(dia):
    inicio = datetime.combine(dia, time(0, 0), FUSO_TELA)
    return para_texto(inicio), para_texto(inicio + timedelta(days=1))


def _no_turno(entrada_utc: str, faixa: list[str]) -> bool:
    local = de_texto(entrada_utc).astimezone(FUSO_TELA).strftime("%H:%M")
    return faixa[0] <= local < faixa[1]


def marcas_da_sessao(s, motivos_extras: list[str]) -> list[dict]:
    """Por que esta sessão chama atenção. `alerta` = linha destacada."""
    marcas = []
    if s["motivo_encerramento"] == regras.MOTIVO_NOVO_LOGIN_ALUNO:
        marcas.append({"texto": "Mesmo aluno entrou em outra máquina (indício de PIN compartilhado)", "alerta": True})
    motivos = []
    for motivo in ([s["motivo_suspeita"]] if s["motivo_suspeita"] else []) + motivos_extras:
        if motivo not in motivos:
            motivos.append(motivo)
    for motivo in motivos:
        marcas.append({"texto": ROTULOS_SUSPEITA.get(motivo, f"Suspeita: {motivo}"), "alerta": True})
    if s["revisar_relogio"]:
        marcas.append({"texto": "Relógio do notebook fora por mais de 5 min", "alerta": True})
    if s["origem"] == "retomada":
        marcas.append({"texto": "Sessão retomada (o servidor tinha encerrado por falta de sinal)", "alerta": True})
    return marcas


def descrever_encerramento(s) -> str:
    if s["saida"] is None:
        return "em uso"
    if s["tipo_encerramento"] == "normal":
        return "normal"
    if s["tipo_encerramento"] == "inatividade":
        return regras.DESCRICAO_MOTIVO[regras.MOTIVO_INATIVIDADE]
    return "sem aviso — " + regras.DESCRICAO_MOTIVO.get(s["motivo_encerramento"], s["motivo_encerramento"] or "")


@painel.get("/sessoes")
@exigir_login()
def sessoes():
    filtros = {k: request.args.get(k, "").strip() for k in ("data", "turno", "turma", "maquina", "aluno", "suspeitas")}
    turnos = current_app.config["BASTIAO"].turnos_validos()
    con = banco()
    hoje = agora().astimezone(FUSO_TELA).date()
    try:
        dia = datetime.strptime(filtros["data"], "%Y-%m-%d").date() if filtros["data"] else None
    except ValueError:
        flash("Data inválida.", "erro")
        dia = None
    if dia:
        de, ate = _faixa_do_dia(dia)
        periodo = f"dia {dia.strftime('%d/%m/%Y')}"
    else:
        de, _ = _faixa_do_dia(hoje - timedelta(days=6))
        ate = para_texto(agora() + timedelta(days=1))
        periodo = "últimos 7 dias"

    sql = """SELECT s.*, a.nome AS aluno_nome, m.nome AS maquina_nome, m.numero_fisico
               FROM sessoes s
               LEFT JOIN alunos a ON a.id = s.aluno_id
               JOIN maquinas m ON m.id = s.maquina_id
              WHERE s.entrada >= ? AND s.entrada < ?"""
    parametros = [de, ate]
    if filtros["maquina"].isdigit():
        sql += " AND s.maquina_id = ?"
        parametros.append(int(filtros["maquina"]))
    linhas = con.execute(sql + " ORDER BY s.entrada DESC", parametros).fetchall()

    faixa = turnos.get(filtros["turno"])
    turma_chave, aluno_chave = regras.chave_turma(filtros["turma"]), chave_nome(filtros["aluno"])
    escolhidas = []
    for s in linhas:
        if faixa and not _no_turno(s["entrada"], faixa):
            continue
        if turma_chave and regras.chave_turma(s["turma"]) != turma_chave:
            continue
        if aluno_chave and aluno_chave not in chave_nome(s["aluno_nome"]) and aluno_chave not in (s["email"] or ""):
            continue
        escolhidas.append(s)

    # Todos os motivos de suspeita gravados na cadeia (uma sessão pode ter mais de um).
    extras: dict[int, list[str]] = {}
    if escolhidas:
        marcadores = ",".join("?" * len(escolhidas))
        for r in con.execute(f"SELECT sessao_id, detalhe FROM registros_sessao WHERE tipo = 'suspeita' "
                             f"AND sessao_id IN ({marcadores}) ORDER BY id", [s["id"] for s in escolhidas]):
            extras.setdefault(r["sessao_id"], []).append(json.loads(r["detalhe"] or "{}").get("motivo"))

    resultado = []
    for s in escolhidas:
        marcas = marcas_da_sessao(s, [m for m in extras.get(s["id"], []) if m])
        if filtros["suspeitas"] and not any(m["alerta"] for m in marcas):
            continue
        resultado.append({
            "s": s, "marcas": marcas, "alerta": any(m["alerta"] for m in marcas),
            "aluno": s["aluno_nome"] or "—", "email": s["email"], "turma": s["turma"] or "—",
            "encerramento": descrever_encerramento(s),
        })
    maquinas = con.execute("SELECT id, nome, numero_fisico FROM maquinas ORDER BY nome").fetchall()
    return render_template("painel/sessoes.html", linhas=resultado[:LIMITE_LINHAS], total=len(resultado),
                           limite=LIMITE_LINHAS, filtros=filtros, turnos=turnos, nomes_turno=NOMES_TURNO,
                           maquinas=maquinas, periodo=periodo, lista_turmas=regras.listar_turmas(con))


# ============================================================ navegação

NOMES_NAVEGADOR = {"edge": "Edge", "chrome": "Chrome", "firefox": "Firefox"}


@painel.get("/navegacao")
@exigir_login("adm", "professor")
def navegacao():
    """Sites abertos em cada notebook, com o aluno logado no Bastião naquele
    momento (14/12/2026, autorizado pelo TI). Operador não vê."""
    filtros = {k: request.args.get(k, "").strip()
               for k in ("data", "turma", "maquina", "aluno", "site", "sessao", "sem_login")}
    con = banco()
    hoje = agora().astimezone(FUSO_TELA).date()
    try:
        dia = datetime.strptime(filtros["data"], "%Y-%m-%d").date() if filtros["data"] else None
    except ValueError:
        flash("Data inválida.", "erro")
        dia = None
    sql = """SELECT n.*, a.nome AS aluno_nome, m.nome AS maquina_nome, m.numero_fisico
               FROM navegacao n
               JOIN maquinas m ON m.id = n.maquina_id
               LEFT JOIN alunos a ON a.id = n.aluno_id
              WHERE 1 = 1"""
    parametros: list = []
    if filtros["sessao"].isdigit():
        sql += " AND n.sessao_id = ?"
        parametros.append(int(filtros["sessao"]))
        periodo = f"sessão nº {filtros['sessao']}"
    else:
        if dia:
            de, ate = _faixa_do_dia(dia)
            periodo = f"dia {dia.strftime('%d/%m/%Y')}"
        else:
            de, _ = _faixa_do_dia(hoje - timedelta(days=6))
            ate = para_texto(agora() + timedelta(days=1))
            periodo = "últimos 7 dias"
        sql += " AND n.horario >= ? AND n.horario < ?"
        parametros += [de, ate]
    if filtros["maquina"].isdigit():
        sql += " AND n.maquina_id = ?"
        parametros.append(int(filtros["maquina"]))
    if filtros["sem_login"]:
        sql += " AND n.sessao_id IS NULL"
    if filtros["site"]:
        sql += " AND (instr(lower(n.url), ?) > 0 OR instr(lower(coalesce(n.titulo, '')), ?) > 0)"
        parametros += [filtros["site"].lower()] * 2
    linhas = con.execute(sql + " ORDER BY n.horario DESC, n.id DESC", parametros).fetchall()

    turma_chave, aluno_chave = regras.chave_turma(filtros["turma"]), chave_nome(filtros["aluno"])
    resultado = []
    for n in linhas:
        if turma_chave and regras.chave_turma(n["turma"]) != turma_chave:
            continue
        if aluno_chave and aluno_chave not in chave_nome(n["aluno_nome"]) and aluno_chave not in (n["email"] or ""):
            continue
        resultado.append({"n": n, "navegador": NOMES_NAVEGADOR.get(n["navegador"], n["navegador"])})
    maquinas = con.execute("SELECT id, nome, numero_fisico FROM maquinas ORDER BY nome").fetchall()
    return render_template("painel/navegacao.html", linhas=resultado[:LIMITE_LINHAS], total=len(resultado),
                           limite=LIMITE_LINHAS, filtros=filtros, maquinas=maquinas, periodo=periodo,
                           lista_turmas=regras.listar_turmas(con))


# ========================================================== ocorrências

def _linha_ocorrencia(o) -> dict:
    detalhes = json.loads(o["detalhes"] or "{}")
    detalhes.pop("hora_bruta", None)
    return {"o": o, "rotulo": ROTULOS_OCORRENCIA.get(o["tipo"], o["tipo"]),
            "detalhes": ", ".join(f"{k}: {v}" for k, v in detalhes.items() if v not in (None, ""))}


@painel.get("/ocorrencias")
@exigir_login()
def ocorrencias():
    """BURLA DO LOGIN (severidade alta) fica num quadro próprio, no topo; as
    ocorrências comuns vêm embaixo, com o filtro por tipo."""
    tipo = request.args.get("tipo", "")
    comuns = {k: v for k, v in ROTULOS_OCORRENCIA.items() if k not in regras.TIPOS_BURLA_DO_LOGIN}
    sql = f"""SELECT o.*, m.nome AS maquina_nome, m.numero_fisico, a.nome AS aluno_nome, s.turma AS aluno_turma
               FROM ocorrencias o
               JOIN maquinas m ON m.id = o.maquina_id
               LEFT JOIN sessoes s ON s.id = o.sessao_id
               LEFT JOIN alunos a ON a.id = o.aluno_id
              WHERE o.tipo NOT IN ({",".join("?" * len(regras.TIPOS_BURLA_DO_LOGIN))})"""
    parametros = list(regras.TIPOS_BURLA_DO_LOGIN)
    if tipo in comuns:
        sql += " AND o.tipo = ?"
        parametros.append(tipo)
    con = banco()
    linhas = [_linha_ocorrencia(o) for o in
              con.execute(sql + f" ORDER BY o.horario DESC, o.id DESC LIMIT {LIMITE_LINHAS}", parametros)]
    burlas = []
    for o in regras.ocorrencias_de_burla(con, limite=LIMITE_LINHAS):
        linha = _linha_ocorrencia(o)
        if o["verificado_em"]:
            linha["verificado_por"] = o["verificado_por_professor"] or "Adm"
        burlas.append(linha)
    return render_template("painel/ocorrencias.html", linhas=linhas, tipos=comuns, tipo=tipo,
                           burlas=burlas, recusas=regras.acessos_nao_autorizados(con),
                           maquinas_suspeitas=regras.maquinas_suspeitas(con))


@painel.post("/ocorrencias/<int:ocorrencia_id>/verificado")
@exigir_login()
def verificar_burla(ocorrencia_id):
    """Check "verificado": um clique, sem campo de texto. Quem e quando vão
    para a auditoria; o caso sai da faixa vermelha."""
    executar(regras.verificar_burla_do_login, banco(), agora(), ator_id(), ocorrencia_id,
             sucesso="Caso marcado como verificado.")
    return redirect(url_for("painel.ocorrencias") + "#burla-do-login")


@painel.get("/uso-sem-registro")
@exigir_login()
def uso_sem_registro():
    eventos = banco().execute("""SELECT e.*, m.nome AS maquina_nome FROM eventos e
                                 JOIN maquinas m ON m.id = e.maquina_id
                                 ORDER BY e.recebido_em DESC LIMIT 200""").fetchall()
    return render_template("painel/uso_sem_registro.html", eventos=eventos)


# ============================================================== turmas

def _turma_por_id(texto):
    if not (texto or "").isdigit():
        return None
    return banco().execute("SELECT * FROM turmas WHERE id = ?", (int(texto),)).fetchone()


@painel.get("/turmas")
@exigir_login()
def turmas():
    con = banco()
    escolhida = _turma_por_id(request.args.get("turma"))
    alunos, liberada_ate = [], None
    if escolhida:
        for a in con.execute("SELECT * FROM alunos WHERE turma_id = ? ORDER BY ativo DESC, nome", (escolhida["id"],)):
            alunos.append({"a": a, "espera": regras._segundos_de_espera(a, agora())})
        liberada_ate = regras.liberacao_ativa(con, agora(), escolhida["id"])
    notebooks = con.execute("SELECT nome, numero_fisico FROM maquinas WHERE revogada_em IS NULL "
                            "ORDER BY numero_fisico, nome").fetchall()
    return render_template("painel/turmas.html", turmas=regras.listar_turmas(con), alunos=alunos,
                           amarelos=regras.alunos_para_redefinir_pin(con), maximo=regras.MAXIMO_PINS_ERRADOS,
                           escolhida=escolhida, liberada_ate=liberada_ate, notebooks=notebooks)


@painel.post("/mandar-ao-login")
@exigir_login("professor", "adm")
def mandar_ao_login():
    """Encerra a sessão aberta em todos os notebooks, ou num só, e os deixa no login."""
    nome = request.form.get("maquina") or None
    executar(regras.mandar_ao_login, banco(), agora(), ator_id(), nome,
             sucesso=f"{'O notebook ' + nome if nome else 'Todos os notebooks'} vão ao login em até ~1 minuto "
                     "(com internet). Quem estava usando entra de novo.")
    return redirect(url_for("painel.turmas", turma=request.form.get("turma") or None))


@painel.route("/turmas/<int:turma_id>/refazer-pin", methods=["GET", "POST"])
@exigir_login("adm")
def refazer_pin_da_turma(turma_id):
    """Destrutivo: confirmação que nomeia a turma e a contagem (como o "Excluir PIN")."""
    turma = _turma_por_id(str(turma_id))
    if turma is None:
        flash("Turma não encontrada.", "erro")
        return redirect(url_for("painel.turmas"))
    quantos = regras.quantos_com_pin(banco(), turma_id)
    if request.method == "GET" or request.form.get("confirmado") != "sim":
        return render_template("painel/confirmar_refazer_pin.html", turma=turma, quantos=quantos)
    feitos, ok = executar(regras.refazer_pin_da_turma, banco(), agora(), ADM_AUTENTICADO, turma_id)
    if ok:
        flash(f"PIN de {feitos} aluno(s) da turma {turma['nome']} excluído. Todos criam outro em “Crie seu PIN” "
              "no próximo acesso.", "ok")
    return redirect(url_for("painel.turmas", turma=turma_id))


@painel.post("/turmas/liberar")
@exigir_login("professor", "operador", "adm")
def liberar_turma():
    turma = _turma_por_id(request.form.get("turma"))
    if turma is None:
        flash("Turma não encontrada.", "erro")
        return redirect(url_for("painel.turmas"))
    fim, ok = executar(regras.liberar_cadastro, banco(), agora(), ator_id(), turma["nome"])
    if ok:
        flash(f"Cadastro de PIN da turma {turma['nome']} liberado até {para_tela(para_texto(fim))[-8:-3]}.", "ok")
    return redirect(url_for("painel.turmas", turma=turma["id"]))


@painel.route("/alunos/<int:aluno_id>/apagar-pin", methods=["GET", "POST"])
@exigir_login()
def apagar_pin(aluno_id):
    """Um aluno por vez, sempre com uma confirmação que diz o nome dele.

    Sem senha (quem está aqui já entrou no painel). O GET mostra a pergunta;
    o POST só apaga se vier do botão dessa pergunta (campo `confirmado`).
    """
    aluno, ok = executar(regras._aluno, banco(), aluno_id)
    if not ok:
        return redirect(url_for("painel.turmas"))
    if request.method == "GET" or request.form.get("confirmado") != "sim":
        return render_template("painel/confirmar_apagar_pin.html", aluno=aluno)
    executar(regras.apagar_pin, banco(), agora(), ator_id(), aluno_id,
             sucesso=f"PIN de {aluno['nome']} excluído. Ele já pode criar outro em “Primeiro acesso”.")
    return redirect(url_for("painel.turmas", turma=aluno["turma_id"]))


@painel.post("/alunos/<int:aluno_id>/zerar-tentativas")
@exigir_login("professor", "adm")
def zerar_tentativas(aluno_id):
    executar(regras.zerar_tentativas_aluno, banco(), agora(), ator_id(), aluno_id,
             sucesso="Contagem de erros zerada: o aluno pode tentar de novo.")
    return redirect(url_for("painel.turmas", turma=request.form.get("turma", "")))


# =================================================== turmas e alunos (adm)

@painel.post("/turmas")
@exigir_login("adm")
def criar_turma():
    turma_id, ok = executar(regras.criar_turma, banco(), agora(), ADM_AUTENTICADO, request.form.get("nome"),
                            sucesso="Turma criada.")
    return redirect(url_for("painel.turmas", turma=turma_id if ok else None))


@painel.post("/turmas/<int:turma_id>/excluir")
@exigir_login("adm")
def excluir_turma(turma_id):
    executar(regras.excluir_turma, banco(), agora(), ADM_AUTENTICADO, turma_id, sucesso="Turma excluída.")
    return redirect(url_for("painel.turmas"))


def _dominios() -> tuple:
    return current_app.config["BASTIAO"].dominios_validos()


@painel.route("/alunos/novo", methods=["GET", "POST"])
@exigir_login("adm")
def novo_aluno():
    if request.method == "POST":
        f = request.form
        aluno_id, ok = executar(regras.criar_aluno, banco(), agora(), ADM_AUTENTICADO, f.get("nome"), f.get("email"),
                                f.get("turma"), _dominios(), sucesso="Aluno cadastrado.")
        if ok:
            return redirect(url_for("painel.turmas", turma=regras._aluno(banco(), aluno_id)["turma_id"]))
        dados = f
    else:
        turma = _turma_por_id(request.args.get("turma"))
        dados = {"turma": turma["nome"] if turma else ""}
    return render_template("painel/aluno.html", dados=dados, aluno=None, turmas=regras.listar_turmas(banco()))


@painel.post("/alunos/<int:aluno_id>/ativo")
@exigir_login("adm")
def aluno_ativo(aluno_id):
    ativo = request.form.get("ativo") == "1"
    executar(regras.definir_aluno_ativo, banco(), agora(), ADM_AUTENTICADO, aluno_id, ativo,
             sucesso="Aluno reativado." if ativo else "Aluno desativado: não entra mais. O histórico dele fica.")
    aluno, ok = executar(regras._aluno, banco(), aluno_id)
    return redirect(url_for("painel.turmas", turma=aluno["turma_id"] if ok else None))


@painel.route("/alunos/<int:aluno_id>/editar", methods=["GET", "POST"])
@exigir_login("adm")
def editar_aluno(aluno_id):
    aluno, ok = executar(regras._aluno, banco(), aluno_id)
    if not ok:
        return redirect(url_for("painel.turmas"))
    if request.method == "POST":
        f = request.form
        _, ok = executar(regras.alterar_aluno, banco(), agora(), ADM_AUTENTICADO, aluno_id, f.get("nome"),
                         f.get("email"), f.get("turma"), _dominios(), sucesso="Cadastro atualizado.")
        if ok:
            return redirect(url_for("painel.turmas", turma=regras._aluno(banco(), aluno_id)["turma_id"]))
    return render_template("painel/aluno.html", dados=request.form if request.method == "POST" else aluno,
                           aluno=aluno, turmas=regras.listar_turmas(banco()))


# ======================================================== professores (adm)

@painel.route("/professores", methods=["GET", "POST"])
@exigir_login("adm")
def professores():
    if request.method == "POST":
        nome, usuario = request.form.get("nome", ""), request.form.get("usuario", "")
        papel = request.form.get("papel", "professor")
        _, ok = executar(regras.criar_professor, banco(), agora(), ADM_AUTENTICADO, usuario, nome,
                         request.form.get("senha", ""), papel,
                         sucesso=f"{papel.capitalize()} {nome.strip()} criado. Ele troca a senha no primeiro acesso.")
        if ok:
            return redirect(url_for("painel.professores"))
    busca = request.args.get("q", "")
    return render_template("painel/professores.html", professores=regras.listar_professores(banco(), busca),
                           busca=busca, minimo=regras.TAMANHO_MINIMO_SENHA_PROFESSOR,
                           form=request.form if request.method == "POST" else {})


@painel.post("/professores/<int:professor_id>/ativo")
@exigir_login("adm")
def professor_ativo(professor_id):
    ativo = request.form.get("ativo") == "1"
    executar(regras.definir_professor_ativo, banco(), agora(), ADM_AUTENTICADO, professor_id, ativo,
             sucesso="Login ativado." if ativo else "Login desativado: o acesso dele deixa de valer na hora.")
    return redirect(url_for("painel.professores", q=request.form.get("q", "")))


@painel.post("/professores/<int:professor_id>/senha")
@exigir_login("adm")
def professor_senha(professor_id):
    executar(regras.redefinir_senha_professor, banco(), agora(), ADM_AUTENTICADO, professor_id,
             request.form.get("senha", ""), sucesso="Senha inicial redefinida. Ele troca no próximo acesso.")
    return redirect(url_for("painel.professores", q=request.form.get("q", "")))


# =========================================================== máquinas (adm)

@painel.get("/maquinas")
@exigir_login("adm")
def maquinas():
    con = banco()
    lista = con.execute("""SELECT m.*, (SELECT MAX(ultimo_contato) FROM sessoes WHERE maquina_id = m.id) AS ultimo_uso
                             FROM maquinas m ORDER BY m.nome""").fetchall()
    versoes = con.execute("SELECT * FROM versoes_cliente ORDER BY registrada_em DESC").fetchall()
    try:
        from cliente.integridade import hash_da_versao
        hash_local = hash_da_versao()
    except Exception:  # noqa: BLE001 — o servidor pode estar instalado sem a pasta do cliente
        hash_local = None
    return sem_cache(render_template("painel/maquinas.html", maquinas=lista, versoes=versoes, hash_local=hash_local,
                                     senhas_mestras=regras.senhas_mestras(
                                         con, current_app.config["BASTIAO"].chave_secreta),
                                     usos_mestra=regras.usos_da_senha_mestra(con),
                                     bloqueio=regras.estado_do_bloqueio(con)))


def _mostrar_token(nome, token, titulo):
    return sem_cache(render_template("painel/token.html", nome=nome, token=token, titulo=titulo))


@painel.post("/maquinas")
@exigir_login("adm")
def registrar_maquina():
    nome = request.form.get("nome", "").strip()
    token, ok = executar(regras.registrar_maquina, banco(), agora(), ADM_AUTENTICADO, nome,
                         request.form.get("numero_fisico"))
    if not ok:
        return redirect(url_for("painel.maquinas"))
    return _mostrar_token(nome, token, "Máquina registrada")


@painel.post("/bloqueio")
@exigir_login("adm")
def mudar_bloqueio():
    ligado = request.form.get("ligado") == "1"
    nome = request.form.get("maquina") or None
    quem = nome or "todos os notebooks"
    executar(regras.mudar_bloqueio, banco(), agora(), ADM_AUTENTICADO, ligado, nome,
             sucesso=f"Bloqueio LIGADO em {quem}: volta a travar na próxima abertura." if ligado else
             f"Bloqueio DESLIGADO em {quem}: o programa se fecha sozinho em até 1 minuto (com internet).")
    return redirect(url_for("painel.maquinas"))


@painel.post("/maquinas/<nome>/revogar")
@exigir_login("adm")
def revogar_maquina(nome):
    executar(regras.revogar_maquina, banco(), agora(), ADM_AUTENTICADO, nome,
             sucesso=f"{nome} revogada: o token dela não é mais aceito.")
    return redirect(url_for("painel.maquinas"))


@painel.post("/maquinas/<nome>/reemitir")
@exigir_login("adm")
def reemitir_token(nome):
    token, ok = executar(regras.reemitir_token, banco(), agora(), ADM_AUTENTICADO, nome)
    if not ok:
        return redirect(url_for("painel.maquinas"))
    return _mostrar_token(nome, token, "Token novo")


@painel.post("/maquinas/<nome>/numero")
@exigir_login("adm")
def numero_fisico(nome):
    executar(regras.alterar_numero_fisico, banco(), agora(), ADM_AUTENTICADO, nome,
             request.form.get("numero_fisico"), sucesso=f"Número físico de {nome} atualizado.")
    return redirect(url_for("painel.maquinas"))


@painel.post("/versoes")
@exigir_login("adm")
def registrar_versao():
    executar(regras.registrar_versao_cliente, banco(), agora(), ADM_AUTENTICADO, request.form.get("hash", ""),
             request.form.get("descricao") or None, sucesso="Versão oficial do cliente registrada.")
    return redirect(url_for("painel.maquinas"))


# ============================================================ baixar o programa

@painel.get("/baixar")
@exigir_login()
def baixar():
    return render_template("painel/baixar.html", publicado=regras.cliente_publicado(banco()))


@painel.post("/baixar")
@exigir_login("adm")
def publicar_programa():
    """O adm envia o Bastiao.zip que o GitHub Actions gerou. Sem console."""
    from . import pacote
    arquivo = request.files.get("arquivo")
    if arquivo is None or not arquivo.filename:
        flash("Escolha o arquivo Bastiao.zip.", "erro")
        return redirect(url_for("painel.baixar"))
    versao = agora().astimezone(FUSO_TELA).strftime("%Y.%m.%d-%H%M")
    publicado, ok = executar(regras.publicar_cliente, banco(), agora(), ADM_AUTENTICADO, current_app.config["BANCO"],
                             arquivo.filename, versao, conteudo=arquivo.read(pacote.MAXIMO_ZIP + 1))
    if ok:
        flash(f"Programa publicado (versão {versao}). Os notebooks já podem baixar.", "ok")
    return redirect(url_for("painel.baixar"))


@painel.get("/baixar/Bastiao.zip")
@exigir_login()
def baixar_zip():
    conteudo, ok = executar(regras.ler_cliente_publicado, banco(), current_app.config["BANCO"])
    if not ok:
        return redirect(url_for("painel.baixar"))
    # Envia os mesmos bytes que acabaram de ser conferidos.
    return sem_cache(send_file(io.BytesIO(conteudo), mimetype="application/zip", as_attachment=True,
                               download_name=regras.NOME_DO_PACOTE))


# =========================================================== importar (adm)

def _pasta_importacoes() -> Path:
    pasta = Path(current_app.config["BANCO"]).resolve().parent / "importacoes"
    pasta.mkdir(mode=0o700, parents=True, exist_ok=True)
    return pasta


VALIDADE_IMPORTACAO = timedelta(hours=1)
INTERVALO_LIMPEZA = timedelta(minutes=5)
_CSV_PENDENTE = re.compile(r"[0-9a-f]{32}\.csv")


def limpar_importacoes_abandonadas(forcar: bool = False) -> None:
    """Apaga o CSV enviado em Importar alunos e não confirmado em 1 hora.

    SÓ isso: arquivos da pasta `importacoes`, com o nome que o próprio painel
    gerou. Nunca toca no banco: logs, sessões, ocorrências e auditoria não são
    apagados por processo automático nenhum.
    """
    proxima = current_app.config.get("PROXIMA_LIMPEZA_IMPORTACOES")
    if not forcar and proxima is not None and agora() < proxima:
        return
    current_app.config["PROXIMA_LIMPEZA_IMPORTACOES"] = agora() + INTERVALO_LIMPEZA
    pasta = Path(current_app.config["BANCO"]).resolve().parent / "importacoes"
    limite = (agora() - VALIDADE_IMPORTACAO).timestamp()
    try:
        for arquivo in pasta.iterdir():
            if (_CSV_PENDENTE.fullmatch(arquivo.name) and arquivo.is_file() and not arquivo.is_symlink()
                    and arquivo.stat().st_mtime <= limite):
                arquivo.unlink(missing_ok=True)
    except OSError:  # pasta ainda não existe, ou outro pedido limpou ao mesmo tempo
        pass


def _ler_upload(arquivo) -> str:
    bruto = arquivo.read()
    try:
        return bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        return bruto.decode("cp1252")  # Excel no Windows em português


@painel.route("/importar", methods=["GET", "POST"])
@exigir_login("adm")
def importar():
    if request.method == "GET":
        return render_template("painel/importar.html")
    arquivo = request.files.get("arquivo")
    if arquivo is None or not arquivo.filename:
        flash("Escolha o arquivo CSV.", "erro")
        return redirect(url_for("painel.importar"))
    texto = _ler_upload(arquivo)
    previa, ok = executar(regras.previa_importacao, banco(), texto, _dominios())
    if not ok:
        return redirect(url_for("painel.importar"))
    anterior = session.pop("importacao", None)
    if anterior:  # enviou outro arquivo sem confirmar o primeiro
        (_pasta_importacoes() / f"{anterior['id']}.csv").unlink(missing_ok=True)
    identificador = uuid.uuid4().hex
    (_pasta_importacoes() / f"{identificador}.csv").write_text(texto, encoding="utf-8")
    session["importacao"] = {"id": identificador, "nome": Path(arquivo.filename).name[:100]}
    return render_template("painel/importar_previa.html", previa=previa, nome_arquivo=arquivo.filename)


@painel.post("/importar/confirmar")
@exigir_login("adm")
def importar_confirmar():
    limpar_importacoes_abandonadas(forcar=True)
    pendente = session.pop("importacao", None)
    caminho = _pasta_importacoes() / f"{pendente['id']}.csv" if pendente else None
    if caminho is None or not caminho.exists():
        flash("Nenhuma importação aguardando confirmação. Envie o arquivo de novo.", "erro")
        return redirect(url_for("painel.importar"))
    texto = caminho.read_text(encoding="utf-8")
    caminho.unlink()
    resultado, ok = executar(regras.importar_alunos, banco(), agora(), ADM_AUTENTICADO, texto=texto,
                             nome_arquivo=pendente["nome"], dominios=_dominios())
    if ok:
        flash(f"Importação concluída: {resultado['adicionados']} aluno(s) novo(s); "
              f"{resultado['ja_existiam']} já existiam e ficaram como estavam.", "ok")
        if resultado["turma_diferente"]:
            flash("Já cadastrados em outra turma (não mudaram; corrija em Turmas e PINs): " + "; ".join(
                f"{a['nome']} está em {a['turma_atual']}, no arquivo {a['turma_arquivo']}"
                for a in resultado["turma_diferente"]), "aviso")
        if resultado["desativados"]:
            flash("Desativados que estavam no arquivo (continuam desativados): "
                  + "; ".join(a["nome"] for a in resultado["desativados"]), "aviso")
    return redirect(url_for("painel.turmas"))


@painel.post("/importar/cancelar")
@exigir_login("adm")
def importar_cancelar():
    pendente = session.pop("importacao", None)
    if pendente:
        (_pasta_importacoes() / f"{pendente['id']}.csv").unlink(missing_ok=True)
    flash("Importação cancelada; nada foi gravado.", "ok")
    return redirect(url_for("painel.importar"))
