"""Preenche os modelos (pasta textos/) com os valores do implantacao.conf."""

from pathlib import Path, PurePosixPath

from .conf import Conf

PASTA = Path(__file__).resolve().parent / "textos"
SYSTEMD = "/etc/systemd/system"
MARCA = 'Gerado por "implantar"'


def _preencher(nome: str, valores: dict) -> str:
    texto = (PASTA / nome).read_text(encoding="utf-8")
    for chave, valor in valores.items():
        texto = texto.replace(f"@{chave}@", valor)
    return texto


def caddyfile(conf: Conf) -> str:
    texto = _preencher("Caddyfile", {
        "GLOBAL": f"{{\n\temail {conf.email_certificado}\n}}\n\n" if conf.email_certificado else "",
        "TLS": "tls internal" if conf.certificado == "interno" else "# certificado público, obtido e renovado sozinho",
        "DOMINIO": conf.dominio, "PORTA": str(conf.porta)})
    return texto


def gerar(conf: Conf, arquivo_conf: str) -> dict[str, tuple[str, int]]:
    """{caminho de destino: (conteúdo, permissões)} de tudo o que é gerado."""
    locais = [d.pasta for d in conf.destinos() if not d.maquina]
    valores = {
        "USUARIO": conf.usuario, "PASTA_PROGRAMA": conf.pasta_programa, "PASTA_DADOS": conf.pasta_dados,
        "ARQUIVO_SERVIDOR_JSON": conf.arquivo_servidor_json, "BANCO": conf.banco, "PORTA": str(conf.porta),
        "CONF": str(arquivo_conf), "PASTA_ANCORA": str(PurePosixPath(conf.arquivo_ancora).parent),
        "BACKUP_HORA": conf.backup_hora,
        # o "-" deixa o serviço começar mesmo sem a pasta: quem explica a falta é o backup
        "DESTINOS_LOCAIS": "".join(f" -{p}" for p in locais),
        "MONTAGENS": "".join(f"RequiresMountsFor={p}\n" for p in locais),
    }
    arquivos = {
        conf.arquivo_caddy: (caddyfile(conf), 0o644),
        f"{SYSTEMD}/bastiao.service": (_preencher("bastiao.service", valores), 0o644),
        f"{conf.pasta_programa}/bastiao": (_preencher("bastiao", valores), 0o755),
    }
    if conf.tem_backup:
        arquivos[f"{SYSTEMD}/bastiao-backup.service"] = (_preencher("bastiao-backup.service", valores), 0o644)
        arquivos[f"{SYSTEMD}/bastiao-backup.timer"] = (_preencher("bastiao-backup.timer", valores), 0o644)
    return arquivos
