"""Lê e confere o implantacao.conf.

Todo valor vai parar num Caddyfile, numa unidade do systemd ou numa linha de
comando: por isso cada um tem um formato fechado, e o que foge dele é recusado.
"""

import ipaddress
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

PADRAO = {
    "DOMINIO": "", "EMAIL_CERTIFICADO": "", "CERTIFICADO": "automatico", "PORTA": "8080", "USUARIO": "bastiao",
    "PASTA_PROGRAMA": "/opt/bastiao", "PASTA_DADOS": "/var/lib/bastiao",
    "ARQUIVO_SERVIDOR_JSON": "/etc/bastiao/servidor.json",
    "ARQUIVO_ANCORA": "/var/lib/bastiao/ancoras/ancoras.jsonl", "ARQUIVO_CADDY": "/etc/caddy/Caddyfile",
    "BACKUP_BANCO": "", "BACKUP_ANCORA": "", "BACKUP_HORA": "02:30", "BACKUP_CHAVE_SSH": "",
    "BACKUP_MESMO_DISCO": "nao",
}
# O serviço roda isolado destes lugares, ou eles somem ao reiniciar.
PROIBIDAS = ("/home", "/root", "/tmp", "/var/tmp", "/proc", "/sys", "/dev", "/run", "/boot", "/usr", "/bin", "/sbin",
             "/lib", "/lib64")
CAMINHO = re.compile(r"(/[A-Za-z0-9_][A-Za-z0-9._-]*)+")
REMOTO = re.compile(r"([a-z_][a-z0-9_-]*)@([A-Za-z0-9][A-Za-z0-9.-]*):(/.+)")


class ErroConf(Exception):
    pass


@dataclass(frozen=True)
class Destino:
    pasta: str
    maquina: str = ""  # "usuario@maquina"; vazio = pasta local

    def __str__(self):
        return f"{self.maquina}:{self.pasta}" if self.maquina else self.pasta


@dataclass(frozen=True)
class Conf:
    dominio: str
    email_certificado: str
    certificado: str
    porta: int
    usuario: str
    pasta_programa: str
    pasta_dados: str
    arquivo_servidor_json: str
    arquivo_ancora: str
    arquivo_caddy: str
    backup_banco: Destino | None
    backup_ancora: Destino | None
    backup_hora: str
    backup_chave_ssh: str
    backup_mesmo_disco: bool

    @property
    def banco(self) -> str:
        return f"{self.pasta_dados}/bastiao.sqlite3"

    @property
    def tem_backup(self) -> bool:
        return self.backup_banco is not None

    def destinos(self) -> list[Destino]:
        return [d for d in (self.backup_banco, self.backup_ancora) if d]

    def tem_remoto(self) -> bool:
        return any(d.maquina for d in self.destinos())


def ler_texto(texto: str) -> Conf:
    valores, vistas = dict(PADRAO), set()
    for numero, linha in enumerate(texto.splitlines(), 1):
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        chave, igual, valor = (parte.strip() for parte in linha.partition("="))
        if not igual or chave not in PADRAO:
            raise ErroConf(f"linha {numero}: chave desconhecida: {chave!r}")
        if chave in vistas:
            raise ErroConf(f"linha {numero}: {chave} repetida")
        vistas.add(chave)
        valores[chave] = valor
    return _conferir(valores)


