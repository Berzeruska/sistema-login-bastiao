"""Entrada WSGI (PythonAnywhere): a mesma confiança no proxy que o waitress dá no VPS."""

import dataclasses
import io
import json

import pytest

from servidor import wsgi
from servidor.api import criar_app
from servidor.configuracao import gerar_configuracao


def _app(caminho_banco, cfg, relogio, **mudancas):
    cfg = dataclasses.replace(cfg, modo_local=False, **mudancas)
    app = criar_app(caminho_banco, cfg, relogio=relogio)
    vistos = []
    original = app.wsgi_app

    def espiao(environ, start_response):
        vistos.append((environ["wsgi.url_scheme"], environ["REMOTE_ADDR"],
                       sorted(k for k in environ if k in wsgi.CABECALHOS_DE_PROXY)))
        return original(environ, start_response)
    app.wsgi_app = wsgi.ProxyConfiavel(espiao, cfg, saida=io.StringIO())
    return app, vistos


def _pedir(app, remoto="10.0.0.5", **cabecalhos):
    cliente = app.test_client()
    return cliente.get("/painel/login", headers=cabecalhos, environ_base={"REMOTE_ADDR": remoto}).status_code


def test_proxy_da_hospedagem_diz_https_e_o_ip_de_quem_acessou(caminho_banco, cfg, relogio):
    app, vistos = _app(caminho_banco, cfg, relogio, proxy_confiavel="*")
    status = _pedir(app, **{"X-Forwarded-Proto": "https", "X-Forwarded-For": "8.8.8.8, 200.160.2.3",
                           "X-Real-IP": "1.1.1.1"})
    assert status == 200
    # o IP que o proxy viu (à direita), não o "8.8.8.8" inventado; nenhum cabeçalho de proxy chega ao programa
    assert vistos == [("https", "200.160.2.3", [])]


def test_dois_proxies_em_sequencia(caminho_banco, cfg, relogio):
    app, vistos = _app(caminho_banco, cfg, relogio, proxy_confiavel="*", proxies=2)
    assert _pedir(app, **{"X-Forwarded-Proto": "https", "X-Forwarded-For": "8.8.8.8, 200.160.2.3, 10.1.1.1"}) == 200
    assert vistos[0][1] == "200.160.2.3"


@pytest.mark.parametrize("cabecalhos", [{}, {"X-Forwarded-Proto": "http"}, {"X-Forwarded-Proto": "ftp"}])
def test_sem_https_do_proxy_e_recusado(caminho_banco, cfg, relogio, cabecalhos):
    app, _ = _app(caminho_banco, cfg, relogio, proxy_confiavel="*")
    assert _pedir(app, **cabecalhos) == 403


def test_quem_nao_e_o_proxy_nao_finge_https_nem_outro_ip(caminho_banco, cfg, relogio):
    app, vistos = _app(caminho_banco, cfg, relogio, proxy_confiavel="10.9.9.9")
    assert _pedir(app, remoto="10.0.0.5", **{"X-Forwarded-Proto": "https", "X-Forwarded-For": "200.160.2.3"}) == 403
    assert vistos == [("http", "10.0.0.5", [])]
    assert _pedir(app, remoto="10.9.9.9", **{"X-Forwarded-Proto": "https", "X-Forwarded-For": "200.160.2.3"}) == 200
    assert vistos[1][:2] == ("https", "200.160.2.3")


def test_https_ativa_o_hsts(caminho_banco, cfg, relogio):
    app, _ = _app(caminho_banco, cfg, relogio, proxy_confiavel="*")
    resposta = app.test_client().get("/painel/login", headers={"X-Forwarded-Proto": "https"})
    assert "Strict-Transport-Security" in resposta.headers


def test_modo_local_nunca_sobe_pela_entrada_de_hospedagem(cfg):
    with pytest.raises(ValueError, match="modo_local"):
        wsgi.ProxyConfiavel(lambda e, s: [], cfg)


def test_avisa_no_log_o_primeiro_pedido_uma_vez(caminho_banco, cfg, relogio):
    cfg = dataclasses.replace(cfg, modo_local=False, proxy_confiavel="*")
    saida = io.StringIO()
    app = criar_app(caminho_banco, cfg, relogio=relogio)
    app.wsgi_app = wsgi.ProxyConfiavel(app.wsgi_app, cfg, saida=saida)
    for _ in range(2):
        _pedir(app, **{"X-Forwarded-Proto": "https", "X-Forwarded-For": "200.160.2.3"})
    assert saida.getvalue().count("1º pedido") == 1 and "200.160.2.3" in saida.getvalue()


def test_application_le_config_e_banco_do_ambiente(tmp_path, monkeypatch):
    caminho_cfg = tmp_path / "config" / "servidor.json"
    gerar_configuracao(caminho_cfg, iteracoes_pin=20_000, arquivo_ancora=tmp_path / "ancoras.jsonl",
                       proxy_confiavel="*")
    banco = tmp_path / "dados" / "bastiao.sqlite3"
    monkeypatch.setenv("BASTIAO_CONFIG", str(caminho_cfg))
    monkeypatch.setenv("BASTIAO_BANCO", str(banco))
    monkeypatch.delitem(wsgi.__dict__, "application", raising=False)
    try:
        app = wsgi.application
        assert banco.exists() and isinstance(app.wsgi_app, wsgi.ProxyConfiavel)
        assert json.loads(caminho_cfg.read_text())["proxy_confiavel"] == "*"
    finally:
        wsgi.__dict__.pop("application", None)


def test_banco_relativo_e_recusado(tmp_path, monkeypatch):
    caminho_cfg = tmp_path / "servidor.json"
    gerar_configuracao(caminho_cfg, iteracoes_pin=20_000, arquivo_ancora=tmp_path / "a.jsonl", proxy_confiavel="*")
    with pytest.raises(ValueError, match="absoluto"):
        wsgi.criar_aplicacao("dados/bastiao.sqlite3", str(caminho_cfg))


def test_sem_x_forwarded_proto_vale_o_https_do_servidor_wsgi(caminho_banco, cfg, relogio):
    # PythonAnywhere: o proxy não manda X-Forwarded-Proto; o uWSGI já põe https no environ.
    app, vistos = _app(caminho_banco, cfg, relogio, proxy_confiavel="*")
    cliente = app.test_client()
    resposta = cliente.get("/painel/login", base_url="https://bastiao.exemplo",
                           headers={"X-Forwarded-For": "200.160.2.3"})
    assert resposta.status_code == 200
    assert vistos == [("https", "200.160.2.3", [])]


def test_x_forwarded_proto_http_vence_o_servidor(caminho_banco, cfg, relogio):
    app, _ = _app(caminho_banco, cfg, relogio, proxy_confiavel="*")
    resposta = app.test_client().get("/painel/login", base_url="https://bastiao.exemplo",
                                     headers={"X-Forwarded-Proto": "http"})
    assert resposta.status_code == 403


def test_proxy_nao_confiavel_nunca_herda_https_do_servidor(caminho_banco, cfg, relogio):
    app, _ = _app(caminho_banco, cfg, relogio, proxy_confiavel="10.9.9.9")
    resposta = app.test_client().get("/painel/login", base_url="https://bastiao.exemplo",
                                     environ_base={"REMOTE_ADDR": "10.0.0.5"})
    assert resposta.status_code == 403
