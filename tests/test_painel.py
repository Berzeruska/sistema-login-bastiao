"""Painel web (módulo 3). Tudo pelo cliente de teste do Flask: nenhuma janela,
nenhum navegador."""

import io
import json
import re
from datetime import timedelta

import pytest

from servidor import cadeia, regras
from servidor.api import criar_app
from servidor.cli import main
from servidor.demo import SENHA_ADM as SENHA_ADM_DEMO, SENHA_PROFESSOR as SENHA_PROF_DEMO, semear_demo
from tests.conftest import SENHA_ADM, SENHA_PROF

TOKEN = "token-de-sessao-painel-" + "x" * 20


class Navegador:
    """Um "navegador" de teste: guarda o cookie e o token CSRF da página."""

    def __init__(self, app):
        self.cliente = app.test_client()
        self.csrf = None

    def abrir(self, url, **kwargs):
        resposta = self.cliente.get(url, **kwargs)
        achado = re.search(r'name="csrf" value="([^"]+)"', resposta.get_data(as_text=True))
        if achado:
            self.csrf = achado.group(1)
        return resposta

    def enviar(self, url, dados=None, seguir=True, csrf=True, **kwargs):
        dados = dict(dados or {})
        if csrf:
            dados.setdefault("csrf", self.csrf)
        return self.cliente.post(url, data=dados, follow_redirects=seguir, **kwargs)

    def entrar(self, usuario, senha):
        self.abrir("/painel/login")
        resposta = self.enviar("/painel/login", {"usuario": usuario, "senha": senha})
        self.abrir("/painel/sessoes")
        return resposta

    def texto(self, url, **kwargs):
        return self.abrir(url, **kwargs).get_data(as_text=True)


@pytest.fixture
def app(con, caminho_banco, relogio, cfg):
    return criar_app(caminho_banco, cfg, relogio=relogio)


@pytest.fixture
def nav(app):
    return Navegador(app)


@pytest.fixture
def prof(nav):
    nav.entrar("prof.maria", SENHA_PROF)
    return nav


@pytest.fixture
def adm(nav):
    nav.entrar("adm", SENHA_ADM)
    return nav