def ler(caminho: str | Path) -> Conf:
    try:
        return ler_texto(Path(caminho).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as erro:
        raise ErroConf(f"não consegui ler {caminho}: {erro}") from erro


def dentro(caminho: str, pasta: str) -> bool:
    return PurePosixPath(caminho).is_relative_to(pasta)


def _caminho(v: dict, chave: str, minimo: int = 2) -> str:
    valor = v[chave]
    if not CAMINHO.fullmatch(valor):
        raise ErroConf(f"{chave} precisa ser um caminho absoluto simples (está {valor!r})")
    if len(PurePosixPath(valor).parts) - 1 < minimo:
        raise ErroConf(f"{chave} é curto demais: {valor!r}")
    return valor


def _destino(v: dict, chave: str) -> Destino | None:
    valor = v[chave]
    if not valor:
        return None
    remoto = REMOTO.fullmatch(valor)
    maquina, pasta = (f"{remoto[1]}@{remoto[2]}", remoto[3]) if remoto else ("", valor)
    if not CAMINHO.fullmatch(pasta):
        raise ErroConf(f"{chave}: use /pasta ou usuario@maquina:/pasta (está {valor!r})")
    return Destino(pasta, maquina)


def _conferir(v: dict) -> Conf:
    dominio = v["DOMINIO"].lower()
    if not dominio:
        raise ErroConf("preencha o DOMINIO")
    try:
        ipaddress.ip_address(dominio)
        raise ErroConf("DOMINIO precisa ser um nome, não um IP")
    except ValueError:
        pass
    if len(dominio) > 253 or not re.fullmatch(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]", dominio):
        raise ErroConf(f"DOMINIO inválido: {dominio!r} (só o nome, sem https://, porta ou barra)")
    if v["CERTIFICADO"] not in ("automatico", "interno"):
        raise ErroConf("CERTIFICADO: use automatico ou interno")
    if v["CERTIFICADO"] == "automatico" and dominio.endswith((".example", ".exemplo", ".test", ".invalid", ".localhost")):
        raise ErroConf(f"DOMINIO {dominio!r} é de exemplo: ponha o real (ou CERTIFICADO=interno, para teste)")
    if v["EMAIL_CERTIFICADO"] and not re.fullmatch(r"[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+",
                                                   v["EMAIL_CERTIFICADO"]):
        raise ErroConf("EMAIL_CERTIFICADO inválido")
    if not re.fullmatch(r"\d{4,5}", v["PORTA"]) or not 1024 <= int(v["PORTA"]) <= 65535 or v["PORTA"] == "2019":
        raise ErroConf("PORTA: use de 1024 a 65535 (menos a 2019, do Caddy)")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", v["USUARIO"]) or v["USUARIO"] in ("root", "caddy", "nobody"):
        raise ErroConf(f"USUARIO inválido: {v['USUARIO']!r}")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v["BACKUP_HORA"]):
        raise ErroConf("BACKUP_HORA: use HH:MM")
    if v["BACKUP_MESMO_DISCO"] not in ("sim", "nao"):
        raise ErroConf("BACKUP_MESMO_DISCO: use sim ou nao")

    programa, dados = _caminho(v, "PASTA_PROGRAMA"), _caminho(v, "PASTA_DADOS")
    ancora, json_ = _caminho(v, "ARQUIVO_ANCORA"), _caminho(v, "ARQUIVO_SERVIDOR_JSON")
    caddy = _caminho(v, "ARQUIVO_CADDY")
    for chave, pasta in (("PASTA_PROGRAMA", programa), ("PASTA_DADOS", dados)):
        if any(dentro(pasta, p) for p in PROIBIDAS + ("/etc",)):
            raise ErroConf(f"{chave} não pode ficar em {pasta}")
    for chave, arquivo in (("ARQUIVO_ANCORA", ancora), ("ARQUIVO_SERVIDOR_JSON", json_)):
        if any(dentro(arquivo, p) for p in PROIBIDAS):
            raise ErroConf(f"{chave} não pode ficar em {arquivo}")
        if dentro(arquivo, programa):
            raise ErroConf(f"{chave} não pode ficar dentro de PASTA_PROGRAMA: ela é trocada a cada atualização")
    if dentro(programa, dados) or dentro(dados, programa):
        raise ErroConf("PASTA_PROGRAMA e PASTA_DADOS não podem ficar uma dentro da outra")
    if dentro(json_, dados):
        raise ErroConf("ARQUIVO_SERVIDOR_JSON precisa ficar fora de PASTA_DADOS: pepper e banco, separados")
    if dentro(ancora, "/etc"):
        raise ErroConf("ARQUIVO_ANCORA não pode ficar em /etc")

    banco, copia_ancora = _destino(v, "BACKUP_BANCO"), _destino(v, "BACKUP_ANCORA")
    if (banco is None) != (copia_ancora is None):
        raise ErroConf("preencha BACKUP_BANCO e BACKUP_ANCORA, ou deixe os dois vazios")
    if banco:
        if banco.maquina == copia_ancora.maquina and (dentro(banco.pasta, copia_ancora.pasta)
                                                      or dentro(copia_ancora.pasta, banco.pasta)):
            raise ErroConf("BACKUP_BANCO e BACKUP_ANCORA precisam ser destinos diferentes, um fora do outro")
        for destino in (banco, copia_ancora):
            if destino.maquina:
                continue
            if any(dentro(destino.pasta, p) for p in ("/home", "/root", "/tmp", "/var/tmp", "/etc", programa, dados)):
                raise ErroConf(f"destino de backup não pode ficar em {destino.pasta}")
            if dentro(json_, destino.pasta):
                raise ErroConf("o servidor.json não pode ficar no destino do backup")
    chave = v["BACKUP_CHAVE_SSH"]
    if chave:
        _caminho(v, "BACKUP_CHAVE_SSH")
        if dentro(chave, "/home") or dentro(chave, "/root"):
            raise ErroConf("BACKUP_CHAVE_SSH não pode ficar em /home nem em /root: o serviço não os enxerga")
    return Conf(dominio, v["EMAIL_CERTIFICADO"], v["CERTIFICADO"], int(v["PORTA"]), v["USUARIO"], programa, dados,
                json_, ancora, caddy, banco, copia_ancora, v["BACKUP_HORA"], chave, v["BACKUP_MESMO_DISCO"] == "sim")
