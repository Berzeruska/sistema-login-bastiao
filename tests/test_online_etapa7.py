"""Arquitetura online, etapa 7: o .exe, o workflow e o download pelo painel.

Nenhum teste abre janela. O .exe em si só é gerado e provado no GitHub Actions."""

import ast
import hashlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

from cliente import VERSAO, vigia as V
from empacotar import medir_reabertura as medir
from servidor import cadeia, regras
from servidor.cli import main
from servidor.regras import ErroRegra
from tests.conftest import SENHA_ADM, SENHA_PROF
from tests.test_online_etapa3 import oper, operador_id  # noqa: F401 (fixtures)
from tests.test_online_etapa5 import ProcessosFalsos
from tests.test_painel import Navegador, adm, app, auditoria, nav, prof  # noqa: F401 (fixtures)

RAIZ = Path(__file__).resolve().parent.parent
EXE = b"MZ" + bytes(range(256)) * 5000
OUTRO_EXE = b"MZ" + b"x" * 1_500_000
WORKFLOW = (RAIZ / ".github" / "workflows" / "exe.yml").read_text(encoding="utf-8")
WORKFLOWS = {a.name: a.read_text(encoding="utf-8") for a in (RAIZ / ".github" / "workflows").glob("*.yml")}
SPEC = (RAIZ / "empacotar" / "Bastiao.spec").read_text(encoding="utf-8")


@pytest.fixture
def exe(tmp_path):
    arquivo = tmp_path / "baixado" / "Bastiao.exe"
    arquivo.parent.mkdir()
    arquivo.write_bytes(EXE)
    return arquivo


def _publicar(con, relogio, caminho_banco, exe, versao="1.0.0"):
    return regras.publicar_cliente(con, relogio(), SENHA_ADM, caminho_banco, exe, versao)


# ============================================================ publicar

def test_publicar_registra_o_hash_oficial_e_a_auditoria(con, relogio, caminho_banco, exe):
    sha = _publicar(con, relogio, caminho_banco, exe)
    assert sha == hashlib.sha256(EXE).hexdigest()
    assert con.execute("SELECT descricao FROM versoes_cliente WHERE hash = ? AND ativa = 1",
                       (sha,)).fetchone()[0] == "v1.0.0"
    assert auditoria(con, "publicar_cliente")[-1]["alvo"] == "versao:1.0.0"
    assert regras.ler_cliente_publicado(con, caminho_banco) == EXE
    assert cadeia.verificar_tudo(con) == []


def test_versao_anterior_continua_reconhecida(con, relogio, caminho_banco, exe):
    antiga = _publicar(con, relogio, caminho_banco, exe)
    exe.write_bytes(OUTRO_EXE)
    nova = _publicar(con, relogio, caminho_banco, exe, "1.0.1")
    assert {r[0] for r in con.execute("SELECT hash FROM versoes_cliente WHERE ativa = 1")} == {antiga, nova}
    assert regras.cliente_publicado(con)["versao"] == "1.0.1"
    assert regras.ler_cliente_publicado(con, caminho_banco) == OUTRO_EXE
    assert [p.name for p in (caminho_banco.parent / "cliente").iterdir()] == ["Bastiao.exe"]  # sem sobras


@pytest.mark.parametrize("conteudo,codigo", [(b"", "nao_e_exe"), (b"MZ", "nao_e_exe"), (b"#!/bin/sh\n" * 200_000,
                                                                                           "nao_e_exe")])
def test_so_publica_um_programa_do_windows(con, relogio, caminho_banco, exe, conteudo, codigo):
    exe.write_bytes(conteudo)
    with pytest.raises(ErroRegra) as e:
        _publicar(con, relogio, caminho_banco, exe)
    assert e.value.codigo == codigo and regras.cliente_publicado(con) is None


@pytest.mark.parametrize("versao", ["", "  ", "a b", "../x", "x" * 31, "1;2"])
def test_versao_invalida(con, relogio, caminho_banco, exe, versao):
    with pytest.raises(ErroRegra) as e:
        _publicar(con, relogio, caminho_banco, exe, versao)
    assert e.value.codigo == "versao_invalida"


def test_publicar_exige_a_senha_do_adm(con, relogio, caminho_banco, exe, tmp_path):
    with pytest.raises(ErroRegra) as e:
        regras.publicar_cliente(con, relogio(), "senha-errada-xx", caminho_banco, exe, "1.0.0")
    assert e.value.codigo == "senha_adm_incorreta" and not (caminho_banco.parent / "cliente").exists()
    with pytest.raises(ErroRegra) as e:
        _publicar(con, relogio, caminho_banco, tmp_path / "nao-existe.exe")
    assert e.value.codigo == "arquivo_ilegivel"


def test_comando_publicar(con, caminho_banco, exe, monkeypatch, capsys):
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": SENHA_ADM)
    assert main(["--banco", str(caminho_banco), "publicar-cliente", str(exe), "--versao", "1.0.0"]) == 0
    assert hashlib.sha256(EXE).hexdigest() in capsys.readouterr().out


