"""Arquitetura online, etapa 7: o programa (pasta, em .zip), o workflow e o download pelo painel.

Nenhum teste abre janela. O .exe em si só é gerado e provado no GitHub Actions."""

import ast
import hashlib
import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from cliente import VERSAO, integridade as I, vigia as V
from cliente.rede import Servidor
from empacotar import medir_reabertura as medir, zipar
from servidor import cadeia, pacote as P, regras
from servidor.cli import main
from servidor.regras import ErroRegra
from tests.conftest import SENHA_ADM, SENHA_PROF
from tests.test_online_etapa3 import oper, operador_id  # noqa: F401 (fixtures)
from tests.test_painel import Navegador, adm, app, auditoria, nav, prof  # noqa: F401 (fixtures)

RAIZ = Path(__file__).resolve().parent.parent
PROGRAMA = {"Bastiao.exe": b"MZ" + bytes(range(256)) * 50, "_internal/python312.dll": b"MZdll",
            "_internal/_tcl_data/init.tcl": b"# tcl"}
OUTRO = {**PROGRAMA, "Bastiao.exe": b"MZ outra versao"}


def _zip(arquivos, pasta="Bastiao/"):
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as pacote:
        for nome, conteudo in arquivos.items():
            pacote.writestr(pasta + nome, conteudo)
    return saida.getvalue()


ZIP, OUTRO_ZIP = _zip(PROGRAMA), _zip(OUTRO)
WORKFLOW = (RAIZ / ".github" / "workflows" / "exe.yml").read_text(encoding="utf-8")
WORKFLOWS = {a.name: a.read_text(encoding="utf-8") for a in (RAIZ / ".github" / "workflows").glob("*.yml")}
SPEC = (RAIZ / "empacotar" / "Bastiao.spec").read_text(encoding="utf-8")


@pytest.fixture
def pacote(tmp_path):
    arquivo = tmp_path / "baixado" / "Bastiao.zip"
    arquivo.parent.mkdir()
    arquivo.write_bytes(ZIP)
    return arquivo


@pytest.fixture
def instalado(tmp_path):
    """O que fica no notebook depois de extrair o .zip."""
    with zipfile.ZipFile(io.BytesIO(ZIP)) as z:
        z.extractall(tmp_path / "notebook")
    return tmp_path / "notebook" / "Bastiao"


def _publicar(con, relogio, caminho_banco, pacote, versao="1.0.0"):
    return regras.publicar_cliente(con, relogio(), SENHA_ADM, caminho_banco, pacote, versao)


# ================================================= a versão é a pasta inteira

def test_site_e_notebook_fazem_a_mesma_conta(instalado):
    assert P.conferir(ZIP).versao_hash == I.hash_da_pasta(instalado) == I.hash_da_versao(instalado)


def test_no_notebook_a_versao_e_a_da_pasta_do_programa(instalado, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(instalado / "Bastiao.exe"))
    assert I.hash_da_versao() == I.hash_para_o_site() == P.conferir(ZIP).versao_hash


@pytest.mark.parametrize("mexer", [
    lambda p: (p / "_internal/python312.dll").write_bytes(b"MZdlx"),
    lambda p: (p / "_internal/_tcl_data/init.tcl").unlink(),
    lambda p: (p / "version.dll").write_bytes(b"MZ"),          # uma .dll a mais seria carregada pelo .exe
    lambda p: (p / "_internal/a.py").write_bytes(b""),
    lambda p: (p / "Bastiao.exe").rename(p / "Outro.exe")])
def test_qualquer_mudanca_na_pasta_muda_a_versao(instalado, mexer):
    oficial = I.hash_da_pasta(instalado)
    mexer(instalado)
    assert I.hash_da_pasta(instalado) != oficial


def test_arquivo_que_o_windows_cria_sozinho_nao_conta(instalado):
    oficial = I.hash_da_pasta(instalado)
    (instalado / "desktop.ini").write_bytes(b"x")
    (instalado / "_internal" / "Thumbs.db").write_bytes(b"x")
    assert I.hash_da_pasta(instalado) == oficial


def test_trocar_o_conteudo_de_dois_arquivos_entre_si_muda_a_versao():
    trocado = {**PROGRAMA, "_internal/python312.dll": PROGRAMA["_internal/_tcl_data/init.tcl"],
               "_internal/_tcl_data/init.tcl": PROGRAMA["_internal/python312.dll"]}
    assert P.conferir(_zip(trocado)).versao_hash != P.conferir(ZIP).versao_hash


