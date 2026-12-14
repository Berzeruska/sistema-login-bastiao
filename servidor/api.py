"""API JSON do servidor (Flask).

Autenticação:
- notebook: cabeçalho "Authorization: Bearer <token da máquina>";
- professor: faz login em /api/professor/login e recebe um token assinado,
  enviado do mesmo jeito. O token vale por um turno (8 h) e deixa de valer
  se o professor for desativado ou trocar a senha.
"""

import hashlib
import ipaddress
from contextlib import contextmanager
from pathlib import Path

from datetime import timedelta

from flask import Flask, current_app, g, jsonify, redirect, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from . import regras
from .banco import abrir, agora_utc, conectar, para_texto
from .configuracao import Configuracao
from .limites import EsperaCrescente, Limitador, chave_de_ip
from .regras import ErroRegra

VALIDADE_TOKEN_PROFESSOR = 8 * 60 * 60  # segundos


def criar_app(caminho_banco: str | Path, cfg: Configuracao, relogio=agora_utc) -> Flask:
    app = Flask(__name__)
    app.config["BANCO"] = str(caminho_banco)
    app.config["RELOGIO"] = relogio
    app.config["BASTIAO"] = cfg
    app.config["SECRET_KEY"] = cfg.chave_secreta
    # Cookie do painel: inacessível ao JavaScript e nunca enviado por outros sites.
    # Secure: o navegador só o envia por HTTPS (menos no modo local, que é HTTP).
    app.config.update(SESSION_COOKIE_NAME="bastiao_painel", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Strict", SESSION_COOKIE_SECURE=not cfg.modo_local,
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                      MAX_CONTENT_LENGTH=2 * 1024 * 1024)
    app.config["LIMITADOR"] = Limitador(cfg.limites)
    app.config["ESPERA_SENHA"] = EsperaCrescente()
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
    def exigir_https():
        # Primeira coisa de todo pedido, antes de tocar no banco. Recusa em vez
        # de redirecionar: um PIN que já veio em HTTP já passou aberto na rede.
        if cfg.modo_local:
            if pedido_da_propria_maquina():
                return None
            return jsonify({"erro": "somente_local",
                            "mensagem": "O modo local só atende a própria máquina."}), 403
        if not request.is_secure:
            return jsonify({"erro": "https_obrigatorio", "mensagem": "Use o endereço https:// do Bastião."}), 403
        return None

    @app.after_request
    def anunciar_https(resposta):
        if not cfg.modo_local and request.is_secure:
            # O navegador passa a usar só HTTPS neste endereço, por um ano.
            resposta.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resposta

    @app.before_request
    def varrer_sessoes_sem_sinal():
        # A cada pedido, fecha o que passou de 3 minutos sem sinal. Como os
        # notebooks mandam sinal a cada 60 s, a varredura roda o tempo todo
        # enquanto houver aula; o comando encerrar-sem-sinal cobre o resto.
        regras.encerrar_sessoes_sem_sinal(banco(), agora())

    registrar_rotas(app)
    from .painel import limpar_importacoes_abandonadas, painel
    app.before_request(limpar_importacoes_abandonadas)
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


