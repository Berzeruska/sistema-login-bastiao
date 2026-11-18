"""API JSON do servidor (Flask).

Autenticação:
- notebook: cabeçalho "Authorization: Bearer <token da máquina>";
- professor: faz login em /api/professor/login e recebe um token assinado,
  enviado do mesmo jeito. O token vale por um turno (8 h) e deixa de valer
  se o professor for desativado ou trocar a senha.
"""

import hashlib
from pathlib import Path

from flask import Flask, current_app, g, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from . import regras
from .banco import agora_utc, conectar, obter_config, para_texto
from .regras import ErroRegra

VALIDADE_TOKEN_PROFESSOR = 8 * 60 * 60  # segundos


def criar_app(caminho_banco: str | Path, relogio=agora_utc) -> Flask:
    app = Flask(__name__)
    app.config["BANCO"] = str(caminho_banco)
    app.config["RELOGIO"] = relogio
    app.json.ensure_ascii = False

    con = conectar(caminho_banco)  # cria as tabelas e a chave secreta, se faltarem
    app.config["SECRET_KEY"] = obter_config(con, "chave_secreta")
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
    return app


def banco():
    if "con" not in g:
        g.con = conectar(current_app.config["BANCO"])
    return g.con


def agora():
    return current_app.config["RELOGIO"]()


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
    return prof


def maquina_autenticada():
    return regras.maquina_pelo_token(banco(), token_do_cabecalho())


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
        sql = "SELECT id, nome, sala, pin_hash IS NOT NULL AS tem_pin, tentativas_erradas, bloqueado FROM alunos"
        parametros = ()
        if sala:
            sql += " WHERE sala = ?"
            parametros = (sala,)
        linhas = banco().execute(sql + " ORDER BY sala, nome", parametros).fetchall()
        return jsonify({"alunos": [
            {**dict(l), "tem_pin": bool(l["tem_pin"]), "bloqueado": bool(l["bloqueado"])} for l in linhas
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

    @app.post("/api/professor/alunos/<int:aluno_id>/desbloqueio")
    def professor_desbloquear_aluno(aluno_id):
        prof = professor_autenticado()
        regras.desbloquear_aluno(banco(), agora(), prof["id"], aluno_id)
        return jsonify({"ok": True})

    # ---- notebook

    @app.get("/api/notebook/alunos")
    def notebook_listar_alunos():
        # A tela de login mostra a lista para o aluno escolher nome e sala.
        maquina_autenticada()
        linhas = banco().execute("SELECT nome, sala FROM alunos ORDER BY sala, nome").fetchall()
        return jsonify({"alunos": [dict(l) for l in linhas]})

    @app.post("/api/notebook/cadastro-pin")
    def notebook_cadastrar_pin():
        maquina_autenticada()
        dados = corpo_json()
        regras.cadastrar_pin(banco(), agora(), dados.get("nome"), dados.get("sala"),
                             dados.get("pin"), dados.get("confirmacao"))
        return jsonify({"ok": True}), 201

    @app.post("/api/notebook/login")
    def notebook_login():
        maquina = maquina_autenticada()
        dados = corpo_json()
        sessao_id = regras.login_aluno(banco(), agora(), maquina, dados.get("nome"),
                                       dados.get("sala"), dados.get("pin"))
        return jsonify({"sessao_id": sessao_id, "entrada": para_texto(agora())}), 201

    @app.post("/api/notebook/sessoes/<int:sessao_id>/sinal")
    def notebook_sinal(sessao_id):
        maquina = maquina_autenticada()
        regras.registrar_sinal(banco(), agora(), maquina, sessao_id)
        return jsonify({"ok": True})

    @app.post("/api/notebook/sessoes/<int:sessao_id>/encerramento")
    def notebook_encerrar(sessao_id):
        maquina = maquina_autenticada()
        regras.encerrar_sessao(banco(), agora(), maquina, sessao_id)
        return jsonify({"ok": True})

    # ---- adm

    @app.post("/api/adm/desbloqueio-maquina")
    def adm_desbloquear_maquina():
        # Chamado pelo notebook (com o token dele) quando o adm digita a senha
        # no campo discreto da tela de login.
        maquina = maquina_autenticada()
        regras.desbloqueio_maquina_pelo_adm(banco(), agora(), maquina, str(corpo_json().get("senha", "")))
        return jsonify({"ok": True, "maquina": maquina["nome"]})
