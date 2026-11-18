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
    assert prof.enviar("/painel/turmas/liberar", {"sala": "2B"}, csrf=False).status_code == 400
    assert prof.enviar("/painel/turmas/liberar", {"sala": "2B", "csrf": "inventado"}).status_code == 400
    assert auditoria(con, "liberar_cadastro_pin") == []
    assert prof.enviar("/painel/turmas/liberar", {"sala": "2B"}).status_code == 200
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


def test_conteudo_digitado_e_escapado(adm, con, relogio, maquina):
    from servidor.configuracao import Configuracao
    cfg = Configuracao(b"p" * 32, 1000, "x", "/tmp/a")
    regras.login_provisorio(con, relogio(), cfg, maquina, "<script>alert(1)</script>", "1A", "1234", TOKEN,
                            regras.Momento(relogio()))
    texto = adm.texto("/painel/sessoes")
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
             ({"atual": SENHA_PROF, "nova": "curta", "confirmacao": "curta"}, "pelo menos 8"),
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

def _com_pin(con, relogio, cfg, nome="Bruno Exemplo Lima", sala="2B", pin="1234"):
    prof_id = con.execute("SELECT id FROM professores").fetchone()["id"]
    regras.liberar_cadastro(con, relogio(), prof_id, sala)
    regras.cadastrar_pin(con, relogio(), cfg, nome, sala, pin, pin)
    return con.execute("SELECT * FROM alunos WHERE nome = ?", (nome,)).fetchone()


def test_professor_libera_a_sala_por_30_minutos(prof, con, relogio):
    texto = prof.texto("/painel/turmas?sala=2b")
    assert "Cadastro de PIN fechado" in texto and "Bruno Exemplo Lima" in texto
    resposta = prof.enviar("/painel/turmas/liberar", {"sala": "2º B"})
    assert "liberado até 08:30" in resposta.get_data(as_text=True)  # 08:00 + 30 min, hora de Brasília
    assert regras.sala_liberada(con, relogio(), "2b")
    relogio.avancar(minutes=30)
    assert "Cadastro de PIN fechado" in prof.texto("/painel/turmas?sala=2b")


def test_professor_apaga_o_pin(prof, con, relogio, cfg):
    aluno = _com_pin(con, relogio, cfg)
    prof.abrir("/painel/turmas?sala=2b")
    resposta = prof.enviar(f"/painel/alunos/{aluno['id']}/apagar-pin", {"sala": "2º B"})
    assert "PIN apagado" in resposta.get_data(as_text=True)
    assert con.execute("SELECT pin_hash FROM alunos WHERE id = ?", (aluno["id"],)).fetchone()[0] is None
    assert auditoria(con, "apagar_pin")[-1]["ator_tipo"] == "professor"


def test_professor_zera_a_contagem_de_erros(prof, con, relogio, cfg, maquina):
    aluno = _com_pin(con, relogio, cfg)
    for _ in range(5):
        with pytest.raises(regras.ErroRegra):
            regras.login_aluno(con, relogio(), cfg, maquina, "Bruno Exemplo Lima", "2B", "0000")
    assert "aguardando 30 s" in prof.texto("/painel/turmas?sala=2b")
    prof.enviar(f"/painel/alunos/{aluno['id']}/zerar-tentativas", {"sala": "2º B"})
    assert con.execute("SELECT tentativas_erradas FROM alunos WHERE id = ?", (aluno["id"],)).fetchone()[0] == 0
    assert regras.login_aluno(con, relogio(), cfg, maquina, "Bruno Exemplo Lima", "2B", "1234")


