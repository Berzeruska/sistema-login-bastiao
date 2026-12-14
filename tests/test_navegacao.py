"""Histórico do navegador ligado ao aluno (14/12/2026, autorizado pelo TI).

O notebook lê os sites do Edge/Chrome/Firefox da conta do Windows, manda ao
site, e o site liga cada visita à sessão aberta naquela máquina naquele
horário: aluno, e-mail, turma, notebook e hora. Só dados fictícios."""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from cliente import navegacao as NV
from servidor import cadeia, regras
from servidor.banco import VERSAO_ESQUEMA, conectar
from tests.conftest import SENHA_ADM
from tests.test_cliente import amb, entrar  # noqa: F401 (fixture)
from tests.test_painel import Navegador, adm, app, nav, prof  # noqa: F401 (fixtures)

RAIZ = Path(__file__).resolve().parent.parent


# ------------------------------------------------- históricos falsos

def historico_chromium(caminho: Path, visitas: list[tuple[datetime, str, str | None]]) -> NV.Fonte:
    fonte = NV.Fonte("edge", caminho)
    con = sqlite3.connect(caminho)
    con.execute("CREATE TABLE IF NOT EXISTS urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER)")
    for momento, url, titulo in visitas:
        url_id = con.execute("INSERT INTO urls (url, title) VALUES (?, ?)", (url, titulo)).lastrowid
        con.execute("INSERT INTO visits (url, visit_time) VALUES (?, ?)", (url_id, fonte.bruto_de(momento)))
    con.commit()
    con.close()
    return fonte


def historico_firefox(caminho: Path, visitas) -> NV.Fonte:
    fonte = NV.Fonte("firefox", caminho)
    con = sqlite3.connect(caminho)
    con.execute("CREATE TABLE IF NOT EXISTS moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS moz_historyvisits (id INTEGER PRIMARY KEY, place_id INTEGER, "
                "visit_date INTEGER)")
    for momento, url, titulo in visitas:
        lugar = con.execute("INSERT INTO moz_places (url, title) VALUES (?, ?)", (url, titulo)).lastrowid
        con.execute("INSERT INTO moz_historyvisits (place_id, visit_date) VALUES (?, ?)",
                    (lugar, fonte.bruto_de(momento)))
    con.commit()
    con.close()
    return fonte


T0 = datetime(2026, 12, 14, 13, 0, tzinfo=timezone.utc)


# ============================================================ leitor

def test_leitor_comeca_de_agora_e_le_edge_e_firefox(tmp_path):
    edge = historico_chromium(tmp_path / "History", [
        (T0 - timedelta(hours=1), "https://antes.example/", "Antes do Bastião"),
        (T0 + timedelta(minutes=1), "https://www.exemplo.edu/aula", "Aula"),
        (T0 + timedelta(minutes=2), "file:///C:/Users/aluno/trabalho.docx", None),
    ])
    firefox = historico_firefox(tmp_path / "places.sqlite", [(T0 + timedelta(minutes=3), "http://site.example/", "")])
    leitor = NV.LeitorDeNavegacao(tmp_path / "Bastiao", fontes=lambda: [edge, firefox], relogio=lambda: T0)
    visitas = leitor.novas()
    enviadas = NV.para_envio(visitas)
    assert [v["url"] for v in enviadas] == ["https://www.exemplo.edu/aula", "http://site.example/"]
    assert enviadas[0]["navegador"] == "edge" and enviadas[0]["titulo"] == "Aula"
    assert datetime.fromisoformat(enviadas[0]["horario"]) == T0 + timedelta(minutes=1)
    assert enviadas[1]["navegador"] == "firefox" and enviadas[1]["titulo"] is None
    assert "file:" not in str(enviadas)  # arquivo local nunca sobe


