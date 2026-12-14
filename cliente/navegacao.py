"""Histórico do navegador do notebook (14/12/2026, autorizado pelo TI).

Lê os sites abertos no Edge, no Chrome e no Firefox da conta do Windows em
uso, para o site ligá-los ao aluno logado no Bastião naquele horário. O aviso
fica fixo na tela de login.

Sem administrador: o histórico fica na pasta da própria conta. O arquivo do
navegador (SQLite) é COPIADO para uma pasta temporária e lido na cópia: o
navegador aberto segura o original, e nada aqui escreve nele.

Só endereços http/https sobem (nada de arquivos locais, file://). No disco do
notebook fica só o `navegacao.json`, com até onde cada histórico já foi
enviado (um número por navegador); nenhum site, nenhum dado de aluno.
Aba anônima não deixa histórico e o aluno pode apagar o histórico: é registro,
não vigilância à prova de tudo.
"""

import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("bastiao.navegacao")

ARQUIVO_CURSOR = "navegacao.json"
MAX_POR_LEITURA = 500
EPOCA_CHROMIUM = datetime(1601, 1, 1, tzinfo=timezone.utc)
EPOCA_UNIX = datetime(1970, 1, 1, tzinfo=timezone.utc)

# Chromium (Edge e Chrome): visit_time em microssegundos desde 1601.
SQL_CHROMIUM = """SELECT v.visit_time, u.url, u.title FROM visits v JOIN urls u ON u.id = v.url
                   WHERE v.visit_time > ? ORDER BY v.visit_time LIMIT ?"""
# Firefox: visit_date em microssegundos desde 1970.
SQL_FIREFOX = """SELECT v.visit_date, p.url, p.title FROM moz_historyvisits v JOIN moz_places p ON p.id = v.place_id
                  WHERE v.visit_date > ? ORDER BY v.visit_date LIMIT ?"""


@dataclass(frozen=True)
class Fonte:
    navegador: str  # "edge", "chrome" ou "firefox"
    caminho: Path   # o arquivo History (Chromium) ou places.sqlite (Firefox)

    @property
    def firefox(self) -> bool:
        return self.navegador == "firefox"

    def bruto_de(self, momento: datetime) -> int:
        epoca = EPOCA_UNIX if self.firefox else EPOCA_CHROMIUM
        return (momento - epoca) // timedelta(microseconds=1)

    def momento_de(self, bruto: int) -> datetime:
        epoca = EPOCA_UNIX if self.firefox else EPOCA_CHROMIUM
        return epoca + timedelta(microseconds=int(bruto))


def fontes_padrao() -> list[Fonte]:
    """Os históricos da conta do Windows em uso (todos os perfis)."""
    if sys.platform != "win32":
        return []
    fontes = []
    local, roaming = os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")
    if local:
        for navegador, pasta in (("edge", Path(local) / "Microsoft" / "Edge" / "User Data"),
                                 ("chrome", Path(local) / "Google" / "Chrome" / "User Data")):
            # Perfis: "Default", "Profile 1", "Profile 2"...
            for history in sorted(pasta.glob("*/History")):
                fontes.append(Fonte(navegador, history))
    if roaming:
        for places in sorted((Path(roaming) / "Mozilla" / "Firefox" / "Profiles").glob("*/places.sqlite")):
            fontes.append(Fonte("firefox", places))
    return fontes


def _ler_copia(fonte: Fonte, desde: int, limite: int) -> list[tuple]:
    """Copia o banco (e o diário dele, se houver) e lê a cópia."""
    with tempfile.TemporaryDirectory(prefix="bastiao-nav-") as pasta:
        destino = Path(pasta) / "historico.sqlite"
        shutil.copyfile(fonte.caminho, destino)
        for sufixo in ("-wal", "-journal"):
            extra = Path(str(fonte.caminho) + sufixo)
            if extra.exists():
                try:
                    shutil.copyfile(extra, Path(str(destino) + sufixo))
                except OSError:
                    pass  # sem o diário, lê o que já foi gravado no arquivo principal
        con = sqlite3.connect(destino)
        try:
            return con.execute(SQL_FIREFOX if fonte.firefox else SQL_CHROMIUM, (desde, limite)).fetchall()
        finally:
            con.close()