def test_adm_tambem_faz_o_que_o_professor_faz(adm, con):
    adm.abrir("/painel/turmas?sala=2b")
    adm.enviar("/painel/turmas/liberar", {"sala": "2º B"})
    registro = auditoria(con, "liberar_cadastro_pin")[-1]
    assert (registro["ator_tipo"], registro["ator_id"]) == ("adm", 1)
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
    _com_pin(con, relogio, cfg, "Fabio Simulado Reis", "3A", "4321")

    def entrar(quando, maquina, nome, sala, pin, token=None):
        return regras.login_aluno(con, quando, cfg, m[maquina], nome, sala, pin, token)

    # dia 18, manhã (08:00 Brasília): normal
    s1 = entrar(agora, "NB-ESC-01", "Bruno Exemplo Lima", "2B", "1234")
    regras.encerrar_sessao(con, agora + timedelta(minutes=40), m["NB-ESC-01"], s1)
    # dia 18, noite (19:00): PIN compartilhado (mesmo aluno em duas máquinas)
    noite = agora + timedelta(hours=11)
    entrar(noite, "NB-ESC-01", "Fabio Simulado Reis", "3A", "4321")
    entrar(noite + timedelta(minutes=5), "NB-ESC-02", "Fabio Simulado Reis", "3A", "4321")
    # dia 17: provisório com PIN errado e relógio fora
    ontem = agora - timedelta(days=1)
    regras.login_provisorio(con, ontem, cfg, m["NB-ESC-03"], "Bruno Exemplo Lima", "2B", "9999", TOKEN,
                            regras.momento_do_evento(ontem, (ontem + timedelta(minutes=10)).isoformat(),
                                                     (ontem + timedelta(minutes=20)).isoformat()))
    regras.encerrar_sessoes_sem_sinal(con, ontem + timedelta(minutes=10))
    # dia 17: retomada
    retomada = regras.retomar_sessao(con, ontem + timedelta(minutes=12), cfg, m["NB-ESC-03"], TOKEN,
                                     "token-novo-" + "y" * 20, regras.Momento(ontem + timedelta(minutes=12)))
    regras.encerrar_sessao(con, ontem + timedelta(minutes=30), m["NB-ESC-03"], retomada["sessao_id"])
    return m


def test_sessoes_lista_colunas_e_destaca_suspeitas(prof, com_sessoes):
    texto = prof.texto("/painel/sessoes")
    for coluna in ("Aluno", "Sala", "Máquina", "Entrada", "Saída", "Encerramento"):
        assert f"<th>{coluna}</th>" in texto
    assert "18/11/2026 08:00:00" in texto and "18/11/2026 08:40:00" in texto  # hora de Brasília
    assert "indício de PIN compartilhado" in texto
    assert "PIN provisório não conferiu" in texto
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


def test_filtro_por_sala_maquina_e_aluno(prof, com_sessoes):
    assert "Fabio" not in prof.texto("/painel/sessoes?sala=2-b") and "Bruno" in prof.texto("/painel/sessoes?sala=2-b")
    maquina = com_sessoes["NB-ESC-02"]["id"]
    texto = prof.texto(f"/painel/sessoes?maquina={maquina}")
    assert "Fabio Simulado Reis" in texto and "Bruno Exemplo Lima" not in texto
    assert "Bruno" not in prof.texto("/painel/sessoes?aluno=fabio")


def test_filtro_so_suspeitas(prof, com_sessoes):
    texto = prof.texto("/painel/sessoes?suspeitas=1&data=2026-11-18&turno=manha")
    assert "Nenhuma sessão com esses filtros." in texto  # a da manhã do dia 18 é normal


def test_sessao_sem_aluno_mostra_o_que_foi_digitado(prof, con, relogio, cfg, maquina):
    regras.login_provisorio(con, relogio(), cfg, maquina, "Fulano Inventado", "9Z", "1234", TOKEN,
                            regras.Momento(relogio()))
    texto = prof.texto("/painel/sessoes")
    assert "“Fulano Inventado” (não está na lista)" in texto
    assert "nome/sala que não existem" in texto


# ======================================================== 12. ocorrências

