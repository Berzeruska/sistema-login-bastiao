"""Arquitetura online, etapa 1: HTTPS obrigatório e limite de tentativas na rede.

Nenhum teste abre janela."""

import dataclasses
import http.client
import json
import threading
from datetime import timedelta
from pathlib import Path

import pytest
import waitress

from cliente import nucleo as N
from cliente.rede import LimiteDePedidos, Servidor
from servidor import configuracao
from servidor.api import criar_app
from servidor.cli import main, opcoes_do_waitress
from servidor.configuracao import ErroConfiguracao
from servidor.limites import LIMITES_PADRAO, Limitador, Limite, chave_de_ip
from tests.conftest import INICIO, SENHA_ADM, SENHA_PROF, Cenario
from tests.test_cliente import amb, entrar  # noqa: F401 (amb é fixture)

RAIZ = Path(__file__).resolve().parent.parent
HTTPS = "https://bastiao.exemplo"


def _cfg(cfg, **mudancas):
    return dataclasses.replace(cfg, **{"modo_local": False, **mudancas})


@pytest.fixture
def site(con, caminho_banco, relogio, cfg):
    """O site como na hospedagem: só HTTPS, pedidos vindos da internet."""
    return criar_app(caminho_banco, _cfg(cfg), relogio=relogio).test_client()


def _de(ip):
    return {"REMOTE_ADDR": ip}


# ======================================================== HTTPS obrigatório

@pytest.mark.parametrize("metodo,rota", [("GET", "/"), ("GET", "/painel/login"), ("POST", "/painel/login"),
                                         ("POST", "/api/notebook/login"), ("POST", "/api/professor/login")])
def test_http_e_recusado_em_toda_rota(site, metodo, rota):
    r = site.open(rota, method=metodo, json={}, base_url="http://bastiao.exemplo")
    assert r.status_code == 403 and r.json["erro"] == "https_obrigatorio"
    assert "Strict-Transport-Security" not in r.headers


def test_http_e_recusado_mesmo_de_rede_interna_ou_da_propria_maquina(site):
    for ip in ("127.0.0.1", "192.168.1.50", "200.160.2.3"):
        assert site.get("/painel/login", environ_base=_de(ip)).status_code == 403


def test_https_atende_de_qualquer_lugar(site):
    for ip in ("200.160.2.3", "192.168.1.50", "2001:4860::8888"):
        r = site.get("/painel/login", base_url=HTTPS, environ_base=_de(ip))
        assert r.status_code == 200
        assert r.headers["Strict-Transport-Security"] == "max-age=31536000"


def test_cookie_do_painel_so_viaja_por_https(site):
    cookie = site.get("/painel/login", base_url=HTTPS).headers["Set-Cookie"]
    for marca in ("Secure", "HttpOnly", "SameSite=Strict"):
        assert marca in cookie


def test_cabecalho_forjado_nao_vira_https_no_programa(site):
    # Quem interpreta X-Forwarded-Proto é só o waitress, e só vindo do proxy.
    assert site.get("/painel/login", headers={"X-Forwarded-Proto": "https"}).status_code == 403


# ---------------------------------------------------- modo local (demo)

def test_modo_local_atende_so_a_propria_maquina(con, caminho_banco, relogio, cfg):
    cliente = criar_app(caminho_banco, _cfg(cfg, modo_local=True), relogio=relogio).test_client()
    for ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        assert cliente.get("/painel/login", environ_base=_de(ip)).status_code == 200
    for ip in ("192.168.1.50", "200.160.2.3", "", "x"):
        r = cliente.get("/painel/login", environ_base=_de(ip))
        assert r.status_code == 403 and r.json["erro"] == "somente_local"


@pytest.mark.parametrize("cabecalho", ["X-Forwarded-For", "X-Forwarded-Proto", "X-Forwarded-Host", "Forwarded"])
def test_modo_local_recusa_proxy_ou_tunel_na_frente(con, caminho_banco, relogio, cfg, cabecalho):
    cliente = criar_app(caminho_banco, _cfg(cfg, modo_local=True), relogio=relogio).test_client()
    assert cliente.get("/painel/login", headers={cabecalho: "https"}).status_code == 403


