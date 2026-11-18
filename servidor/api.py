"""API JSON do servidor (Flask).

Autenticação:
- notebook: cabeçalho "Authorization: Bearer <token da máquina>";
- professor: faz login em /api/professor/login e recebe um token assinado,
  enviado do mesmo jeito. O token vale por um turno (8 h) e deixa de valer
  se o professor for desativado ou trocar a senha.
"""

import hashlib
from pathlib import Path

from datetime import timedelta

from flask import Flask, current_app, g, jsonify, redirect, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from . import regras
from .banco import abrir, agora_utc, conectar, para_texto
from .configuracao import Configuracao
from .regras import ErroRegra

VALIDADE_TOKEN_PROFESSOR = 8 * 60 * 60  # segundos


def criar_app(caminho_banco: str | Path, cfg: Configuracao, relogio=agora_utc) -> Flask:
    app = Flask(__name__)
    app.config["BANCO"] = str(caminho_banco)
    app.config["RELOGIO"] = relogio
    app.config["BASTIAO"] = cfg
    app.config["SECRET_KEY"] = cfg.chave_secreta
    # Cookie do painel: inacessível ao JavaScript e nunca enviado por outros sites.
    # (Sem "Secure": o painel roda por HTTP na rede interna; com HTTPS, ligar.)
    app.config.update(SESSION_COOKIE_NAME="bastiao_painel", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Strict", PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                      MAX_CONTENT_LENGTH=2 * 1024 * 1024)
    app.json.ensure_ascii = False

    con = conectar(caminho_banco)  # cria as tabelas, se faltarem
    regras.marcar_inicio_do_servidor(con, relogio())  # começa a carência de 3 min
    con.close()

    @app.teardown_appcontext
    def fechar_banco(_erro):
        con = g.pop("con", None)
        if con is not None:
            con.close()

    @app.errorhandler(ErroRegra)
    def responder_erro(erro: ErroRegra):
        return jsonify({"erro": erro.codigo, "mensagem": erro.mensagem, **erro.extras}), erro.status

    @app.before_request
    def varrer_sessoes_sem_sinal():
        # A cada pedido, fecha o que passou de 3 minutos sem sinal. Como os
        # notebooks mandam sinal a cada 60 s, a varredura roda o tempo todo
        # enquanto houver aula; o comando encerrar-sem-sinal cobre o resto.
        regras.encerrar_sessoes_sem_sinal(banco(), agora())

    registrar_rotas(app)
    from .painel import painel
    app.register_blueprint(painel)
    app.add_url_rule("/", "raiz", lambda: redirect("/painel/"))
    return app


def banco():
    if "con" not in g:
        g.con = abrir(current_app.config["BANCO"])
    return g.con


def agora():
    return current_app.config["RELOGIO"]()


def cfg() -> Configuracao:
    return current_app.config["BASTIAO"]


def corpo_json() -> dict:
    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        raise ErroRegra("json_invalido", "Envie um objeto JSON no corpo do pedido.")
    return dados


def token_do_cabecalho() -> str | None:
    cabecalho = request.headers.get("Authorization", "")
    if cabecalho.startswith("Bearer "):
        return cabecalho[len("Bearer "):].strip() or None
    return None


# ---------------------------------------------------------- token professor

def _serializador():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="professor")


def _versao_senha(senha_hash: str) -> str:
    return hashlib.sha256(senha_hash.encode()).hexdigest()[:16]


def gerar_token_professor(prof) -> str:
    return _serializador().dumps({"id": prof["id"], "v": _versao_senha(prof["senha_hash"])})


def professor_autenticado():
    token = token_do_cabecalho()
    if not token:
        raise ErroRegra("token_ausente", "Faça login como professor.", 401)
    try:
        dados = _serializador().loads(token, max_age=VALIDADE_TOKEN_PROFESSOR)
    except SignatureExpired:
        raise ErroRegra("token_expirado", "Login expirado. Entre de novo.", 401)
    except BadSignature:
        raise ErroRegra("token_invalido", "Token de professor inválido.", 401)
    prof = banco().execute("SELECT * FROM professores WHERE id = ?", (dados.get("id"),)).fetchone()
    if prof is None or dados.get("v") != _versao_senha(prof["senha_hash"]):
        raise ErroRegra("token_invalido", "Token de professor inválido.", 401)
    if not prof["ativo"]:
        raise ErroRegra("professor_inativo", "Este login foi desativado pelo adm.", 403)
    if prof["trocar_senha"]:
        # Senha inicial (definida pelo adm): só serve para trocar a senha no painel.
        raise ErroRegra("trocar_senha_obrigatoria", "Troque a senha inicial no painel antes de continuar.", 403)
    return prof