def pedido_da_propria_maquina() -> bool:
    """No modo local: veio de 127.0.0.1 (ou ::1) e não passou por proxy nem túnel."""
    if any(c in request.headers for c in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Proto", "X-Forwarded-Host")):
        return False
    try:
        ip = ipaddress.ip_address(request.remote_addr or "")
    except ValueError:
        return False
    return ip.is_loopback or bool(ip.version == 6 and ip.ipv4_mapped and ip.ipv4_mapped.is_loopback)


def limitar(nome: str, chave: str) -> None:
    """Recusa com 429 quem passou do limite de tentativas (ver limites.py)."""
    espera = current_app.config["LIMITADOR"].contar(nome, chave, agora())
    if espera:
        raise ErroRegra("limite_de_pedidos", f"Muitas tentativas. Aguarde {espera} s e tente de novo.", 429,
                        segundos_restantes=espera)


def limitar_por_ip(nome: str) -> None:
    limitar(nome, chave_de_ip(request.remote_addr))


@contextmanager
def tentativa_de_senha(chave: str | None = None):
    """Envolve a conferência de uma senha: espera crescente por IP (ou por `chave`).

    Sair sem erro = senha certa, e a contagem zera.
    """
    chave = chave or f"ip:{chave_de_ip(request.remote_addr)}"
    espera = current_app.config["ESPERA_SENHA"].tentar(chave, agora())
    if espera:
        raise ErroRegra("limite_de_pedidos", f"Muitas senhas erradas. Aguarde {espera} s e tente de novo.", 429,
                        segundos_restantes=espera)
    yield
    current_app.config["ESPERA_SENHA"].acertou(chave)


def limitar_aluno(dados: dict) -> None:
    email = regras.chave_email(dados.get("email"))
    if email:  # vazio, a regra recusa
        limitar("aluno", hashlib.sha256(email.encode()).hexdigest())  # tamanho fixo na memória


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


def exigir_papel_professor(prof) -> None:
    if prof["papel"] != "professor":
        raise ErroRegra("so_pelo_painel", "O operador usa o painel, no navegador.", 403)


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
    exigir_papel_professor(prof)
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
        try:
            maquina = regras.maquina_pelo_token(banco(), token_do_cabecalho())
        except ErroRegra:
            # Só o token recusado conta: um notebook válido no mesmo IP não é afetado.
            limitar_por_ip("token_invalido_ip")
            raise
        regras.conferir_versao(banco(), agora(), maquina, request.headers.get("X-Versao-Cliente"))
        g.maquina = maquina
    return g.maquina


def maquina_em_login():
    """Máquina autenticada, numa rota que confere PIN ou senha: com limite por máquina."""
    maquina = maquina_autenticada()
    limitar("maquina", str(maquina["id"]))
    return maquina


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
    salva = regras.conferir_fila(banco(), maquina, fila)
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
        limitar_por_ip("painel_ip")
        dados = corpo_json()
        with tentativa_de_senha():
            prof = regras.autenticar_professor(banco(), agora(), str(dados.get("usuario", "")),
                                               str(dados.get("senha", "")))
        exigir_papel_professor(prof)
        return jsonify({
            "token": gerar_token_professor(prof),
            "validade_segundos": VALIDADE_TOKEN_PROFESSOR,
            "nome": prof["nome"],
        })

    @app.get("/api/professor/alunos")
    def professor_listar_alunos():
        professor_autenticado()
        turma = request.args.get("turma")
        sql = """SELECT a.id, a.nome, a.email, a.ativo, t.nome AS turma, a.pin_hash IS NOT NULL AS tem_pin,
                        a.tentativas_erradas, a.ultimo_erro_em
                   FROM alunos a JOIN turmas t ON t.id = a.turma_id"""
        parametros = ()
        if turma:
            sql += " WHERE t.chave = ?"
            parametros = (regras.chave_turma(turma),)
        linhas = banco().execute(sql + " ORDER BY t.nome, a.nome", parametros).fetchall()
        return jsonify({"alunos": [
            {**dict(l), "tem_pin": bool(l["tem_pin"]), "ativo": bool(l["ativo"]),
             "segundos_de_espera": regras._segundos_de_espera(l, agora())} for l in linhas
        ]})

    @app.post("/api/professor/liberacoes")
    def professor_liberar_cadastro():
        prof = professor_autenticado()
        turma = str(corpo_json().get("turma", ""))
        fim = regras.liberar_cadastro(banco(), agora(), prof["id"], turma)
        return jsonify({"turma": turma, "liberado_ate": para_texto(fim)}), 201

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
        maquina = maquina_em_login()
        dados = corpo_json()
        limitar_aluno(dados)
        regras.cadastrar_pin(banco(), agora(), cfg(), dados.get("email"), dados.get("turma"),
                             dados.get("pin"), dados.get("confirmacao"), maquina)
        return jsonify({"ok": True}), 201

    @app.post("/api/notebook/login")
    def notebook_login():
        maquina = maquina_em_login()
        dados = corpo_json()
        limitar_aluno(dados)
        sessao_id = regras.login_aluno(banco(), agora(), cfg(), maquina, dados.get("email"),
                                       dados.get("turma"), dados.get("pin"), dados.get("token_sessao"), momento(dados))
        sessao = regras._sessao(banco(), sessao_id)
        nome = regras._aluno(banco(), sessao["aluno_id"])["nome"]
        return jsonify({"sessao_id": sessao_id, "entrada": sessao["entrada"], "nome": nome,
                        "turma": sessao["turma"]}), 201

    @app.post("/api/notebook/sessoes/retomar")
    def notebook_retomar():
        maquina = maquina_em_login()
        dados = corpo_json()
        resposta = regras.retomar_sessao(banco(), agora(), cfg(), maquina, dados.get("token_sessao"),
                                         dados.get("token_novo"), momento(dados), dados.get("pin"))
        return jsonify(resposta), 201

    @app.post("/api/notebook/sessoes/<int:sessao_id>/sinal")
    def notebook_sinal(sessao_id):
        maquina = maquina_autenticada()
        dados = corpo_opcional()

        def executar():
            regras.registrar_sinal(banco(), agora(), maquina, sessao_id, momento(dados),
                                   bloqueada=dados.get("tela") == "bloqueada")
            return {"ok": True}
        return pela_fila(maquina, dados, executar)

    @app.post("/api/notebook/sessoes/<int:sessao_id>/encerramento")
    def notebook_encerrar(sessao_id):
        maquina = maquina_autenticada()
        dados = corpo_opcional()

        def executar():
            if dados.get("motivo") == "inatividade":
                regras.encerrar_por_inatividade(banco(), agora(), maquina, sessao_id, momento(dados))
            else:
                # Sair / Outro aluno, 50 min ou ordem do painel: encerramento normal, com o motivo.
                motivo = regras.MOTIVOS_DO_NOTEBOOK.get(dados.get("motivo"), regras.MOTIVO_NORMAL)
                regras.encerrar_sessao(banco(), agora(), maquina, sessao_id, momento(dados), motivo)
            return {"ok": True}
        return pela_fila(maquina, dados, executar)

    @app.post("/api/notebook/sessoes/<int:sessao_id>/confirmar-pin")
    def notebook_confirmar_pin(sessao_id):
        # Sempre ao vivo (nunca pela fila): sem servidor, o notebook fica bloqueado.
        maquina = maquina_em_login()
        dados = corpo_json()
        regras.confirmar_pin(banco(), agora(), cfg(), maquina, sessao_id, dados.get("pin"))
        return jsonify({"ok": True})

    @app.post("/api/notebook/ocorrencias")
    def notebook_ocorrencia():
        maquina = maquina_autenticada()
        dados = corpo_json()

        def executar():
            tipo = dados.get("tipo")
            regras.registrar_ocorrencia_do_cliente(banco(), agora(), maquina, tipo, momento(dados),
                                                   dados.get("sessao_id"), dados.get("detalhes"))
            resposta = {"ok": True, "severidade": regras.severidade_da_ocorrencia(tipo)}
            aviso = regras.aviso_da_ocorrencia(tipo)
            if aviso:
                resposta["aviso"] = aviso  # mostrado na tela do próprio notebook
            return resposta
        return pela_fila(maquina, dados, executar, 201)

    @app.post("/api/notebook/navegacao")
    def notebook_navegacao():
        """Sites abertos no navegador do notebook (14/12/2026). Reenvio não duplica."""
        maquina = maquina_autenticada()
        dados = corpo_json()
        novas = regras.registrar_navegacao(banco(), agora(), maquina, dados.get("visitas"), dados.get("hora_envio"))
        return jsonify({"ok": True, "novas": novas})

    @app.get("/api/notebook/maquina")
    def notebook_maquina():
        # Usada na configuração: o número digitado é mesmo o desta máquina?
        maquina = maquina_autenticada()
        return jsonify({"nome": maquina["nome"], "numero": maquina["numero_fisico"]})

    @app.post("/api/notebook/configurar")
    def notebook_configurar():
        # Primeira abertura do programa: o notebook manda o número escrito atrás
        # dele e recebe o token. Sem token (ainda não tem), com limite por IP.
        limitar_por_ip("configurar_ip")
        nome, token = regras.configurar_notebook(banco(), agora(), corpo_json().get("numero"))
        return jsonify({"nome": nome, "token": token}), 201

    @app.get("/api/notebook/turmas")
    def notebook_turmas():
        # Só os nomes das turmas, para a lista da tela de login. Nenhum aluno.
        # A cada minuto: também leva o "bloqueio desligado", a ordem "mandar ao login"
        # e, se o notebook não tem a atual (?mestra=<geração que ele tem>), a impressão da senha mestra.
        maquina = maquina_autenticada()
        geracao = request.args.get("mestra", "")
        geracao = int(geracao) if geracao.lstrip("-").isdigit() else None
        return jsonify({"turmas": [t["nome"] for t in regras.listar_turmas(banco())], "vigia": cfg().vigia_valida(),
                        "bloqueio_desligado": regras.bloqueio_desligado(banco(), maquina),
                        "ordem_login": regras.ordem_login(banco(), maquina),
                        "senha_mestra": regras.senha_mestra_para_o_notebook(banco(), cfg(), maquina, geracao)})