def _config(tmp_path, **dados):
    caminho = tmp_path / "servidor.json"
    configuracao.gerar_configuracao(caminho, iteracoes_pin=1_000)
    caminho.write_text(json.dumps({**json.loads(caminho.read_text()), **dados}))
    return caminho


def test_instalacao_nova_exige_https(tmp_path):
    cfg = configuracao.carregar_configuracao(_config(tmp_path))
    assert (cfg.modo_local, cfg.proxy_confiavel, cfg.proxies) == (False, "127.0.0.1", 1)


def test_config_antiga_sem_os_campos_novos_exige_https(tmp_path):
    caminho = _config(tmp_path)
    dados = json.loads(caminho.read_text())
    for campo in ("modo_local", "proxy_confiavel", "proxies"):
        del dados[campo]
    caminho.write_text(json.dumps(dados))
    assert configuracao.carregar_configuracao(caminho).modo_local is False


@pytest.mark.parametrize("campo,valor", [
    ("modo_local", "false"), ("modo_local", 1), ("proxy_confiavel", "caddy"), ("proxy_confiavel", 5),
    ("proxies", 0), ("proxies", "1"), ("proxies", True), ("limites", []), ("limites", {"x": [1, 1]}),
    ("limites", {"maquina": [0, 60]}), ("limites", {"maquina": 30})])
def test_config_invalida_nao_sobe(tmp_path, campo, valor):
    with pytest.raises(ErroConfiguracao):
        configuracao.carregar_configuracao(_config(tmp_path, **{campo: valor}))


def test_limites_do_arquivo_sao_usados(tmp_path):
    cfg = configuracao.carregar_configuracao(_config(tmp_path, limites={"maquina": [7, 30]}))
    limites = Limitador(cfg.limites).limites
    assert limites["maquina"] == Limite(7, 30) and limites["aluno"] == LIMITES_PADRAO["aluno"]


def test_rodar_passa_o_proxy_ao_waitress(tmp_path, monkeypatch):
    chamado = {}
    monkeypatch.setattr(waitress, "serve", lambda app, **kw: chamado.update(kw))
    caminho = _config(tmp_path, proxy_confiavel="*", proxies=2)
    assert main(["--banco", str(tmp_path / "b.sqlite3"), "--config", str(caminho), "rodar"]) == 0
    assert (chamado["host"], chamado["trusted_proxy"], chamado["trusted_proxy_count"]) == ("127.0.0.1", "*", 2)
    assert chamado["clear_untrusted_proxy_headers"] is True


@pytest.mark.parametrize("extra,argumentos", [({"modo_local": True}, ["--host", "0.0.0.0"]), ({}, ["--dev"])])
def test_rodar_recusa_combinacoes_inseguras(tmp_path, monkeypatch, capsys, extra, argumentos):
    monkeypatch.setattr(waitress, "serve", lambda *a, **k: pytest.fail("não devia subir"))
    caminho = _config(tmp_path, **extra)
    assert main(["--banco", str(tmp_path / "b.sqlite3"), "--config", str(caminho), "rodar", *argumentos]) == 1
    assert "local" in capsys.readouterr().err


# ------------------------------------- de verdade: waitress atrás de um proxy

def _pedir_ao_waitress(caminho_banco, cfg, relogio, cabecalhos):
    app = criar_app(caminho_banco, cfg, relogio=relogio)
    vistos = []

    def espiao(environ, start_response):
        vistos.append(environ["REMOTE_ADDR"])
        return app(environ, start_response)
    servidor = waitress.create_server(espiao, host="127.0.0.1", port=0, threads=2, **opcoes_do_waitress(cfg))
    fio = threading.Thread(target=servidor.run, daemon=True)
    fio.start()
    try:
        conexao = http.client.HTTPConnection("127.0.0.1", servidor.effective_port, timeout=10)
        conexao.request("GET", "/painel/login", headers=cabecalhos)
        status = conexao.getresponse().status
        conexao.close()
        return status, vistos
    finally:
        servidor.close()