def maquina_autenticada():
    """Autentica o notebook pelo token e confere a versão do cliente.

    O cabeçalho X-Versao-Cliente traz o hash dos arquivos do cliente. Hash
    desconhecido, ou ausente, deixa a máquina marcada como suspeita.
    """
    if "maquina" not in g:
        maquina = regras.maquina_pelo_token(banco(), token_do_cabecalho())
        regras.conferir_versao(banco(), agora(), maquina, request.headers.get("X-Versao-Cliente"))
        g.maquina = maquina
    return g.maquina


def corpo_opcional() -> dict:
    dados = request.get_json(silent=True)
    return dados if isinstance(dados, dict) else {}


def momento(dados: dict) -> regras.Momento:
    """Hora do evento corrigida pela diferença entre os relógios."""
    return regras.momento_do_evento(agora(), dados.get("hora_evento"), dados.get("hora_envio"))


def pela_fila(maquina, dados: dict, executar, status: int = 200):
    """Executa um pedido que pode ter vindo da fila do notebook.

    Se o item já foi processado (reenvio), devolve a mesma resposta sem
    repetir o efeito.
    """
    fila = dados.get("fila")
    salva = regras.conferir_fila(banco(), agora(), maquina, fila)
    if salva is not None:
        return jsonify({**salva, "duplicado": True}), status
    resposta = executar()
    regras.marcar_processado(banco(), maquina, fila, resposta)
    return jsonify(resposta), status


# --------------------------------------------------------------------- rotas