def test_marcador_so_avanca_depois_de_confirmar_e_fica_no_disco(tmp_path):
    edge = historico_chromium(tmp_path / "History", [(T0 + timedelta(minutes=1), "https://a.example/", "A")])
    pasta = tmp_path / "Bastiao"
    leitor = NV.LeitorDeNavegacao(pasta, fontes=lambda: [edge], relogio=lambda: T0)
    assert len(leitor.novas()) == 1
    assert len(leitor.novas()) == 1  # sem confirmar, vem de novo
    leitor.confirmar(leitor.novas())
    assert leitor.novas() == []
    # Programa reaberto: continua de onde parou.
    historico_chromium(tmp_path / "History", [(T0 + timedelta(minutes=5), "https://b.example/", "B")])
    reaberto = NV.LeitorDeNavegacao(pasta, fontes=lambda: [edge], relogio=lambda: T0 + timedelta(hours=1))
    assert [v["url"] for v in NV.para_envio(reaberto.novas())] == ["https://b.example/"]
    # No disco do notebook, só os marcadores: nenhum site.
    guardado = (pasta / NV.ARQUIVO_CURSOR).read_text()
    assert "example" not in guardado


def test_historico_ilegivel_nao_quebra(tmp_path):
    (tmp_path / "History").write_bytes(b"isto nao e sqlite")
    leitor = NV.LeitorDeNavegacao(None, fontes=lambda: [NV.Fonte("chrome", tmp_path / "History"),
                                                        NV.Fonte("edge", tmp_path / "nao-existe")])
    assert leitor.novas() == []


def test_fora_do_windows_nao_procura_historico():
    assert NV.fontes_padrao() == []


# ============================================ site: aluno x turma x hora

def _ligar_leitor(amb, tmp_path, visitas):
    fonte = historico_chromium(tmp_path / "History", visitas)
    amb.nucleo.navegacao = NV.LeitorDeNavegacao(tmp_path / "Bastiao", fontes=lambda: [fonte],
                                                relogio=lambda: amb.relogio() - timedelta(hours=1))
    return fonte


def _navegacao(amb):
    return amb.con.execute("SELECT * FROM navegacao ORDER BY id").fetchall()


def test_cada_site_fica_com_aluno_turma_maquina_e_hora(amb, tmp_path):  # noqa: F811
    antes = amb.relogio() - timedelta(minutes=10)
    entrar(amb)
    durante = amb.relogio() + timedelta(seconds=30)
    _ligar_leitor(amb, tmp_path, [(antes, "https://sem-login.example/", "Sem login"),
                                  (durante, "https://www.exemplo.edu/prova", "Prova")])
    amb.avancar(seconds=61)
    linhas = {l["url"]: l for l in _navegacao(amb)}
    com = linhas["https://www.exemplo.edu/prova"]
    assert (com["email"], com["turma"], com["titulo"], com["navegador"]) == (
        "bruno.lima@escola.example", "2º B", "Prova", "edge")
    assert com["sessao_id"] == amb.sessoes()[-1]["id"] and com["aluno_id"] is not None
    maquina = amb.con.execute("SELECT nome FROM maquinas WHERE id = ?", (com["maquina_id"],)).fetchone()
    assert maquina["nome"] == "NB-ESC-01"
    assert datetime.fromisoformat(com["horario"]) == durante.replace(microsecond=0)
    sem = linhas["https://sem-login.example/"]
    assert sem["sessao_id"] is None and sem["email"] is None  # navegador usado sem login no Bastião
    assert cadeia.verificar_tabela(amb.con, "navegacao") == []