def test_proxy_confiavel_diz_que_e_https_e_qual_o_ip(con, caminho_banco, relogio, cfg):
    status, vistos = _pedir_ao_waitress(caminho_banco, _cfg(cfg), relogio, {
        "X-Forwarded-Proto": "https", "X-Forwarded-For": "8.8.8.8, 200.160.2.3"})
    assert status == 200
    assert vistos == ["200.160.2.3"]  # o IP que o proxy viu, não o "8.8.8.8" inventado pelo cliente


def test_proxy_que_recebeu_http_e_recusado(con, caminho_banco, relogio, cfg):
    assert _pedir_ao_waitress(caminho_banco, _cfg(cfg), relogio, {"X-Forwarded-Proto": "http"})[0] == 403
    assert _pedir_ao_waitress(caminho_banco, _cfg(cfg), relogio, {})[0] == 403


def test_quem_nao_e_o_proxy_nao_finge_https_nem_outro_ip(con, caminho_banco, relogio, cfg):
    cfg = _cfg(cfg, proxy_confiavel="10.9.9.9")  # o pedido do teste vem de 127.0.0.1
    status, vistos = _pedir_ao_waitress(caminho_banco, cfg, relogio, {
        "X-Forwarded-Proto": "https", "X-Forwarded-For": "200.160.2.3"})
    assert status == 403 and vistos == ["127.0.0.1"]


def test_modo_local_no_waitress(con, caminho_banco, relogio, cfg):
    local = _cfg(cfg, modo_local=True)
    assert _pedir_ao_waitress(caminho_banco, local, relogio, {})[0] == 200
    assert _pedir_ao_waitress(caminho_banco, local, relogio, {"X-Forwarded-For": "200.160.2.3"})[0] == 403


# ============================================================== o limitador

def test_janela_deslizante():
    limitador = Limitador({"maquina": Limite(2, 60)})
    assert limitador.contar("maquina", "1", INICIO) == 0
    assert limitador.contar("maquina", "1", INICIO + timedelta(seconds=20)) == 0
    assert limitador.contar("maquina", "1", INICIO + timedelta(seconds=30)) == 30  # até o 1º pedido sair da janela
    assert limitador.contar("maquina", "2", INICIO + timedelta(seconds=30)) == 0   # outra chave não é afetada
    assert limitador.contar("maquina", "1", INICIO + timedelta(seconds=60)) == 0


def test_insistir_durante_a_espera_nao_aumenta_a_espera():
    limitador = Limitador({"maquina": Limite(1, 60)})
    limitador.contar("maquina", "1", INICIO)
    for s in range(1, 60):
        assert limitador.contar("maquina", "1", INICIO + timedelta(seconds=s)) == 60 - s
    assert limitador.contar("maquina", "1", INICIO + timedelta(seconds=60)) == 0


def test_memoria_tem_teto_e_descarta_o_mais_antigo():
    limitador = Limitador({"maquina": Limite(1, 60)}, maximo_de_chaves=3)
    for chave in ("a", "b", "c"):
        limitador.contar("maquina", chave, INICIO)
    limitador.contar("maquina", "a", INICIO)  # "a" volta a ser recente
    limitador.contar("maquina", "d", INICIO)
    assert [chave for _, chave in limitador._pedidos] == ["c", "a", "d"]


def test_ipv6_conta_pelo_bloco_e_ipv4_pelo_endereco():
    assert chave_de_ip("2001:db8:1:2::1") == chave_de_ip("2001:db8:1:2:ffff::9") != chave_de_ip("2001:db8:1:3::1")
    assert chave_de_ip("::ffff:200.160.2.3") == chave_de_ip("200.160.2.3") == "200.160.2.3"
    assert chave_de_ip(None) == chave_de_ip("lixo") == "desconhecido"


# ======================================================= limites nas rotas

def _cenario(con, caminho_banco, relogio, cfg, **limites):
    cfg = dataclasses.replace(cfg, limites={n: Limite(*v) for n, v in limites.items()})
    return Cenario(con, criar_app(caminho_banco, cfg, relogio=relogio), relogio)