def test_ocorrencias_com_maquina_horario_e_aluno(prof, con, relogio, cfg, maquina):
    _com_pin(con, relogio, cfg)
    sessao = regras.login_aluno(con, relogio(), cfg, maquina, "Bruno Exemplo Lima", "2B", "1234")
    for tipo in ("fila_adulterada", "fila_apagada", "cliente_encerrado_a_forca", "uso_sem_sessao"):
        regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, tipo, regras.Momento(relogio()),
                                               sessao if tipo == "cliente_encerrado_a_forca" else None)
    regras.conferir_fila(con, relogio(), maquina, {"instancia": "a", "seq": 1})
    regras.conferir_fila(con, relogio(), maquina, {"instancia": "b", "seq": 1})
    regras.conferir_versao(con, relogio(), con.execute("SELECT * FROM maquinas").fetchone(), None)
    texto = prof.texto("/painel/ocorrencias")
    for rotulo in ("Fila do notebook alterada", "Fila do notebook apagada", "Fila do notebook trocada por outra",
                   "Cliente encerrado à força", "Notebook em uso sem sessão aberta",
                   "Máquina ativa sem versão do cliente"):
        assert rotulo in texto, rotulo
    assert "Bruno Exemplo Lima — 2º B" in texto
    assert "NB-ESC-01" in texto and "18/11/2026 08:00:00" in texto
    assert "Máquinas sem versão de cliente reconhecida" in texto
    so_fila = prof.texto("/painel/ocorrencias?tipo=fila_apagada")
    assert "Fila do notebook apagada" in so_fila and "Cliente encerrado à força</td>" not in so_fila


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
    assert "pelo menos 8" in texto and 'value="Rita Nova"' in texto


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
    texto = _enviar_csv(adm, "nome;sala\nJoão Novo;1º C\nBruno Exemplo Lima;3º A\nBruno Exemplo Lima;2º B\n".encode()) \
        .get_data(as_text=True)
    assert "<strong>2</strong> aluno(s) novo(s)" in texto and "<strong>1</strong> já existem" in texto
    assert "Possíveis duplicados" in texto and "Bruno Exemplo Lima: 2º B, 3º A (novo)" in texto
    assert con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0] == antes  # nada gravado ainda

    adm.csrf = re.search(r'name="csrf" value="([^"]+)"', texto).group(1)
    texto = adm.enviar("/painel/importar/confirmar").get_data(as_text=True)
    assert "2 aluno(s) novo(s)" in texto
    assert con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0] == antes + 2
    assert auditoria(con, "importar_alunos")[-1]["alvo"] == "arquivo:lista.csv"


def test_importacao_cancelada_nao_grava(adm, con):
    antes = con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0]
    _enviar_csv(adm, b"nome,sala\nJoao Novo,1C\n")
    assert "nada foi gravado" in adm.enviar("/painel/importar/cancelar").get_data(as_text=True)
    assert "Nenhuma importação aguardando" in adm.enviar("/painel/importar/confirmar").get_data(as_text=True)
    assert con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0] == antes


def test_importacao_aceita_csv_do_excel(adm, con):
    texto = _enviar_csv(adm, "nome;sala\nJosé Acentuado;1º C\n".encode("cp1252")).get_data(as_text=True)
    assert "José Acentuado" in texto


def test_importacao_com_csv_invalido(adm):
    assert "colunas" in _enviar_csv(adm, b"aluno,turma\nx,y\n").get_data(as_text=True)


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
    assert con.execute("SELECT COUNT(DISTINCT sala_chave) FROM alunos").fetchone()[0] == 6
    assert con.execute("SELECT COUNT(*) FROM professores").fetchone()[0] == 4
    assert con.execute("SELECT COUNT(*) FROM maquinas").fetchone()[0] == 10
    assert con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] > 50
    motivos = {r[0] for r in con.execute("SELECT motivo_suspeita FROM sessoes WHERE suspeita = 1")}
    assert {"pin_errado", "nome_ou_sala_inexistente", "pin_errado_no_retorno"} <= motivos
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE revisar_relogio = 1").fetchone()[0]
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE origem = 'retomada'").fetchone()[0]
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE motivo_encerramento = ?",
                       (regras.MOTIVO_NOVO_LOGIN_ALUNO,)).fetchone()[0]
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE tipo_encerramento = 'sem_aviso'").fetchone()[0]
    tipos = {r[0] for r in con.execute("SELECT tipo FROM ocorrencias")}
    assert {"fila_adulterada", "fila_apagada", "fila_reiniciada", "fila_com_lacuna", "cliente_encerrado_a_forca",
            "uso_sem_sessao", "versao_desconhecida", "versao_ausente"} <= tipos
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
    for url in ("/painel/ocorrencias", "/painel/turmas?sala=2A", "/painel/professores", "/painel/maquinas",
                "/painel/uso-sem-registro", "/painel/importar"):
        assert nav.abrir(url).status_code == 200, url
    prof = Navegador(app)
    assert "Sessões" in prof.entrar("prof.ana", SENHA_PROF_DEMO).get_data(as_text=True)
    assert "Primeiro acesso" in Navegador(app).entrar("prof.davi", SENHA_PROF_DEMO).get_data(as_text=True)
