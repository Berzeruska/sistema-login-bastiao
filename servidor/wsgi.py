"""Entrada WSGI, para hospedagens que rodam o programa sem o waitress.

No PythonAnywhere quem atende é o servidor deles (uWSGI), atrás do proxy
HTTPS deles. Aqui fazemos o mesmo que o waitress faz no VPS
(`cli.opcoes_do_waitress`): só o proxy confiável pode dizer "o pedido chegou
por https" e "o IP de origem é este"; de qualquer outro, os cabeçalhos
X-Forwarded-* são apagados antes de chegar ao programa.

O arquivo WSGI da hospedagem só precisa de:

    import os, sys
    sys.path.insert(0, "/home/USUARIO/sistema-login-bastiao")
    os.environ["BASTIAO_CONFIG"] = "/home/USUARIO/bastiao/config/servidor.json"
    os.environ["BASTIAO_BANCO"] = "/home/USUARIO/bastiao/dados/bastiao.sqlite3"
    from servidor.wsgi import application

Um processo só (o limite de tentativas fica na memória dele): no
PythonAnywhere, um "web worker".
"""

import os
import sys

from .configuracao import CAMINHO_PADRAO, Configuracao, carregar_configuracao

# Cabeçalhos de proxy: os que usamos e os que nunca devem chegar ao programa
# vindos de fora (alguém poderia tentar se passar pelo proxy com eles).
CABECALHOS_DE_PROXY = ("HTTP_X_FORWARDED_FOR", "HTTP_X_FORWARDED_PROTO", "HTTP_X_FORWARDED_HOST",
                       "HTTP_X_FORWARDED_PORT", "HTTP_FORWARDED", "HTTP_X_REAL_IP")


def _valor_do_proxy(texto: str, proxies: int) -> str:
    """O valor que o último proxy confiável escreveu numa lista "a, b, c".

    O proxy acrescenta à direita o que ele viu; o que está à esquerda pode ter
    sido inventado pelo cliente. Com N proxies em sequência, vale o N-ésimo da
    direita (mesma regra do waitress, `trusted_proxy_count`).
    """
    valores = [v.strip() for v in texto.split(",") if v.strip()]
    if not valores:
        return ""
    return valores[-proxies] if len(valores) >= proxies else valores[0]


class ProxyConfiavel:
    """Ajusta esquema (https) e IP de origem a partir do proxy confiável."""

    def __init__(self, app, cfg: Configuracao, saida=None):
        if cfg.modo_local:
            raise ValueError("modo_local é só para 127.0.0.1: não sobe pela entrada WSGI de hospedagem.")
        self.app = app
        self.cfg = cfg
        self.saida = saida if saida is not None else sys.stderr
        self._avisou = False

    def __call__(self, environ, start_response):
        confiavel = self.cfg.proxy_confiavel == "*" or environ.get("REMOTE_ADDR") == self.cfg.proxy_confiavel
        proto = environ.get("HTTP_X_FORWARDED_PROTO", "")
        ip = environ.get("HTTP_X_FORWARDED_FOR", "")
        presentes = sorted(n[5:] for n in CABECALHOS_DE_PROXY if n in environ)
        # O que o próprio servidor WSGI (uWSGI) diz do esquema. Vem do proxy da
        # hospedagem pelo protocolo interno dele, não de cabeçalho do cliente.
        do_servidor = ("https" if str(environ.get("HTTPS", "")).lower() in ("on", "1")
                       else str(environ.get("wsgi.url_scheme", "http")).lower())
        for nome in CABECALHOS_DE_PROXY:
            environ.pop(nome, None)
        if confiavel:
            if proto:
                esquema, fonte = _valor_do_proxy(proto, self.cfg.proxies).lower(), "X-Forwarded-Proto"
            else:
                # O PythonAnywhere não manda X-Forwarded-Proto: ele avisa o
                # https ao uWSGI, que já põe no environ. Se nem ele disser
                # https, fica http e o programa recusa (403), nunca supõe.
                esquema, fonte = do_servidor, "servidor WSGI"
            environ["wsgi.url_scheme"] = "https" if esquema == "https" else "http"
            if esquema == "https":
                environ["HTTPS"] = "on"
            origem = _valor_do_proxy(ip, self.cfg.proxies)
            if origem:
                environ["REMOTE_ADDR"] = origem
        else:
            fonte = "proxy não confiável"
            environ["wsgi.url_scheme"] = "http"
            environ.pop("HTTPS", None)
        if not self._avisou:
            # Uma linha no log de erros da hospedagem, no 1º pedido: serve para
            # conferir se o IP visto é o de quem acessou (e não o do proxy).
            self._avisou = True
            print(f"Bastião: 1º pedido. Esquema {environ['wsgi.url_scheme']}, IP de origem "
                  f"{environ.get('REMOTE_ADDR')}, proxy confiável: {'sim' if confiavel else 'não'}. "
                  f"Esquema veio de: {fonte} (servidor WSGI disse {do_servidor}). "
                  f"Cabeçalhos de proxy recebidos: {', '.join(presentes) or 'nenhum'}.",
                  file=self.saida, flush=True)
        return self.app(environ, start_response)


def criar_aplicacao(caminho_banco: str | None = None, caminho_config: str | None = None):
    from .api import criar_app
    from .cli import BANCO_PADRAO
    cfg = carregar_configuracao(caminho_config or os.environ.get("BASTIAO_CONFIG", CAMINHO_PADRAO))
    banco = caminho_banco or os.environ.get("BASTIAO_BANCO", BANCO_PADRAO)
    if not os.path.isabs(banco):
        # Na hospedagem a pasta de trabalho do processo não é a do programa.
        raise ValueError(f"BASTIAO_BANCO precisa ser um caminho absoluto (está {banco!r}).")
    os.makedirs(os.path.dirname(banco), exist_ok=True)
    app = criar_app(banco, cfg)
    app.wsgi_app = ProxyConfiavel(app.wsgi_app, cfg)
    return app


def __getattr__(nome):
    # `from servidor.wsgi import application` monta o app só nessa hora
    # (importar o módulo, nos testes, não lê configuração nenhuma).
    if nome == "application":
        app = criar_aplicacao()
        globals()["application"] = app
        return app
    raise AttributeError(nome)