@pytest.fixture
def maquina(con, relogio):
    regras.registrar_maquina(con, relogio(), SENHA_ADM, "NB-ESC-01", "01")
    return con.execute("SELECT * FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()


def auditoria(con, acao):
    return con.execute("SELECT * FROM auditoria WHERE acao = ? ORDER BY id", (acao,)).fetchall()


# ======================================================= 1. login e sessão

def test_sem_login_vai_para_a_tela_de_login(nav):
    for url in ("/painel/sessoes", "/painel/ocorrencias", "/painel/turmas", "/painel/professores", "/"):
        resposta = nav.cliente.get(url, follow_redirects=True)
        assert "Painel Bastião" in resposta.get_data(as_text=True), url


def test_login_do_professor_e_do_adm(nav, app):
    assert "Sessões" in nav.entrar("prof.maria", SENHA_PROF).get_data(as_text=True)
    nav.enviar("/painel/sair")
    texto = nav.entrar("adm", SENHA_ADM).get_data(as_text=True)
    assert "Professores" in texto and "Máquinas" in texto


def test_login_errado_tem_resposta_generica(nav):
    for usuario, senha in (("prof.maria", "errada-123"), ("ninguem", "x" * 9), ("adm", "errada-123456")):
        resposta = nav.entrar(usuario, senha)
        assert "Usuário ou senha incorretos." in resposta.get_data(as_text=True)


def test_cookie_de_sessao_protegido(nav):
    nav.abrir("/painel/login")
    resposta = nav.enviar("/painel/login", {"usuario": "prof.maria", "senha": SENHA_PROF}, seguir=False)
    cookie = resposta.headers["Set-Cookie"]
    assert "bastiao_painel=" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie


def test_post_sem_csrf_ou_com_csrf_errado_e_recusado(prof, con):
    assert prof.enviar("/painel/turmas/liberar", {"turma": "1"}, csrf=False).status_code == 400
    assert prof.enviar("/painel/turmas/liberar", {"turma": "1", "csrf": "inventado"}).status_code == 400
    assert auditoria(con, "liberar_cadastro_pin") == []
    assert prof.enviar("/painel/turmas/liberar", {"turma": "1"}).status_code == 200
    assert len(auditoria(con, "liberar_cadastro_pin")) == 1


def test_login_tambem_exige_csrf(nav):
    resposta = nav.cliente.post("/painel/login", data={"usuario": "prof.maria", "senha": SENHA_PROF})
    assert resposta.status_code == 400


def test_professor_desativado_perde_a_sessao_na_hora(prof, con, relogio):
    prof_id = con.execute("SELECT id FROM professores WHERE usuario = 'prof.maria'").fetchone()["id"]
    regras.definir_professor_ativo(con, relogio(), SENHA_ADM, prof_id, False)
    assert "Painel Bastião" in prof.cliente.get("/painel/sessoes", follow_redirects=True).get_data(as_text=True)


def test_sair_encerra_a_sessao(prof):
    prof.enviar("/painel/sair")
    assert prof.cliente.get("/painel/sessoes").status_code == 302


def test_cabecalhos_de_seguranca(prof):
    resposta = prof.abrir("/painel/sessoes")
    assert resposta.headers["X-Frame-Options"] == "DENY"
    assert "script-src 'none'" in resposta.headers["Content-Security-Policy"]


def test_templates_nao_tem_estilo_nem_script_embutido():
    """O CSP bloqueia estilo e script embutidos; nada deve depender deles."""
    from pathlib import Path
    pasta = Path(__file__).resolve().parent.parent / "servidor" / "templates" / "painel"
    for arquivo in pasta.glob("*.html"):
        html = arquivo.read_text(encoding="utf-8")
        assert "style=" not in html and "<script" not in html and "onclick" not in html, arquivo.name


def test_conteudo_digitado_e_escapado(adm, con, relogio, cfg, maquina):
    with pytest.raises(regras.ErroRegra):
        regras.login_aluno(con, relogio(), cfg, maquina, "<script>alert(1)</script>", "1A", "1234", TOKEN)
    texto = adm.texto("/painel/ocorrencias")  # a recusa mostra o que foi digitado
    assert "<script>alert(1)</script>" not in texto
    assert "&lt;script&gt;" in texto


# ============================================== 2. troca de senha obrigatória

def test_professor_novo_troca_a_senha_antes_de_usar(adm, nav, app, con):
    adm.enviar("/painel/professores", {"nome": "Pedro Novo", "usuario": "prof.pedro", "senha": "inicial-123"})
    adm.enviar("/painel/sair")

    nav.entrar("prof.pedro", "inicial-123")
    for url in ("/painel/sessoes", "/painel/turmas", "/painel/ocorrencias"):
        resposta = nav.cliente.get(url, follow_redirects=True)
        assert "Primeiro acesso" in resposta.get_data(as_text=True), url
    nav.abrir("/painel/trocar-senha")
    resposta = nav.enviar("/painel/trocar-senha", {"atual": "inicial-123", "nova": "minha-senha-1",
                                                   "confirmacao": "minha-senha-1"})
    assert "Senha trocada." in resposta.get_data(as_text=True)
    assert nav.cliente.get("/painel/turmas").status_code == 200
    linha = con.execute("SELECT trocar_senha FROM professores WHERE usuario = 'prof.pedro'").fetchone()
    assert linha["trocar_senha"] == 0
    assert json.loads(auditoria(con, "trocar_senha")[-1]["detalhes"]) == {"primeiro_acesso": True}


def test_api_json_tambem_exige_a_troca(adm, app):
    adm.enviar("/painel/professores", {"nome": "Pedro Novo", "usuario": "prof.pedro", "senha": "inicial-123"})
    cliente = app.test_client()
    token = cliente.post("/api/professor/login", json={"usuario": "prof.pedro", "senha": "inicial-123"}).json["token"]
    r = cliente.get("/api/professor/alunos", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403 and r.json["erro"] == "trocar_senha_obrigatoria"


def test_troca_de_senha_com_erros(prof):
    prof.abrir("/painel/trocar-senha")
    casos = [({"atual": "errada-99", "nova": "nova-senha-1", "confirmacao": "nova-senha-1"}, "não confere"),
             ({"atual": SENHA_PROF, "nova": "curta", "confirmacao": "curta"}, "pelo menos 10"),
             ({"atual": SENHA_PROF, "nova": "nova-senha-1", "confirmacao": "outra-coisa"}, "confirmação"),
             ({"atual": SENHA_PROF, "nova": SENHA_PROF, "confirmacao": SENHA_PROF}, "diferente da atual")]
    for dados, trecho in casos:
        assert trecho in prof.enviar("/painel/trocar-senha", dados).get_data(as_text=True), trecho


def test_trocar_a_senha_derruba_outras_sessoes(app, prof):
    outro = Navegador(app)
    outro.entrar("prof.maria", SENHA_PROF)
    prof.abrir("/painel/trocar-senha")
    prof.enviar("/painel/trocar-senha", {"atual": SENHA_PROF, "nova": "nova-senha-1", "confirmacao": "nova-senha-1"})
    assert prof.cliente.get("/painel/turmas").status_code == 200   # quem trocou continua
    assert outro.cliente.get("/painel/turmas").status_code == 302  # a outra sessão cai


def test_adm_troca_a_propria_senha(adm, app, con):
    adm.abrir("/painel/trocar-senha")
    resposta = adm.enviar("/painel/trocar-senha", {"atual": SENHA_ADM, "nova": "nova-senha-do-adm-1",
                                                   "confirmacao": "nova-senha-do-adm-1"})
    assert "Senha do adm trocada." in resposta.get_data(as_text=True)
    assert len(auditoria(con, "trocar_senha_adm")) == 1
    novo = Navegador(app)
    assert "Usuário ou senha incorretos." in novo.entrar("adm", SENHA_ADM).get_data(as_text=True)
    assert "Professores" in novo.entrar("adm", "nova-senha-do-adm-1").get_data(as_text=True)


def test_adm_exige_12_caracteres(adm):
    adm.abrir("/painel/trocar-senha")
    resposta = adm.enviar("/painel/trocar-senha", {"atual": SENHA_ADM, "nova": "curta-1234", "confirmacao": "curta-1234"})
    assert "pelo menos 12" in resposta.get_data(as_text=True)


# =============================================== 3–4. turmas e PINs

def _com_pin(con, relogio, cfg, email="bruno.lima@escola.example", turma="2B", pin="1234"):
    prof_id = con.execute("SELECT id FROM professores WHERE papel = 'professor' ORDER BY id").fetchone()["id"]
    regras.liberar_cadastro(con, relogio(), prof_id, turma)
    regras.cadastrar_pin(con, relogio(), cfg, email, turma, pin, pin)
    return con.execute("SELECT * FROM alunos WHERE email = ?", (email,)).fetchone()


def test_professor_libera_a_sala_por_30_minutos(prof, con, relogio):
    texto = prof.texto("/painel/turmas?turma=1")
    assert "Cadastro de PIN fechado" in texto and "Bruno Exemplo Lima" in texto
    resposta = prof.enviar("/painel/turmas/liberar", {"turma": "1"})
    assert "liberado até 08:30" in resposta.get_data(as_text=True)  # 08:00 + 30 min, hora de Brasília
    assert regras.turma_liberada(con, relogio(), "2b")
    relogio.avancar(minutes=30)
    assert "Cadastro de PIN fechado" in prof.texto("/painel/turmas?turma=1")


def _pin_de(con, aluno_id):
    return con.execute("SELECT pin_hash FROM alunos WHERE id = ?", (aluno_id,)).fetchone()[0]


def test_professor_apaga_o_pin(prof, con, relogio, cfg):
    aluno = _com_pin(con, relogio, cfg)
    prof.abrir(f"/painel/alunos/{aluno['id']}/apagar-pin")
    resposta = prof.enviar(f"/painel/alunos/{aluno['id']}/apagar-pin", {"confirmado": "sim"})
    assert "PIN de Bruno Exemplo Lima excluído" in resposta.get_data(as_text=True)
    assert _pin_de(con, aluno["id"]) is None
    assert auditoria(con, "apagar_pin")[-1]["ator_tipo"] == "professor"


def test_apagar_pin_pede_confirmacao_com_o_nome_do_aluno_sem_senha(adm, con, relogio, cfg):
    aluno = _com_pin(con, relogio, cfg)
    turma = adm.texto("/painel/turmas?turma=1")
    assert f'href="/painel/alunos/{aluno["id"]}/apagar-pin"' in turma  # o botão só leva à pergunta
    pergunta = adm.texto(f"/painel/alunos/{aluno['id']}/apagar-pin")
    assert "Excluir o PIN de Bruno Exemplo Lima, 2º B?" in pergunta
    assert 'type="password"' not in pergunta and 'name="senha"' not in pergunta  # sem senha
    assert _pin_de(con, aluno["id"]) is not None  # abrir a pergunta não apaga nada
    # Um POST sem a confirmação (ex.: formulário antigo) só mostra a pergunta de novo.
    texto = adm.enviar(f"/painel/alunos/{aluno['id']}/apagar-pin", {}).get_data(as_text=True)
    assert "Excluir o PIN de Bruno Exemplo Lima, 2º B?" in texto
    assert _pin_de(con, aluno["id"]) is not None
    adm.enviar(f"/painel/alunos/{aluno['id']}/apagar-pin", {"confirmado": "sim"})
    assert _pin_de(con, aluno["id"]) is None
    assert auditoria(con, "apagar_pin")[-1]["ator_tipo"] == "adm"


def test_apagar_pin_e_um_aluno_por_vez(adm, con, relogio, cfg):
    bruno = _com_pin(con, relogio, cfg)
    colega = _com_pin(con, relogio, cfg, "ana.ficticia@escola.example", "2B", "4321")
    adm.abrir(f"/painel/alunos/{bruno['id']}/apagar-pin")
    adm.enviar(f"/painel/alunos/{bruno['id']}/apagar-pin", {"confirmado": "sim"})
    assert _pin_de(con, bruno["id"]) is None
    assert _pin_de(con, colega["id"]) is not None  # a colega da mesma turma continua com PIN
    assert [r["alvo"] for r in auditoria(con, "apagar_pin")] == [f"aluno:{bruno['id']} Bruno Exemplo Lima (2º B)"]
    # não existe rota para apagar a turma inteira
    assert adm.cliente.post("/painel/turmas/apagar-pins", data={"csrf": adm.csrf, "turma": "2B"}).status_code == 404


def test_professor_zera_a_contagem_de_erros(prof, con, relogio, cfg, maquina):
    aluno = _com_pin(con, relogio, cfg)
    for _ in range(5):
        with pytest.raises(regras.ErroRegra):
            regras.login_aluno(con, relogio(), cfg, maquina, "bruno.lima@escola.example", "2B", "0000")
    assert "aguardando 30 s" in prof.texto("/painel/turmas?turma=1")
    prof.enviar(f"/painel/alunos/{aluno['id']}/zerar-tentativas", {"turma": "1"})
    assert con.execute("SELECT tentativas_erradas FROM alunos WHERE id = ?", (aluno["id"],)).fetchone()[0] == 0
    assert regras.login_aluno(con, relogio(), cfg, maquina, "bruno.lima@escola.example", "2B", "1234")


def test_adm_nao_libera_pin_pela_conta_compartilhada(adm, con):
    texto = adm.texto("/painel/turmas?turma=1")
    assert "Liberar cadastro de PIN por" not in texto and "Liberar novo PIN" not in texto
    for url in ("/painel/turmas/liberar", "/painel/alunos/1/liberar-pin"):
        assert adm.enviar(url, {"turma": "1"}).status_code == 403
    assert auditoria(con, "liberar_cadastro_pin") == [] == auditoria(con, "liberar_pin_do_aluno")
    assert cadeia.verificar_tudo(con) == []


def test_professor_nao_entra_nas_telas_do_adm(prof):
    for url in ("/painel/professores", "/painel/maquinas", "/painel/importar"):
        assert prof.cliente.get(url).status_code == 403, url
    assert prof.enviar("/painel/maquinas", {"nome": "NB-X"}).status_code == 403
    assert "Professores" not in prof.texto("/painel/sessoes").split("<main>")[0]


# ============================================================ 5. sessões

@pytest.fixture
def com_sessoes(con, relogio, cfg, caminho_banco):
    """Algumas sessões de vários tipos, em dias e turnos diferentes."""
    agora = relogio()
    for nome in ("NB-ESC-01", "NB-ESC-02", "NB-ESC-03"):
        regras.registrar_maquina(con, agora, SENHA_ADM, nome)
    m = {r["nome"]: r for r in con.execute("SELECT * FROM maquinas")}
    _com_pin(con, relogio, cfg)
    _com_pin(con, relogio, cfg, "fabio.reis@escola.example", "3A", "4321")

    def entrar(quando, maquina, email, turma, pin, token=None):
        return regras.login_aluno(con, quando, cfg, m[maquina], email, turma, pin, token)

    # dia 18, manhã (08:00 Brasília): normal
    s1 = entrar(agora, "NB-ESC-01", "bruno.lima@escola.example", "2B", "1234")
    regras.encerrar_sessao(con, agora + timedelta(minutes=40), m["NB-ESC-01"], s1)
    # dia 18, noite (19:00): PIN compartilhado (mesmo aluno em duas máquinas)
    noite = agora + timedelta(hours=11)
    entrar(noite, "NB-ESC-01", "fabio.reis@escola.example", "3A", "4321")
    entrar(noite + timedelta(minutes=5), "NB-ESC-02", "fabio.reis@escola.example", "3A", "4321")
    # dia 17: relógio do notebook 10 min adiantado
    ontem = agora - timedelta(days=1)
    adiantado = (ontem + timedelta(minutes=10)).isoformat()
    regras.login_aluno(con, ontem, cfg, m["NB-ESC-03"], "bruno.lima@escola.example", "2B", "1234", TOKEN,
                       regras.momento_do_evento(ontem, adiantado, adiantado))
    regras.encerrar_sessoes_sem_sinal(con, ontem + timedelta(minutes=10))
    # dia 17: retomada
    retomada = regras.retomar_sessao(con, ontem + timedelta(minutes=12), cfg, m["NB-ESC-03"], TOKEN,
                                     "token-novo-" + "y" * 20, regras.Momento(ontem + timedelta(minutes=12)))
    regras.encerrar_sessao(con, ontem + timedelta(minutes=30), m["NB-ESC-03"], retomada["sessao_id"])
    return m


def test_sessoes_lista_colunas_e_destaca_suspeitas(prof, com_sessoes):
    texto = prof.texto("/painel/sessoes")
    for coluna in ("Aluno", "Turma", "Máquina", "Entrada", "Saída", "Encerramento"):
        assert f"<th>{coluna}</th>" in texto
    assert "bruno.lima@escola.example" in texto
    assert "18/11/2026 08:00:00" in texto and "18/11/2026 08:40:00" in texto  # hora de Brasília
    assert "indício de PIN compartilhado" in texto
    assert "provisório" not in texto  # não existe mais login provisório
    assert "Relógio do notebook fora por mais de 5 min" in texto
    assert "Sessão retomada" in texto
    assert texto.count('<tr class="alerta">') >= 3


def test_filtro_por_data(prof, com_sessoes):
    texto = prof.texto("/painel/sessoes?data=2026-11-17")
    assert "17/11/2026" in texto and "18/11/2026 08:00" not in texto


def test_filtro_por_turno(prof, com_sessoes):
    manha = prof.texto("/painel/sessoes?data=2026-11-18&turno=manha")
    noite = prof.texto("/painel/sessoes?data=2026-11-18&turno=noite")
    assert "08:00:00" in manha and "19:00:00" not in manha
    assert "19:00:00" in noite and "08:00:00" not in noite


def test_filtro_por_turma_maquina_e_aluno(prof, com_sessoes):
    assert "Fabio" not in prof.texto("/painel/sessoes?turma=2-b") and "Bruno" in prof.texto("/painel/sessoes?turma=2-b")
    maquina = com_sessoes["NB-ESC-02"]["id"]
    texto = prof.texto(f"/painel/sessoes?maquina={maquina}")
    assert "Fabio Simulado Reis" in texto and "Bruno Exemplo Lima" not in texto
    assert "Bruno" not in prof.texto("/painel/sessoes?aluno=fabio")
    assert "Fabio" not in prof.texto("/painel/sessoes?aluno=bruno.lima@")  # também pelo e-mail


def test_filtro_so_suspeitas(prof, com_sessoes):
    texto = prof.texto("/painel/sessoes?suspeitas=1&data=2026-11-18&turno=manha")
    assert "Nenhuma sessão com esses filtros." in texto  # a da manhã do dia 18 é normal


def test_acesso_nao_autorizado_aparece_como_recusa_e_nao_como_sessao(prof, con, relogio, cfg, maquina):
    with pytest.raises(regras.ErroRegra):
        regras.login_aluno(con, relogio(), cfg, maquina, "fulano.inventado@escola.example", "9Z", "1234", TOKEN)
    assert "fulano.inventado@escola.example" not in prof.texto("/painel/sessoes")
    texto = prof.texto("/painel/ocorrencias")
    assert "<title>Ocorrências — Bastião</title>" in texto
    assert texto.count('id="acessos-nao-autorizados"') == 1  # a lista aparece uma vez só, no corpo
    recusas = texto.split('id="acessos-nao-autorizados"')[1]
    assert "fulano.inventado@escola.example" in recusas and "9Z" in recusas and "NB-ESC-01" in recusas
    assert "18/11/2026 08:00:00" in recusas
    assert "fulano.inventado@escola.example" not in texto.split('id="acessos-nao-autorizados"')[0]  # não é BURLA DO LOGIN


# ======================================================== 12. ocorrências

def test_ocorrencias_com_maquina_horario_e_aluno(prof, con, relogio, cfg, maquina):
    _com_pin(con, relogio, cfg)
    sessao = regras.login_aluno(con, relogio(), cfg, maquina, "bruno.lima@escola.example", "2B", "1234")
    for tipo in ("fila_adulterada", "fila_apagada", "cliente_encerrado_a_forca", "uso_sem_sessao",
                 "janela_contornada"):
        regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, tipo, regras.Momento(relogio()),
                                               sessao if tipo == "cliente_encerrado_a_forca" else None)
    regras.conferir_versao(con, relogio(), con.execute("SELECT * FROM maquinas").fetchone(), None)
    texto = prof.texto("/painel/ocorrencias")
    for rotulo in ("Fila do notebook alterada", "Fila do notebook apagada",
                   "Cliente encerrado sem aviso", "Tela de verificação empurrada para trás",
                   "Tela de verificação minimizada ou escondida",
                   "Máquina ativa sem versão do cliente"):
        assert rotulo in texto, rotulo
    assert "Bruno Exemplo Lima — 2º B" in texto
    assert "NB-ESC-01" in texto and "18/11/2026 08:00:00" in texto
    assert "Máquinas sem versão de cliente reconhecida" in texto
    so_fila = prof.texto("/painel/ocorrencias?tipo=fila_apagada")
    comuns = so_fila.split("Ocorrências de adulteração</h1>")[1]
    tabela = comuns.split("</select>")[1].split("acessos-nao-autorizados")[0]
    assert "Fila do notebook apagada" in tabela and "Fila do notebook alterada" not in tabela


INSTRUCAO = "BURLA DO LOGIN — verifique a sala, investigue quem burlou e cheque o notebook."


def _burlas(con, relogio, cfg, maquina):
    _com_pin(con, relogio, cfg)
    sessao = regras.login_aluno(con, relogio(), cfg, maquina, "bruno.lima@escola.example", "2B", "1234")
    regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, "fila_apagada", regras.Momento(relogio()))
    regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, "cliente_encerrado_a_forca",
                                           regras.Momento(relogio()), sessao)
    return [regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, tipo, regras.Momento(relogio()), sessao)
            for tipo in regras.TIPOS_BURLA_DO_LOGIN]