def test_reenvio_nao_duplica(amb, tmp_path):  # noqa: F811
    entrar(amb)
    _ligar_leitor(amb, tmp_path, [(amb.relogio() + timedelta(seconds=5), "https://a.example/", "A")])
    amb.avancar(seconds=61)
    maquina = amb.con.execute("SELECT * FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()
    hora = _navegacao(amb)[0]["hora_notebook"]
    visita = {"navegador": "edge", "horario": hora, "url": "https://a.example/", "titulo": "A"}
    assert regras.registrar_navegacao(amb.con, amb.relogio(), maquina, [visita], hora) == 0
    assert len(_navegacao(amb)) == 1


def test_sem_internet_espera_e_manda_depois(amb, tmp_path):  # noqa: F811
    entrar(amb)
    _ligar_leitor(amb, tmp_path, [(amb.relogio() + timedelta(seconds=5), "https://a.example/", "A")])
    amb.cair_rede()
    amb.avancar(seconds=61)
    assert _navegacao(amb) == []
    amb.voltar_rede()
    for _ in range(3):
        amb.avancar(seconds=61)
    assert len(_navegacao(amb)) == 1


@pytest.mark.parametrize("visita", [
    {"navegador": "edge", "horario": "2026-12-14T10:00:00-03:00", "url": "file:///C:/x.txt"},
    {"navegador": "opera", "horario": "2026-12-14T10:00:00-03:00", "url": "https://a.example/"},
    {"navegador": "edge", "url": "https://a.example/"},
    {"navegador": "edge", "horario": "2026-12-14T10:00:00", "url": "https://a.example/"},
])
def test_site_recusa_visita_invalida(amb, visita):  # noqa: F811
    maquina = amb.con.execute("SELECT * FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()
    with pytest.raises(regras.ErroRegra):
        regras.registrar_navegacao(amb.con, amb.relogio(), maquina, [visita], "2026-12-14T10:00:00-03:00")


def test_banco_da_versao_8_ganha_a_tabela_sem_perder_nada(tmp_path):
    assert VERSAO_ESQUEMA == 9
    caminho = tmp_path / "v8.sqlite3"
    con = conectar(caminho)
    regras.criar_adm(con, datetime(2026, 12, 1, tzinfo=timezone.utc), SENHA_ADM)
    con.execute("DROP TABLE navegacao")
    con.execute("PRAGMA user_version = 8")
    con.close()
    con = conectar(caminho)
    assert con.execute("PRAGMA user_version").fetchone()[0] == 9
    assert con.execute("SELECT count(*) FROM navegacao").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM adm").fetchone()[0] == 1
    con.close()


# ============================================================ painel

@pytest.fixture
def visitas_no_banco(con, relogio):
    regras.registrar_maquina(con, relogio(), SENHA_ADM, "NB-ESC-05", "05")
    maquina = con.execute("SELECT * FROM maquinas WHERE nome = 'NB-ESC-05'").fetchone()
    hora = relogio().astimezone().isoformat()
    regras.registrar_navegacao(con, relogio(), maquina, [
        {"navegador": "chrome", "horario": hora, "url": "https://jogos.example/fase-1", "titulo": "Jogo Fictício"},
    ], hora)
    return maquina


def test_adm_e_professor_veem_a_navegacao(adm, visitas_no_banco):  # noqa: F811
    texto = adm.texto("/painel/navegacao")
    assert "https://jogos.example/fase-1" in texto and "Jogo Fictício" in texto
    assert "sem login no Bastião" in texto and "NB-ESC-05" in texto
    assert "Navegação" in adm.texto("/painel/sessoes")
    assert "Jogo" in adm.texto("/painel/navegacao?site=jogos")
    assert "Jogo" not in adm.texto("/painel/navegacao?site=outra-coisa")


def test_professor_ve_e_operador_nao(prof, app, con, relogio, visitas_no_banco):  # noqa: F811
    assert "Jogo Fictício" in prof.texto("/painel/navegacao")
    regras.criar_professor(con, relogio(), SENHA_ADM, "op.lia", "Lia", "senha-operador-1", papel="operador")
    oid = con.execute("SELECT id FROM professores WHERE usuario = 'op.lia'").fetchone()["id"]
    regras.trocar_senha_professor(con, relogio(), oid, "senha-operador-1", "senha-operador-2")
    operador = Navegador(app)
    operador.entrar("op.lia", "senha-operador-2")
    assert operador.cliente.get("/painel/navegacao").status_code == 403
    assert "Navegação" not in operador.texto("/painel/sessoes")


# ========================================================= aviso e docs

def test_aviso_fixo_na_tela_de_login():
    tela = (RAIZ / "cliente" / "tela.py").read_text(encoding="utf-8")
    assert "os sites abertos no navegador" in tela and "AVISO_DE_REGISTRO, cor=DESTAQUE" in tela


def test_documentos_dizem_que_o_historico_e_registrado():
    espec = (RAIZ / "docs" / "ESPECIFICACAO.md").read_text(encoding="utf-8")
    assert "| Histórico de navegação ligado ao login" in espec
    assert "Registro de sites ou histórico de navegação" not in espec
    assert "navegação" in (RAIZ / "CLAUDE.md").read_text(encoding="utf-8")