def test_arquivo_preso_ganha_nova_tentativa_e_depois_nao_apresenta(monkeypatch):
    chamadas = []

    def falhar(vezes):
        def hash_(_pasta=None):
            chamadas.append(1)
            if len(chamadas) <= vezes:
                raise PermissionError("antivírus")
            return "a" * 64
        return hash_
    monkeypatch.setattr(I, "hash_da_versao", falhar(2))
    assert I.hash_para_o_site(dormir=lambda _s: None) == "a" * 64
    chamadas.clear()
    monkeypatch.setattr(I, "hash_da_versao", falhar(99))
    assert I.hash_para_o_site(dormir=lambda _s: None) == "" and len(chamadas) == 3


def test_o_hash_nao_atrasa_a_tela_e_e_calculado_uma_vez():
    chamadas = []
    servidor = Servidor("https://x.example", "t", lambda: chamadas.append(1) or "h")
    assert chamadas == []  # criar a conexão (antes da janela) não calcula nada
    assert (servidor.versao_hash, servidor.versao_hash, chamadas) == ("h", "h", [1])


def test_hash_que_falhou_e_tentado_de_novo_no_proximo_pedido():
    respostas = iter(["", "h"])
    servidor = Servidor("https://x.example", "t", lambda: next(respostas))
    assert (servidor.versao_hash, servidor.versao_hash, servidor.versao_hash) == ("", "h", "h")


def test_a_tela_entrega_a_funcao_e_nao_o_hash_pronto():
    fonte = (RAIZ / "cliente" / "principal.py").read_text(encoding="utf-8")
    assert "cfg.token, hash_para_o_site, cfg.timeout_s" in fonte and "hash_da_versao" not in fonte


# ============================================================ o pacote

@pytest.mark.parametrize("ruim", [
    b"", b"MZ" + b"x" * 100, b"PK\x03\x04 truncado", _zip({}), _zip(PROGRAMA, pasta=""), _zip(PROGRAMA, pasta="Outra/"),
    _zip({"Bastiao.exe": b"MZ"}), _zip({"_internal/x": b"1"}), _zip({**PROGRAMA, "Bastiao.exe": b"#!/bin/sh"}),
    _zip({**PROGRAMA, "../fora.txt": b"x"}), _zip({**PROGRAMA, "_internal/../../x": b"x"}),
    _zip({**PROGRAMA, "a\\b": b"x"}), _zip({**PROGRAMA, "C:x": b"x"}), _zip({**PROGRAMA, "nul.txt": b"x"}),
    _zip({**PROGRAMA, "x.": b"x"}), _zip({**PROGRAMA, "BASTIAO.EXE": b"MZ"}), _zip({**PROGRAMA, "desktop.ini": b"x"}),
    ZIP[:-30]])
def test_pacote_invalido_e_recusado(con, relogio, caminho_banco, pacote, ruim):
    pacote.write_bytes(ruim)
    with pytest.raises(ErroRegra) as e:
        _publicar(con, relogio, caminho_banco, pacote)
    assert e.value.codigo == "pacote_invalido" and regras.cliente_publicado(con) is None
    assert not (caminho_banco.parent / "cliente").exists()


def test_pacote_com_caminho_absoluto_ou_atalho(con):
    with pytest.raises(P.ErroPacote):
        P.conferir(_zip({**PROGRAMA, "/etc/x": b"x"}, pasta=""))
    saida = io.BytesIO(ZIP)
    with zipfile.ZipFile(saida, "a") as z:
        atalho = zipfile.ZipInfo("Bastiao/atalho")
        atalho.external_attr = 0o120777 << 16
        z.writestr(atalho, "/etc/passwd")
    with pytest.raises(P.ErroPacote, match="atalho"):
        P.conferir(saida.getvalue())


def test_zip_bomba_e_recusado_sem_abrir(monkeypatch):
    monkeypatch.setattr(P, "MAXIMO_ABERTO", 1000)
    monkeypatch.setattr(zipfile.ZipFile, "read", lambda *a, **k: pytest.fail("não devia abrir"))
    with pytest.raises(P.ErroPacote, match="aberto"):
        P.conferir(ZIP)
    monkeypatch.setattr(P, "MAXIMO_ZIP", 10)
    with pytest.raises(P.ErroPacote, match="grande"):
        P.conferir(ZIP)


def test_zipar_e_repetivel_e_confere_com_o_site(instalado, tmp_path):
    (instalado / "desktop.ini").write_bytes(b"x")
    a, b = tmp_path / "a.zip", tmp_path / "b.zip"
    assert zipar.zipar(instalado, a) == zipar.zipar(instalado, b) and a.read_bytes() == b.read_bytes()
    assert P.conferir(a.read_bytes()).versao_hash == P.conferir(ZIP).versao_hash