def test_burla_do_login_fica_no_topo_separada_e_com_a_instrucao(prof, con, relogio, cfg, maquina):
    _burlas(con, relogio, cfg, maquina)
    texto = prof.texto("/painel/ocorrencias")
    assert "USO INDEVIDO" not in texto  # nome antigo não aparece mais
    topo, comuns = texto.split("Ocorrências de adulteração</h1>")
    assert '<section id="burla-do-login" class="burla">' in topo and "<h1>BURLA DO LOGIN</h1>" in topo
    for rotulo in ("Tela de verificação empurrada para trás com a máquina em uso",
                   "Tela de verificação minimizada ou escondida com a máquina em uso"):
        assert rotulo in topo and rotulo not in comuns, rotulo
    secao = topo.split('id="burla-do-login"')[1]
    assert secao.count(INSTRUCAO) == 2  # a instrução em cada caso
    assert "Bruno Exemplo Lima — 2º B" in secao
    # "cliente encerrado à força" é comum, não vermelho
    rotulo_forca = "Cliente encerrado sem aviso (bateria, falta de energia ou à força)"
    assert rotulo_forca in comuns and rotulo_forca not in secao
    assert "Fila do notebook apagada" in comuns and "Fila do notebook apagada" not in secao
    # a faixa vermelha, com a instrução, aparece no alto de TODAS as páginas
    for url in ("/painel/sessoes", "/painel/turmas", "/painel/ocorrencias"):
        pagina = prof.texto(url)
        assert 'class="burla-faixa"' in pagina, url
        faixa = pagina.split('class="burla-faixa"')[1].split("</a>")[0]
        assert INSTRUCAO in faixa and "2 caso(s) ainda não verificado(s)" in faixa
        assert pagina.index("burla-faixa") < pagina.index("<main>")