def _limitado(r):
    return r.status_code == 429 and r.json["erro"] == "limite_de_pedidos"


ROTAS_POR_MAQUINA = ["/api/notebook/login", "/api/notebook/cadastro-pin", "/api/notebook/sessoes/retomar",
                     "/api/notebook/sessoes/1/confirmar-pin", "/api/adm/desbloqueio-maquina"]


@pytest.mark.parametrize("rota", ROTAS_POR_MAQUINA)
def test_cada_rota_de_login_tem_limite_por_maquina(con, caminho_banco, relogio, cfg, rota):
    c = _cenario(con, caminho_banco, relogio, cfg, maquina=[2, 60])
    for _ in range(2):
        assert not _limitado(c.nb("POST", rota, {}))
    r = c.nb("POST", rota, {})
    assert _limitado(r) and r.json["segundos_restantes"] == 60
    assert not _limitado(c.nb("POST", rota, {}, token=c.token_nb2))  # o outro notebook segue, no mesmo IP
    relogio.avancar(seconds=60)
    assert not _limitado(c.nb("POST", rota, {}))


def test_limite_da_maquina_nao_segura_sinal_nem_encerramento(con, caminho_banco, relogio, cfg):
    c = _cenario(con, caminho_banco, relogio, cfg, maquina=[2, 60])
    c.liberar()
    assert c.cadastrar().status_code == 201
    sessao = c.login().json["sessao_id"]
    assert _limitado(c.login())
    assert c.nb("POST", f"/api/notebook/sessoes/{sessao}/sinal").status_code == 200
    assert c.nb("POST", f"/api/notebook/sessoes/{sessao}/encerramento").status_code == 200


def test_limite_por_aluno_vale_em_qualquer_maquina_e_grafia(con, caminho_banco, relogio, cfg):
    c = _cenario(con, caminho_banco, relogio, cfg, aluno=[2, 60])
    c.login()
    c.login(email=" Bruno.Lima@ESCOLA.example ", turma="2b", token=c.token_nb2)
    assert _limitado(c.login(token=c.token_nb2))
    assert not _limitado(c.login(email="carla.rocha@escola.example"))  # outro aluno não é afetado


def test_pedido_limitado_nao_chega_nas_regras(con, caminho_banco, relogio, cfg):
    c = _cenario(con, caminho_banco, relogio, cfg, aluno=[1, 60])
    c.login(email="fora.da.lista@escola.example")
    antes = len(c.auditoria())
    assert _limitado(c.login(email="fora.da.lista@escola.example"))
    assert len(c.auditoria()) == antes


def test_turma_inteira_no_mesmo_ip_nao_se_bloqueia(con, caminho_banco, relogio, cfg):
    """40 notebooks saindo pelo mesmo IP da escola, todos no mesmo minuto."""
    from servidor import regras
    c = _cenario(con, caminho_banco, relogio, cfg)
    for i in range(40):
        token = regras.registrar_maquina(con, relogio(), SENHA_ADM, f"NB-TURMA-{i:02d}")
        for tentativa in range(3):
            assert not _limitado(c.login(email=f"aluno{i}@escola.example", token=token))


def test_login_do_painel_e_da_api_tem_limite_por_ip(con, caminho_banco, relogio, cfg):
    c = _cenario(con, caminho_banco, relogio, cfg, painel_ip=[2, 60])
    c.cliente.get("/painel/login")
    with c.cliente.session_transaction() as sessao:
        csrf = sessao["csrf"]
    corpo = {"csrf": csrf, "usuario": "ninguem", "senha": "errada"}
    assert c.cliente.post("/painel/login", data=corpo).status_code == 401
    assert c.cliente.post("/api/professor/login", json={"usuario": "x", "senha": "y"}).status_code == 401
    r = c.cliente.post("/painel/login", data={**corpo, "usuario": "prof.maria", "senha": SENHA_PROF})
    assert r.status_code == 429 and "Muitas tentativas" in r.get_data(as_text=True)
    assert _limitado(c.cliente.post("/api/professor/login", json={"usuario": "x", "senha": "y"}))
    assert c.cliente.get("/painel/login").status_code == 200  # abrir a página não conta
    relogio.avancar(seconds=60)
    assert c.cliente.post("/api/professor/login", json={"usuario": "prof.maria", "senha": SENHA_PROF}).status_code == 200