# ============================================================ publicar

def test_publicar_registra_a_versao_oficial_e_a_auditoria(con, relogio, caminho_banco, pacote):
    publicado = _publicar(con, relogio, caminho_banco, pacote)
    assert publicado["sha256"] == hashlib.sha256(ZIP).hexdigest()
    assert publicado["exe_sha256"] == hashlib.sha256(PROGRAMA["Bastiao.exe"]).hexdigest()
    assert [tuple(r) for r in con.execute("SELECT hash, descricao FROM versoes_cliente WHERE ativa = 1")] == [
        (publicado["versao_hash"], "v1.0.0")]
    assert auditoria(con, "publicar_cliente")[-1]["alvo"] == "versao:1.0.0"
    assert regras.ler_cliente_publicado(con, caminho_banco) == ZIP
    assert cadeia.verificar_tudo(con) == []


def test_versao_anterior_continua_reconhecida(con, relogio, caminho_banco, pacote):
    antiga = _publicar(con, relogio, caminho_banco, pacote)["versao_hash"]
    pacote.write_bytes(OUTRO_ZIP)
    nova = _publicar(con, relogio, caminho_banco, pacote, "1.0.1")["versao_hash"]
    assert {r[0] for r in con.execute("SELECT hash FROM versoes_cliente WHERE ativa = 1")} == {antiga, nova}
    assert regras.cliente_publicado(con)["versao"] == "1.0.1"
    assert regras.ler_cliente_publicado(con, caminho_banco) == OUTRO_ZIP
    assert [p.name for p in (caminho_banco.parent / "cliente").iterdir()] == ["Bastiao.zip"]  # sem sobras


@pytest.mark.parametrize("versao", ["", "  ", "a b", "../x", "x" * 31, "1;2"])
def test_versao_invalida(con, relogio, caminho_banco, pacote, versao):
    with pytest.raises(ErroRegra) as e:
        _publicar(con, relogio, caminho_banco, pacote, versao)
    assert e.value.codigo == "versao_invalida"


def test_publicar_exige_a_senha_do_adm(con, relogio, caminho_banco, pacote, tmp_path):
    with pytest.raises(ErroRegra) as e:
        regras.publicar_cliente(con, relogio(), "senha-errada-xx", caminho_banco, pacote, "1.0.0")
    assert e.value.codigo == "senha_adm_incorreta" and not (caminho_banco.parent / "cliente").exists()
    with pytest.raises(ErroRegra) as e:
        _publicar(con, relogio, caminho_banco, tmp_path / "nao-existe.zip")
    assert e.value.codigo == "arquivo_ilegivel"


def test_comando_publicar(con, caminho_banco, pacote, monkeypatch, capsys):
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": SENHA_ADM)
    assert main(["--banco", str(caminho_banco), "publicar-cliente", str(pacote), "--versao", "1.0.0"]) == 0
    saida, p = capsys.readouterr().out, P.conferir(ZIP)
    assert all(h in saida for h in (p.sha256, p.exe_sha256, p.versao_hash))


def test_publicado_no_formato_antigo_pede_o_zip(con, caminho_banco):
    regras.gravar_valor(con, "cliente_publicado", '{"versao": "0.9", "sha256": "a", "tamanho": 1, "publicado_em": "x"}')
    assert regras.cliente_publicado(con) is None
    with pytest.raises(ErroRegra):
        regras.ler_cliente_publicado(con, caminho_banco)