def test_sem_burla_nao_ha_faixa(prof, con, relogio, maquina):
    for tipo in ("fila_apagada", "cliente_encerrado_a_forca"):
        regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, tipo, regras.Momento(relogio()))
    assert 'class="burla-faixa"' not in prof.texto("/painel/sessoes")
    assert "Nenhuma burla do login registrada." in prof.texto("/painel/ocorrencias")


def test_check_verificado_tira_da_faixa_e_grava_quem_e_quando(prof, con, relogio, cfg, maquina):
    primeira, segunda = _burlas(con, relogio, cfg, maquina)
    pagina = prof.texto("/painel/ocorrencias")
    acao = f'action="/painel/ocorrencias/{primeira}/verificado"'
    formulario = pagina.split(acao)[1].split("</form>")[0]
    assert "<textarea" not in formulario and 'type="text"' not in formulario  # um clique, sem texto
    relogio.avancar(minutes=7)
    resposta = prof.enviar(f"/painel/ocorrencias/{primeira}/verificado").get_data(as_text=True)
    assert "Caso marcado como verificado." in resposta
    assert "1 caso(s) ainda não verificado(s)" in resposta
    assert "✓ verificado" in resposta and "Maria Professora, 18/11/2026 08:07:00" in resposta
    registro = auditoria(con, "verificar_burla_do_login")[-1]
    assert (registro["ator_tipo"], registro["alvo"], registro["horario"]) == (
        "professor", f"ocorrencia:{primeira}", "2026-11-18T11:07:00+00:00")
    # marcar de novo não duplica
    assert "já foi marcado" in prof.enviar(f"/painel/ocorrencias/{primeira}/verificado").get_data(as_text=True)
    assert len(auditoria(con, "verificar_burla_do_login")) == 1
    prof.enviar(f"/painel/ocorrencias/{segunda}/verificado")
    assert 'class="burla-faixa"' not in prof.texto("/painel/sessoes")  # todos verificados: faixa some
    assert "Tela de verificação empurrada para trás" in prof.texto("/painel/ocorrencias")  # histórico fica
    assert cadeia.verificar_tudo(con) == []