def test_token_invalido_tem_limite_por_ip_sem_afetar_os_validos(con, caminho_banco, relogio, cfg):
    c = _cenario(con, caminho_banco, relogio, cfg, token_invalido_ip=[3, 60])
    for _ in range(3):
        assert c.nb("GET", "/api/notebook/turmas", token="chute").status_code == 401
    assert _limitado(c.nb("GET", "/api/notebook/turmas", token="chute"))
    assert c.nb("GET", "/api/notebook/turmas").status_code == 200


# ====================================================== o cliente e o limite

def test_cliente_trata_o_limite_como_espera_e_nao_como_recusa(amb, monkeypatch):  # noqa: F811
    entrar(amb)
    real = amb.nucleo.servidor.pedir

    def limitado(*_a, **_k):
        raise LimiteDePedidos("Muitas tentativas.", 45)
    monkeypatch.setattr(amb.nucleo.servidor, "pedir", limitado)
    amb.avancar(seconds=60)  # gera um sinal, que não sobe
    assert len(amb.nucleo.arm) == 1 and amb.nucleo.modo == N.SESSAO  # guardado, e a sessão continua
    chamadas = []
    monkeypatch.setattr(amb.nucleo.servidor, "pedir", lambda *a, **k: chamadas.append(a) or real(*a, **k))
    amb.avancar(seconds=30)
    assert chamadas == []  # respeita o prazo do servidor
    amb.avancar(seconds=15)
    assert len(amb.nucleo.arm) == 0 and amb.sessoes()[0]["saida"] is None


def test_tela_mostra_a_espera_do_limite_e_nao_falta_de_rede(amb, monkeypatch):  # noqa: F811
    def limitado(*_a, **_k):
        raise LimiteDePedidos("Muitas tentativas.", 45)
    monkeypatch.setattr(amb.nucleo.servidor, "pedir", limitado)
    r = entrar(amb)
    assert not r.ok and r.segundos_espera == 45 and "Muitas tentativas" in r.mensagem
    assert amb.nucleo.modo == N.LOGIN


def test_limite_tambem_segura_o_desbloqueio_do_adm(amb, monkeypatch):  # noqa: F811
    def limitado(*_a, **_k):
        raise LimiteDePedidos("Muitas tentativas.", 45)
    monkeypatch.setattr(amb.nucleo.servidor, "pedir", limitado)
    for _ in range(2):
        r = amb.nucleo.desbloquear_adm(SENHA_ADM)
        assert not r.ok and r.segundos_espera == 45
        assert amb.nucleo.modo == N.LOGIN


def test_rede_do_cliente_reconhece_o_429_do_limite(amb):  # noqa: F811
    servidor = Servidor(amb.url, "token-errado", "v", timeout=3, permitir_local=True)
    with pytest.raises(LimiteDePedidos) as erro:
        for _ in range(LIMITES_PADRAO["token_invalido_ip"].pedidos + 1):
            try:
                servidor.pedir("GET", "/api/notebook/turmas")
            except LimiteDePedidos:
                raise
            except Exception:  # noqa: BLE001 — TokenRecusado até bater no limite
                pass
    assert 1 <= erro.value.segundos <= 60


# ============================================================ o que saiu

def test_modelo_de_rede_local_saiu():
    assert not (RAIZ / "instalador").exists()
    assert not (RAIZ / "servidor" / "rede_interna.py").exists()
    for arquivo in (RAIZ / "servidor").glob("*.py"):
        texto = arquivo.read_text(encoding="utf-8")
        assert "rede_interna" not in texto and "mostrar-endereco" not in texto, arquivo.name
    with pytest.raises(SystemExit):
        main(["mostrar-endereco"])