def test_cliente_publicado_e_reconhecido_e_outro_fica_suspeito(cenario, caminho_banco, pacote, instalado):
    _publicar(cenario.con, cenario.relogio, caminho_banco, pacote)

    def apresentar(valor):
        cenario.cliente.get("/api/notebook/turmas", headers={"Authorization": f"Bearer {cenario.token_nb1}",
                                                             "X-Versao-Cliente": valor})
        return cenario.con.execute("SELECT versao_status FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()[0]
    assert apresentar(I.hash_da_pasta(instalado)) == "ok"
    (instalado / "version.dll").write_bytes(b"MZ")
    assert apresentar(I.hash_da_pasta(instalado)) == "desconhecida"
    assert apresentar("") == "ausente"


# ============================================================ download

def test_download_so_com_login(nav, con, relogio, caminho_banco, pacote):  # noqa: F811
    _publicar(con, relogio, caminho_banco, pacote)
    for url in ("/painel/baixar", "/painel/baixar/Bastiao.zip"):
        r = nav.cliente.get(url)
        assert r.status_code == 302 and r.headers["Location"].endswith("/painel/login") and ZIP[:100] not in r.data


@pytest.mark.parametrize("quem", ["adm", "prof", "oper"])
def test_qualquer_pessoa_logada_baixa(request, quem, con, relogio, caminho_banco, pacote):
    navegador = request.getfixturevalue(quem)
    publicado = _publicar(con, relogio, caminho_banco, pacote)
    texto = navegador.texto("/painel/baixar")
    assert publicado["sha256"] in texto and publicado["exe_sha256"] in texto and "Versão 1.0.0" in texto
    assert "Desbloquear" in texto and "Extrair tudo" in texto
    r = navegador.cliente.get("/painel/baixar/Bastiao.zip")
    assert r.status_code == 200 and r.data == ZIP
    assert "attachment; filename=Bastiao.zip" in r.headers["Content-Disposition"]
    assert r.headers["Content-Type"] == "application/zip" and r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_professor_com_senha_inicial_nao_baixa(con, relogio, caminho_banco, pacote, app):  # noqa: F811
    _publicar(con, relogio, caminho_banco, pacote)
    regras.criar_professor(con, relogio(), SENHA_ADM, "novo", "Novo", "inicial-123")
    navegador = Navegador(app)
    navegador.entrar("novo", "inicial-123")
    assert navegador.cliente.get("/painel/baixar/Bastiao.zip").status_code == 302


def test_sem_publicar_explica(prof):  # noqa: F811
    assert "ainda não foi publicado" in prof.texto("/painel/baixar")
    r = prof.cliente.get("/painel/baixar/Bastiao.zip", follow_redirects=True)
    assert "não está disponível" in r.get_data(as_text=True)


@pytest.mark.parametrize("como", ["trocado", "apagado"])
def test_arquivo_trocado_no_disco_nao_e_entregue(prof, con, relogio, caminho_banco, pacote, como):  # noqa: F811
    _publicar(con, relogio, caminho_banco, pacote)
    no_disco = caminho_banco.parent / "cliente" / "Bastiao.zip"
    no_disco.write_bytes(OUTRO_ZIP) if como == "trocado" else no_disco.unlink()
    r = prof.cliente.get("/painel/baixar/Bastiao.zip", follow_redirects=True)
    assert "foi alterado no servidor" in r.get_data(as_text=True) and OUTRO_ZIP[:50] not in r.data


# ============================================ a vigia segura os arquivos

def test_a_vigia_segura_os_arquivos_so_no_programa_empacotado(monkeypatch, tmp_path):
    from cliente import principal
    from cliente.plataforma import PlataformaFalsa
    plataforma = PlataformaFalsa()
    monkeypatch.setattr(principal, "plataforma_atual", lambda: plataforma)
    monkeypatch.setattr(principal, "instancia_unica", lambda *a: object())
    monkeypatch.setattr(principal.Vigia, "rodar", lambda self, adotar=None: 0)
    fios = []

    class Fio:
        def __init__(self, target, args, daemon):
            fios.append((target, args, daemon))

        def start(self):
            fios[-1][0](*fios[-1][1])

        def join(self, timeout=None):
            pass
    monkeypatch.setattr(principal.threading, "Thread", Fio)
    monkeypatch.setattr(principal, "conferir_encerramento_anterior", lambda *a: None)
    args = type("A", (), {"config": "c.json", "adotar": None})
    monkeypatch.chdir(tmp_path)
    principal.rodar_vigia(args)

    def segurar():
        return [f for f in fios if f[0] == plataforma.segurar_arquivos]
    assert segurar() == []  # código-fonte
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Bastiao" / "Bastiao.exe"))
    principal.rodar_vigia(args)
    assert plataforma.segurada == tmp_path / "Bastiao" and segurar()[0][2] is True  # em segundo plano


# ==================================================== receita e workflow

def test_receita_do_pyinstaller():
    ast.parse(SPEC)
    for trecho in ("console=False", "upx=False", "uac_admin=False", 'name="Bastiao"', '"cliente.tela"',
                   '"cliente.plataforma_windows"'):
        assert trecho in SPEC, trecho
    assert "COLLECT(" in SPEC and "exclude_binaries=True" in SPEC  # pasta, e não arquivo único
    assert re.search(r'excludes=\[.*"servidor"', SPEC)  # o código do servidor não vai para os notebooks
    assert re.fullmatch(r"\d+\.\d+\.\d+", VERSAO)
    assert re.fullmatch(r"pyinstaller==\d+\.\d+\.\d+\n", (RAIZ / "empacotar" / "requirements.txt").read_text())


def test_erro_nao_tratado_no_exe_encerra_em_vez_de_abrir_caixa_de_dialogo():
    entrada = (RAIZ / "empacotar" / "entrada.py").read_text(encoding="utf-8")
    assert "os._exit(1)" in entrada and "from cliente.principal import main" in entrada


@pytest.mark.parametrize("nome", sorted(WORKFLOWS))
def test_workflow_sem_segredos_e_com_o_minimo_de_permissao(nome):
    texto = WORKFLOWS[nome]
    assert "secrets." not in texto and "GITHUB_TOKEN" not in texto
    assert re.search(r"^permissions:\n  contents: read\n", texto, re.M)
    assert "pull_request" not in texto
    assert texto.count("persist-credentials: false") == texto.count("actions/checkout@")
    for uso in re.findall(r"uses: (\S+)", texto):
        assert re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", uso), uso  # só ações oficiais, fixadas por SHA


def test_workflow_testa_antes_e_prova_o_exe_no_windows():
    assert "needs: testes" in WORKFLOW and "runs-on: windows-2025" in WORKFLOW
    ordem = [WORKFLOW.index(t) for t in ("pytest -q", "pyinstaller --noconfirm", "zipar.py dist/Bastiao dist/Bastiao.zip",
                                         "fumaca_windows.py dist/Bastiao.zip", "upload-artifact@")]
    assert ordem == sorted(ordem)  # só publica o que passou no teste


@pytest.mark.parametrize("programa", ["fumaca_windows.py", "medir_reabertura.py"])
def test_so_rodam_no_actions(programa):
    r = subprocess.run([sys.executable, str(RAIZ / "empacotar" / programa), "x.exe", "y.exe"], capture_output=True,
                       text=True)
    assert r.returncode == 1 and "GitHub Actions" in r.stderr


# ==================================================== a medição

def test_o_que_se_entrega_e_o_que_foi_testado():
    """O teste de fumaça extrai e prova o próprio .zip que vira artefato."""
    assert "dist/Bastiao.zip\n" in WORKFLOW.split("upload-artifact@")[1]
    fumaca = (RAIZ / "empacotar" / "fumaca_windows.py").read_text(encoding="utf-8")
    assert "o_executavel(o_pacote(" in fumaca and "extractall" in fumaca
    assert "upload-artifact" not in WORKFLOWS["medir.yml"]
    assert re.search(r"^on:\n  workflow_dispatch:\n\n", WORKFLOWS["medir.yml"], re.M)


def test_a_medicao_nao_mede_o_freio_da_vigia():
    assert medir.BLOCOS * medir.REABERTURAS == 10
    assert medir.ENTRE_REABERTURAS_S > V.MORREU_CEDO_S + 2.5  # a tela já conta como estável ao ser fechada


def test_resumo_da_medicao():
    assert medir.resumo([2.0, 1.0, 4.0]) == {"vezes": 3, "menor": 1.0, "mediana": 2.0, "maior": 4.0}
    linha = medir.tabela([("pasta", [3.0, 1.5], [1.0, 2.0], 25.04)]).splitlines()[-1]
    assert linha == "| pasta | 25.0 MB | 3.00 s e 1.50 s | 1.00 s | 1.50 s | 2.00 s | 2 |"


# ========================================== nada sensível vai para o repositório

def _versionados():
    r = subprocess.run(["git", "ls-files"], cwd=RAIZ, capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout:
        pytest.skip("fora de um repositório git")
    return r.stdout.splitlines()


def test_nenhum_segredo_dado_ou_binario_versionado():
    proibido = re.compile(r"(\.sqlite3(-\w+)?|\.exe|\.zip|\.pem|\.key|\.bundle|\.jpe?g|\.png|\.env(\..*)?)$|"
                          r"(^|/)(servidor|cliente)\.json$|^(config|dados|ancoras|demo)/|referencias/")
    assert [a for a in _versionados() if proibido.search(a)] == []


def test_nenhum_segredo_no_conteudo():
    suspeito = re.compile(r"(pepper|chave_secreta)\"?\s*:\s*\"[0-9a-f]{32,}|BEGIN [A-Z ]*PRIVATE KEY|ghp_[A-Za-z0-9]{20,}|"
                          r"github_pat_[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}")
    for arquivo in _versionados():
        texto = (RAIZ / arquivo).read_text(encoding="utf-8")
        assert not suspeito.search(texto), arquivo


def test_padrao_e_ds():
    for arquivo in _versionados():
        if arquivo.startswith("tests/"):
            continue
        assert not re.search(r"\bADS\b", (RAIZ / arquivo).read_text(encoding="utf-8")), arquivo