def test_so_burla_pode_ser_marcada_como_verificada(adm, con, relogio, maquina):
    comum = regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, "cliente_encerrado_a_forca",
                                                   regras.Momento(relogio()))
    assert "não encontrado" in adm.enviar(f"/painel/ocorrencias/{comum}/verificado").get_data(as_text=True)
    assert auditoria(con, "verificar_burla_do_login") == []


def test_verificado_pelo_adm_mostra_adm(adm, con, relogio, maquina):
    caso = regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, "janela_contornada",
                                                  regras.Momento(relogio()))
    texto = adm.enviar(f"/painel/ocorrencias/{caso}/verificado").get_data(as_text=True)
    assert "Adm, 18/11/2026 08:00:00" in texto
    assert auditoria(con, "verificar_burla_do_login")[-1]["ator_tipo"] == "adm"


def test_faixa_nao_some_com_o_tempo_so_ao_verificar(prof, con, relogio, maquina):
    regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, "uso_sem_sessao", regras.Momento(relogio()))
    relogio.avancar(days=30)
    assert 'class="burla-faixa"' in prof.texto("/painel/sessoes")


def test_ocorrencias_sao_so_leitura(prof):
    assert prof.cliente.post("/painel/ocorrencias", data={"csrf": prof.csrf}).status_code == 405