def test_cliente_publicado_e_reconhecido_e_outro_fica_suspeito(cenario, caminho_banco, exe):
    sha = _publicar(cenario.con, cenario.relogio, caminho_banco, exe)

    def apresentar(valor):
        cenario.cliente.get("/api/notebook/turmas", headers={"Authorization": f"Bearer {cenario.token_nb1}",
                                                             "X-Versao-Cliente": valor})
        return cenario.con.execute("SELECT versao_status FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()[0]
    assert apresentar(sha) == "ok" and apresentar("f" * 64) == "desconhecida"


# ============================================================ download

def test_download_so_com_login(nav, con, relogio, caminho_banco, exe):  # noqa: F811
    _publicar(con, relogio, caminho_banco, exe)
    for url in ("/painel/baixar", "/painel/baixar/Bastiao.exe"):
        r = nav.cliente.get(url)
        assert r.status_code == 302 and r.headers["Location"].endswith("/painel/login") and EXE[:100] not in r.data


@pytest.mark.parametrize("quem", ["adm", "prof", "oper"])
def test_qualquer_pessoa_logada_baixa(request, quem, con, relogio, caminho_banco, exe):
    navegador = request.getfixturevalue(quem)
    sha = _publicar(con, relogio, caminho_banco, exe)
    texto = navegador.texto("/painel/baixar")
    assert sha in texto and "Versão 1.0.0" in texto
    r = navegador.cliente.get("/painel/baixar/Bastiao.exe")
    assert r.status_code == 200 and r.data == EXE
    assert 'attachment; filename=Bastiao.exe' in r.headers["Content-Disposition"]
    assert r.headers["Content-Type"] == "application/octet-stream" and r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_professor_com_senha_inicial_nao_baixa(con, relogio, caminho_banco, exe, app):  # noqa: F811
    _publicar(con, relogio, caminho_banco, exe)
    regras.criar_professor(con, relogio(), SENHA_ADM, "novo", "Novo", "inicial-123")
    navegador = Navegador(app)
    navegador.entrar("novo", "inicial-123")
    assert navegador.cliente.get("/painel/baixar/Bastiao.exe").status_code == 302


def test_sem_publicar_explica(prof):  # noqa: F811
    assert "ainda não foi publicado" in prof.texto("/painel/baixar")
    r = prof.cliente.get("/painel/baixar/Bastiao.exe", follow_redirects=True)
    assert "não está disponível" in r.get_data(as_text=True)


@pytest.mark.parametrize("como", ["trocado", "apagado"])
def test_arquivo_trocado_no_disco_nao_e_entregue(prof, con, relogio, caminho_banco, exe, como):  # noqa: F811
    _publicar(con, relogio, caminho_banco, exe)
    no_disco = caminho_banco.parent / "cliente" / "Bastiao.exe"
    no_disco.write_bytes(OUTRO_EXE) if como == "trocado" else no_disco.unlink()
    r = prof.cliente.get("/painel/baixar/Bastiao.exe", follow_redirects=True)
    assert "foi alterado no servidor" in r.get_data(as_text=True) and OUTRO_EXE[:50] not in r.data


# ================================================ o .exe de arquivo único

def test_reconhece_o_exe_de_arquivo_unico(monkeypatch, tmp_path):
    assert not V.exe_de_arquivo_unico()  # código-fonte
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app" / "Bastiao.exe"))
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "temp" / "_MEI123"), raising=False)
    assert V.exe_de_arquivo_unico()
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "app" / "_internal"))
    assert not V.exe_de_arquivo_unico()  # formato de pasta: um processo só


def _guarda(desligando=False):
    processos, saidas = ProcessosFalsos(), []
    guarda = V.Guarda(processos, "c.json", 500, desligando=lambda: desligando, pid_de_fora=600)
    guarda.sair = saidas.append
    return guarda, processos, saidas


def test_matar_so_o_processo_de_fora_faz_a_tela_sair_para_a_vigia_abrir_outra():
    guarda, processos, saidas = _guarda()
    guarda.passo()
    assert saidas == []
    processos.adotados[600].saida = 1
    guarda.passo()
    assert saidas == [1]


def test_no_desligamento_o_processo_de_fora_pode_sair_antes():
    guarda, processos, saidas = _guarda(desligando=True)
    processos.adotados[600].saida = 1
    guarda.passo()
    assert saidas == []


def test_fora_do_arquivo_unico_o_pai_nao_importa():
    processos = ProcessosFalsos()
    guarda = V.Guarda(processos, "c.json", 500)
    guarda.sair = lambda _c: pytest.fail("não devia sair")
    guarda.passo()
    assert list(processos.adotados) == [500]


# ==================================================== receita e workflow

def test_receita_do_pyinstaller():
    ast.parse(SPEC)
    for trecho in ("console=False", "upx=False", "uac_admin=False", 'name="Bastiao"', '"cliente.tela"',
                   '"cliente.plataforma_windows"'):
        assert trecho in SPEC, trecho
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
    ordem = [WORKFLOW.index(t) for t in ("pytest -q", "pyinstaller --noconfirm", "fumaca_windows.py dist/Bastiao.exe",
                                         "Get-FileHash", "upload-artifact@")]
    assert ordem == sorted(ordem)  # só publica o que passou no teste


@pytest.mark.parametrize("programa", ["fumaca_windows.py", "medir_reabertura.py"])
def test_so_rodam_no_actions(programa):
    r = subprocess.run([sys.executable, str(RAIZ / "empacotar" / programa), "x.exe", "y.exe"], capture_output=True,
                       text=True)
    assert r.returncode == 1 and "GitHub Actions" in r.stderr


# ========================================== a medição dos dois formatos

def test_o_entregue_continua_sendo_o_arquivo_unico():
    assert "BASTIAO_FORMATO" not in WORKFLOW  # só a medição gera a pasta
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
    proibido = re.compile(r"(\.sqlite3(-\w+)?|\.exe|\.pem|\.key|\.bundle|\.jpe?g|\.png|\.env(\..*)?)$|"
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