class LeitorDeNavegacao:
    """Entrega as visitas novas e lembra até onde já foram enviadas.

    `novas()` não avança nada; só `confirmar()` (depois de o site aceitar)
    avança o marcador. Se o envio falhar, as mesmas visitas vão de novo, e o
    site não grava repetidas.
    """

    def __init__(self, pasta: Path | None, fontes=fontes_padrao, relogio=lambda: datetime.now(timezone.utc)):
        self.arquivo = Path(pasta) / ARQUIVO_CURSOR if pasta is not None else None
        self._fontes = fontes
        self.relogio = relogio
        self._estado = self._carregar()
        self._mtimes: dict[str, float] = {}  # arquivo sem mudança desde a última leitura vazia: não copia de novo

    def _carregar(self) -> dict:
        estado = None
        if self.arquivo is not None:
            try:
                estado = json.loads(self.arquivo.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                estado = None
        if not isinstance(estado, dict) or not isinstance(estado.get("fontes"), dict):
            # Primeira vez: começa de agora (não manda o histórico de antes do Bastião).
            estado = {"inicio": self.relogio().isoformat(), "fontes": {}}
            self._gravar(estado)
        return estado

    def _gravar(self, estado: dict) -> None:
        if self.arquivo is None:
            return
        try:
            self.arquivo.parent.mkdir(parents=True, exist_ok=True)
            temporario = self.arquivo.with_suffix(".tmp")
            temporario.write_text(json.dumps(estado), encoding="utf-8")
            os.replace(temporario, self.arquivo)
        except OSError:
            log.warning("não consegui gravar %s", self.arquivo)

    def _desde(self, fonte: Fonte) -> int:
        marcado = self._estado["fontes"].get(str(fonte.caminho))
        if isinstance(marcado, int):
            return marcado
        try:
            inicio = datetime.fromisoformat(self._estado["inicio"])
        except (TypeError, ValueError, KeyError):
            inicio = self.relogio()
        return fonte.bruto_de(inicio)

    @staticmethod
    def _mtime(fonte: Fonte) -> float:
        total = 0.0
        for sufixo in ("", "-wal", "-journal"):
            try:
                total = max(total, os.stat(str(fonte.caminho) + sufixo).st_mtime)
            except OSError:
                pass
        return total

    def novas(self, limite: int = MAX_POR_LEITURA) -> list[dict]:
        visitas: list[dict] = []
        for fonte in self._fontes():
            if len(visitas) >= limite:
                break
            chave = str(fonte.caminho)
            mtime = self._mtime(fonte)
            if self._mtimes.get(chave) == mtime:
                continue
            try:
                linhas = _ler_copia(fonte, self._desde(fonte), limite - len(visitas))
            except (OSError, sqlite3.Error) as erro:
                log.info("histórico do %s ilegível agora (%s)", fonte.navegador, erro)
                continue
            if not linhas:
                self._mtimes[chave] = mtime
            for bruto, url, titulo in linhas:
                visita = {"_fonte": chave, "_bruto": int(bruto)}
                if isinstance(url, str) and url.lower().startswith(("http://", "https://")):
                    visita.update(navegador=fonte.navegador, url=url,
                                  titulo=titulo if isinstance(titulo, str) and titulo else None,
                                  horario=fonte.momento_de(bruto).astimezone().isoformat(timespec="seconds"))
                visitas.append(visita)  # as que não são http só avançam o marcador
        return visitas

    def confirmar(self, visitas: list[dict]) -> None:
        """O site recebeu estas visitas: avança o marcador de cada fonte."""
        mudou = False
        for v in visitas:
            atual = self._estado["fontes"].get(v["_fonte"])
            if not isinstance(atual, int) or v["_bruto"] > atual:
                self._estado["fontes"][v["_fonte"]] = v["_bruto"]
                mudou = True
        if mudou:
            self._gravar(self._estado)


def para_envio(visitas: list[dict]) -> list[dict]:
    """O que sobe ao site: só as visitas http/https, sem os campos internos."""
    return [{k: v[k] for k in ("navegador", "horario", "url", "titulo")} for v in visitas if "url" in v]