# ============================================== 13. uso sem registro

def test_tela_de_uso_sem_registro_explica_o_modulo_4(prof):
    texto = prof.texto("/painel/uso-sem-registro")
    assert "módulo 4" in texto and "Nenhum evento do Windows recebido ainda" in texto


# ===================================================== 6. professores (PDV)

def test_cadastro_de_professor_estilo_pdv(adm, con):
    texto = adm.enviar("/painel/professores", {"nome": "Rita Nova", "usuario": "prof.rita",
                                               "senha": "inicial-123"}).get_data(as_text=True)
    assert "Professor Rita Nova criado" in texto
    assert "aguardando 1º acesso" in texto
    assert auditoria(con, "criar_professor")[-1]["alvo"] == "professor:prof.rita"


def test_cadastro_de_professor_com_erro_mantem_o_formulario(adm):
    texto = adm.enviar("/painel/professores", {"nome": "Rita Nova", "usuario": "prof.rita",
                                               "senha": "curta"}).get_data(as_text=True)
    assert "pelo menos 10" in texto and 'value="Rita Nova"' in texto


def test_usuario_adm_e_reservado(adm):
    texto = adm.enviar("/painel/professores", {"nome": "Falso Adm", "usuario": "ADM",
                                               "senha": "inicial-123"}).get_data(as_text=True)
    assert "reservado" in texto


def test_busca_de_professores(adm, con, relogio):
    regras.criar_professor(con, relogio(), SENHA_ADM, "prof.joao", "João da Silva", "inicial-123")
    texto = adm.texto("/painel/professores?q=joao")
    assert "João da Silva" in texto and "Maria Professora" not in texto
    assert "Maria Professora" in adm.texto("/painel/professores?q=prof.maria")