def registrar_rotas(app: Flask) -> None:

    # ---- professor

    @app.post("/api/professor/login")
    def professor_login():
        dados = corpo_json()
        prof = regras.autenticar_professor(banco(), agora(), str(dados.get("usuario", "")),
                                           str(dados.get("senha", "")))
        return jsonify({
            "token": gerar_token_professor(prof),
            "validade_segundos": VALIDADE_TOKEN_PROFESSOR,
            "nome": prof["nome"],
        })

    @app.get("/api/professor/alunos")
    def professor_listar_alunos():
        professor_autenticado()
        sala = request.args.get("sala")
        sql = "SELECT id, nome, sala, pin_hash IS NOT NULL AS tem_pin, tentativas_erradas, ultimo_erro_em FROM alunos"
        parametros = ()
        if sala:
            sql += " WHERE sala_chave = ?"
            parametros = (regras.chave_sala(sala),)
        linhas = banco().execute(sql + " ORDER BY sala, nome", parametros).fetchall()
        return jsonify({"alunos": [
            {**dict(l), "tem_pin": bool(l["tem_pin"]),
             "segundos_de_espera": regras._segundos_de_espera(l, agora())} for l in linhas
        ]})

    @app.post("/api/professor/liberacoes")
    def professor_liberar_cadastro():
        prof = professor_autenticado()
        sala = str(corpo_json().get("sala", ""))
        fim = regras.liberar_cadastro(banco(), agora(), prof["id"], sala)
        return jsonify({"sala": sala, "liberado_ate": para_texto(fim)}), 201

    @app.delete("/api/professor/alunos/<int:aluno_id>/pin")
    def professor_apagar_pin(aluno_id):
        prof = professor_autenticado()
        regras.apagar_pin(banco(), agora(), prof["id"], aluno_id)
        return jsonify({"ok": True})

    @app.post("/api/professor/alunos/<int:aluno_id>/zerar-tentativas")
    def professor_zerar_tentativas(aluno_id):
        prof = professor_autenticado()
        regras.zerar_tentativas_aluno(banco(), agora(), prof["id"], aluno_id)
        return jsonify({"ok": True})

    # ---- notebook

    @app.post("/api/notebook/cadastro-pin")
    def notebook_cadastrar_pin():
        maquina_autenticada()
        dados = corpo_json()
        regras.cadastrar_pin(banco(), agora(), cfg(), dados.get("nome"), dados.get("sala"),
                             dados.get("pin"), dados.get("confirmacao"))
        return jsonify({"ok": True}), 201

    @app.post("/api/notebook/login")
    def notebook_login():
        maquina = maquina_autenticada()
        dados = corpo_json()
        sessao_id = regras.login_aluno(banco(), agora(), cfg(), maquina, dados.get("nome"), dados.get("sala"),
                                       dados.get("pin"), dados.get("token_sessao"), momento(dados))
        entrada = regras._sessao(banco(), sessao_id)["entrada"]
        return jsonify({"sessao_id": sessao_id, "entrada": entrada}), 201

    @app.post("/api/notebook/login-provisorio")
    def notebook_login_provisorio():
        maquina = maquina_autenticada()
        dados = corpo_json()

        def executar():
            sessao_id = regras.login_provisorio(banco(), agora(), cfg(), maquina, dados.get("nome"),
                                                dados.get("sala"), dados.get("pin"), dados.get("token_sessao"),
                                                momento(dados))
            return {"sessao_id": sessao_id}
        return pela_fila(maquina, dados, executar, 201)

    @app.post("/api/notebook/sessoes/retomar")
    def notebook_retomar():
        maquina = maquina_autenticada()
        dados = corpo_json()
        resposta = regras.retomar_sessao(banco(), agora(), cfg(), maquina, dados.get("token_sessao"),
                                         dados.get("token_novo"), momento(dados), dados.get("pin"),
                                         bool(dados.get("provisorio")))
        return jsonify(resposta), 201

    @app.post("/api/notebook/sessoes/<int:sessao_id>/sinal")
    def notebook_sinal(sessao_id):
        maquina = maquina_autenticada()
        dados = corpo_opcional()

        def executar():
            regras.registrar_sinal(banco(), agora(), maquina, sessao_id, momento(dados))
            return {"ok": True}
        return pela_fila(maquina, dados, executar)

    @app.post("/api/notebook/sessoes/<int:sessao_id>/encerramento")
    def notebook_encerrar(sessao_id):
        maquina = maquina_autenticada()
        dados = corpo_opcional()

        def executar():
            regras.encerrar_sessao(banco(), agora(), maquina, sessao_id, momento(dados))
            return {"ok": True}
        return pela_fila(maquina, dados, executar)

    @app.post("/api/notebook/sessoes/<int:sessao_id>/confirmar-pin")
    def notebook_confirmar_pin(sessao_id):
        maquina = maquina_autenticada()
        dados = corpo_json()

        def executar():
            regras.confirmar_pin(banco(), agora(), cfg(), maquina, sessao_id, dados.get("pin"),
                                 bool(dados.get("provisorio")), momento(dados))
            return {"ok": True}
        return pela_fila(maquina, dados, executar)

    @app.post("/api/notebook/ocorrencias")
    def notebook_ocorrencia():
        maquina = maquina_autenticada()
        dados = corpo_json()

        def executar():
            regras.registrar_ocorrencia_do_cliente(banco(), agora(), maquina, dados.get("tipo"), momento(dados),
                                                   dados.get("sessao_id"), dados.get("detalhes"))
            return {"ok": True}
        return pela_fila(maquina, dados, executar, 201)

    @app.get("/api/notebook/adm-hash")
    def notebook_adm_hash():
        maquina_autenticada()
        return jsonify({"senha_hash": regras.hash_senha_adm(banco())})

    # ---- adm

    @app.post("/api/adm/desbloqueio-maquina")
    def adm_desbloquear_maquina():
        # Chamado pelo notebook (com o token dele) quando o adm digita a senha
        # no campo discreto da tela de login.
        maquina = maquina_autenticada()
        regras.desbloqueio_maquina_pelo_adm(banco(), agora(), maquina, str(corpo_json().get("senha", "")))
        return jsonify({"ok": True, "maquina": maquina["nome"]})

    @app.post("/api/adm/desbloqueio-maquina-offline")
    def adm_desbloqueio_offline():
        # O notebook conferiu a senha contra o hash local, sem rede; aqui só
        # se registra na auditoria, com a hora corrigida.
        maquina = maquina_autenticada()
        dados = corpo_json()

        def executar():
            regras.desbloqueio_offline_pelo_adm(banco(), agora(), maquina, momento(dados))
            return {"ok": True}
        return pela_fila(maquina, dados, executar, 201)