def test_ativar_e_desativar_professor(adm, app, con):
    prof_id = con.execute("SELECT id FROM professores WHERE usuario = 'prof.maria'").fetchone()["id"]
    adm.abrir("/painel/professores")
    texto = adm.enviar(f"/painel/professores/{prof_id}/ativo", {"ativo": "0"}).get_data(as_text=True)
    assert "desativado" in texto
    assert "Este login foi desativado" in Navegador(app).entrar("prof.maria", SENHA_PROF).get_data(as_text=True)
    adm.enviar(f"/painel/professores/{prof_id}/ativo", {"ativo": "1"})
    assert "Sessões" in Navegador(app).entrar("prof.maria", SENHA_PROF).get_data(as_text=True)
    assert [a["acao"] for a in con.execute("SELECT acao FROM auditoria WHERE acao LIKE '%ativar_professor'")] == [
        "desativar_professor", "ativar_professor"]


def test_redefinir_senha_inicial(adm, app, con):
    prof_id = con.execute("SELECT id FROM professores WHERE usuario = 'prof.maria'").fetchone()["id"]
    adm.abrir("/painel/professores")
    adm.enviar(f"/painel/professores/{prof_id}/senha", {"senha": "redefinida-1"})
    novo = Navegador(app)
    assert "Primeiro acesso" in novo.entrar("prof.maria", "redefinida-1").get_data(as_text=True)


# ============================================================= 7. máquinas

def test_registrar_maquina_mostra_o_token_uma_vez(adm, con):
    resposta = adm.enviar("/painel/maquinas", {"nome": "NB-ESC-09", "numero_fisico": "09"})
    texto = resposta.get_data(as_text=True)
    token = re.search(r'<code class="token">([^<]+)</code>', texto).group(1)
    assert resposta.headers["Cache-Control"] == "no-store"
    assert regras.maquina_pelo_token(con, token)["nome"] == "NB-ESC-09"
    assert token not in adm.texto("/painel/maquinas")


def test_revogar_e_reemitir_token(adm, con, maquina):
    adm.abrir("/painel/maquinas")
    adm.enviar("/painel/maquinas/NB-ESC-01/revogar")
    assert con.execute("SELECT revogada_em FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()[0]
    assert "Reemitir token" in adm.texto("/painel/maquinas")
    texto = adm.enviar("/painel/maquinas/NB-ESC-01/reemitir").get_data(as_text=True)
    token = re.search(r'<code class="token">([^<]+)</code>', texto).group(1)
    assert regras.maquina_pelo_token(con, token)["nome"] == "NB-ESC-01"
    assert [a["acao"] for a in con.execute("SELECT acao FROM auditoria WHERE acao IN "
                                           "('revogar_maquina', 'reemitir_token') ORDER BY id")] == [
        "revogar_maquina", "reemitir_token"]


def test_alterar_numero_fisico(adm, con, maquina):
    adm.abrir("/painel/maquinas")
    adm.enviar("/painel/maquinas/NB-ESC-01/numero", {"numero_fisico": "17"})
    assert con.execute("SELECT numero_fisico FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()[0] == "17"
    assert json.loads(auditoria(con, "alterar_numero_fisico")[-1]["detalhes"]) == {"antes": "01", "depois": "17"}


def test_registrar_versao_do_cliente(adm, con):
    from cliente.integridade import hash_da_versao
    texto = adm.texto("/painel/maquinas")
    assert hash_da_versao() in texto  # o campo já vem preenchido com a versão deste servidor
    adm.enviar("/painel/versoes", {"hash": hash_da_versao(), "descricao": "piloto"})
    assert con.execute("SELECT descricao FROM versoes_cliente").fetchone()[0] == "piloto"
    assert "64 caracteres" in adm.enviar("/painel/versoes", {"hash": "curto"}).get_data(as_text=True)


# ======================================================== 8. importar alunos

def _enviar_csv(adm, conteudo: bytes, nome="lista.csv"):
    adm.abrir("/painel/importar")
    return adm.enviar("/painel/importar", {"arquivo": (io.BytesIO(conteudo), nome)},
                      content_type="multipart/form-data")


def test_importacao_mostra_previa_e_duplicados_antes_de_gravar(adm, con):
    antes = con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0]
    texto = _enviar_csv(adm, ("nome;email;turma\nJoão Novo;joao@escola.example;1º C\n"
                             "Bruno Exemplo Lima;bruno.2@escola.example;3º A\n"
                             "Bruno Exemplo Lima;bruno.lima@escola.example;2º B\n").encode()) \
        .get_data(as_text=True)
    assert "<strong>2</strong> aluno(s) novo(s)" in texto and "<strong>1</strong> já existem" in texto
    assert "Possíveis duplicados" in texto and "bruno.2@escola.example — 3º A (novo)" in texto
    assert "Turmas que serão criadas:</strong> 1º C" in texto
    assert con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0] == antes  # nada gravado ainda

    adm.csrf = re.search(r'name="csrf" value="([^"]+)"', texto).group(1)
    texto = adm.enviar("/painel/importar/confirmar").get_data(as_text=True)
    assert "2 aluno(s) novo(s)" in texto
    assert con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0] == antes + 2
    assert auditoria(con, "importar_alunos")[-1]["alvo"] == "arquivo:lista.csv"


def test_importacao_cancelada_nao_grava(adm, con):
    antes = con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0]
    _enviar_csv(adm, b"nome,email,turma\nJoao Novo,joao@escola.example,1C\n")
    assert "nada foi gravado" in adm.enviar("/painel/importar/cancelar").get_data(as_text=True)
    assert "Nenhuma importação aguardando" in adm.enviar("/painel/importar/confirmar").get_data(as_text=True)
    assert con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0] == antes


def test_importacao_aceita_csv_do_excel(adm, con):
    texto = _enviar_csv(adm, "nome;email;turma\nJosé Acentuado;jose@escola.example;1º C\n".encode("cp1252")).get_data(as_text=True)
    assert "José Acentuado" in texto


def test_importacao_com_csv_invalido(adm):
    assert "colunas" in _enviar_csv(adm, b"nome,sala\nx,y\n").get_data(as_text=True)


# ============================================================ 14. semear-demo

def test_semear_demo_recusa_o_banco_real(tmp_path):
    with pytest.raises(regras.ErroRegra) as erro:
        semear_demo(tmp_path / "real.sqlite3", tmp_path / "s.json", banco_real=tmp_path / "real.sqlite3")
    assert erro.value.codigo == "banco_real"


def test_semear_demo_recusa_banco_com_dados(caminho_banco, con, tmp_path):
    with pytest.raises(regras.ErroRegra) as erro:
        semear_demo(caminho_banco, tmp_path / "demo.json", banco_real=tmp_path / "outro.sqlite3")
    assert erro.value.codigo == "banco_com_dados"


def test_comando_semear_demo_no_caminho_padrao_e_recusado(capsys):
    assert main(["semear-demo"]) == 1
    assert "não roda no banco real" in capsys.readouterr().err


@pytest.fixture(scope="module")
def banco_demo(tmp_path_factory):
    pasta = tmp_path_factory.mktemp("demo")
    from datetime import datetime, timezone
    agora = datetime(2026, 11, 18, 21, 0, tzinfo=timezone.utc)  # 18h em Brasília
    semear_demo(pasta / "demo.sqlite3", pasta / "servidor.json", agora=agora, banco_real=pasta / "real.sqlite3")
    return pasta, agora


def test_demo_tem_de_tudo_e_cadeia_valida(banco_demo):
    from servidor.banco import conectar
    pasta, _ = banco_demo
    con = conectar(pasta / "demo.sqlite3")
    assert cadeia.verificar_tudo(con) == []
    assert {t["nome"] for t in regras.listar_turmas(con)} == {"1º DS", "2º DS", "3º DS"}  # só as turmas de Desenvolvimento de Sistemas
    assert con.execute("SELECT COUNT(*) FROM professores").fetchone()[0] == 5  # 4 professores e 1 operador
    assert len(regras.alunos_para_redefinir_pin(con)) >= 1  # a marca amarela aparece na demo
    assert con.execute("SELECT COUNT(*) FROM maquinas").fetchone()[0] == 10
    assert con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] > 50
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE origem = 'provisoria' OR aluno_id IS NULL OR email IS NULL"
                       ).fetchone()[0] == 0
    assert len(regras.acessos_nao_autorizados(con)) >= 2
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE revisar_relogio = 1").fetchone()[0]
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE origem = 'retomada'").fetchone()[0]
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE motivo_encerramento = ?",
                       (regras.MOTIVO_NOVO_LOGIN_ALUNO,)).fetchone()[0]
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE tipo_encerramento = 'sem_aviso'").fetchone()[0]
    tipos = {r[0] for r in con.execute("SELECT tipo FROM ocorrencias")}
    # só o que o cliente de hoje gera (os tipos antigos continuam aceitos, mas não acontecem mais)
    assert tipos == {"uso_sem_sessao", "janela_contornada", "versao_desconhecida", "versao_ausente"}
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE tipo_encerramento = 'inatividade'").fetchone()[0]
    con.close()


def test_painel_no_banco_demo(banco_demo):
    from servidor.configuracao import carregar_configuracao
    from tests.conftest import Relogio
    pasta, agora = banco_demo
    app = criar_app(pasta / "demo.sqlite3", carregar_configuracao(pasta / "servidor.json"), relogio=Relogio(agora))
    nav = Navegador(app)
    texto = nav.entrar("adm", SENHA_ADM_DEMO).get_data(as_text=True)
    assert "BANCO DE DEMONSTRAÇÃO" in texto
    assert "indício de PIN compartilhado" in texto
    assert "BURLA DO LOGIN — verifique a sala" in texto
    assert "3 caso(s) ainda não verificado(s)" in texto  # 4 casos, 1 já verificado pela prof.ana
    assert "✓ verificado" in nav.abrir("/painel/ocorrencias").get_data(as_text=True)
    for url in ("/painel/ocorrencias", "/painel/turmas?turma=2", "/painel/professores", "/painel/maquinas",
                "/painel/uso-sem-registro", "/painel/importar"):
        assert nav.abrir(url).status_code == 200, url
    prof = Navegador(app)
    assert "Sessões" in prof.entrar("prof.ana", SENHA_PROF_DEMO).get_data(as_text=True)
    assert "Primeiro acesso" in Navegador(app).entrar("prof.davi", SENHA_PROF_DEMO).get_data(as_text=True)
