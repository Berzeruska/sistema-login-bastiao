"""Arquitetura online, etapa 3: operador, Excluir PIN, marca amarela, domínio do
e-mail e limpeza do CSV abandonado (nunca dos registros).

Nenhum teste abre janela."""

import dataclasses
import json
import os
import re
from datetime import timedelta
from pathlib import Path

import pytest

from servidor import cadeia, configuracao, regras
from servidor.api import criar_app
from servidor.cli import main
from servidor.configuracao import DOMINIOS_PADRAO, ErroConfiguracao
from servidor.regras import ErroRegra
from tests.conftest import BRUNO, SENHA_ADM
from tests.test_painel import (Navegador, _burlas, _com_pin, _enviar_csv, adm, app, auditoria,  # noqa: F401 (fixtures)
                               maquina, nav, prof)

RAIZ = Path(__file__).resolve().parent.parent
SENHA_OPER = "senha-oper-1"


@pytest.fixture
def operador_id(con, relogio):
    oper = regras.criar_professor(con, relogio(), SENHA_ADM, "olga", "Olga Operadora", "inicial-123", "operador")
    regras.trocar_senha_professor(con, relogio(), oper, "inicial-123", SENHA_OPER)
    return oper


@pytest.fixture
def oper(app, operador_id):  # noqa: F811
    navegador = Navegador(app)
    navegador.entrar("olga", SENHA_OPER)
    return navegador


def _errar_pin(con, relogio, cfg, maquina, vezes):  # noqa: F811
    for _ in range(vezes):
        with pytest.raises(ErroRegra):
            regras.login_aluno(con, relogio(), cfg, maquina, BRUNO, "2B", "0000")


def _codigo(funcao, *args, **kwargs):
    with pytest.raises(ErroRegra) as e:
        funcao(*args, **kwargs)
    return e.value.codigo


# ============================================================== operador

def test_operador_ve_registros_e_alertas(oper):
    for url in ("/painel/sessoes", "/painel/ocorrencias", "/painel/uso-sem-registro", "/painel/turmas?turma=1"):
        assert oper.cliente.get(url).status_code == 200, url


def test_operador_marca_verificado_e_fica_na_auditoria(oper, operador_id, con, relogio, cfg, maquina):  # noqa: F811
    caso = _burlas(con, relogio, cfg, maquina)[0]
    oper.abrir("/painel/ocorrencias")
    texto = oper.enviar(f"/painel/ocorrencias/{caso}/verificado").get_data(as_text=True)
    assert "✓ verificado" in texto and "Olga Operadora" in texto  # aparece o nome de quem verificou
    registro = auditoria(con, "verificar_burla_do_login")[-1]
    assert (registro["ator_tipo"], registro["ator_id"]) == ("operador", operador_id)
    assert cadeia.verificar_tudo(con) == []


def test_operador_exclui_pin_com_confirmacao(oper, operador_id, con, relogio, cfg):
    aluno = _com_pin(con, relogio, cfg)
    assert "Excluir PIN" in oper.texto("/painel/turmas?turma=1")
    pergunta = oper.texto(f"/painel/alunos/{aluno['id']}/apagar-pin")
    assert "Excluir o PIN de Bruno Exemplo Lima, 2º B?" in pergunta
    assert con.execute("SELECT pin_hash FROM alunos WHERE id = ?", (aluno["id"],)).fetchone()[0]
    oper.enviar(f"/painel/alunos/{aluno['id']}/apagar-pin", {"confirmado": "sim"})
    assert con.execute("SELECT pin_hash FROM alunos WHERE id = ?", (aluno["id"],)).fetchone()[0] is None
    registro = auditoria(con, "apagar_pin")[-1]
    assert (registro["ator_tipo"], registro["ator_id"]) == ("operador", operador_id)
    assert "Bruno Exemplo Lima" in registro["alvo"]
    assert cadeia.verificar_tudo(con) == []


def _excluir(c, quem):
    aluno_id = c.aluno_id("Bruno Exemplo Lima", "2º B")
    regras.apagar_pin(c.con, c.relogio(), quem, aluno_id)
    return aluno_id


def test_operador_resolve_o_pin_esquecido_sozinho(com_pin, operador_id):
    """Exclui o PIN e libera SÓ aquele aluno, sem depender de professor e sem abrir a turma."""
    con, relogio = com_pin.con, com_pin.relogio
    relogio.avancar(minutes=31)
    aluno_id = _excluir(com_pin, operador_id)
    regras.liberar_pin_do_aluno(con, relogio(), operador_id, aluno_id)
    assert not regras.turma_liberada(con, relogio(), "2º B")
    assert com_pin.cadastrar(email="carla.rocha@escola.example").json["erro"] == "cadastro_nao_liberado"  # colega não
    assert com_pin.cadastrar(pin="5678").status_code == 201
    assert com_pin.login(pin="5678").status_code == 201
    registro = com_pin.auditoria("liberar_pin_do_aluno")[-1]
    assert (registro["ator_tipo"], registro["ator_id"]) == ("operador", operador_id)
    assert "Bruno Exemplo Lima" in registro["alvo"]
    linha = con.execute("SELECT * FROM liberacoes_cadastro ORDER BY id DESC").fetchone()
    assert (linha["ator_tipo"], linha["professor_id"], linha["aluno_id"]) == ("operador", operador_id, aluno_id)
    assert cadeia.verificar_tudo(con) == []


def test_professor_tambem_libera_o_aluno(com_pin):
    aluno_id = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    com_pin.prof("DELETE", f"/api/professor/alunos/{aluno_id}/pin")
    assert com_pin.prof("POST", f"/api/professor/alunos/{aluno_id}/liberar-pin").status_code == 201
    assert com_pin.cadastrar(pin="5678").status_code == 201
    assert com_pin.auditoria("liberar_pin_do_aluno")[-1]["ator_tipo"] == "professor"


def test_turma_aberta_nao_vale_para_quem_teve_o_pin_excluido(com_pin, operador_id):
    _excluir(com_pin, operador_id)
    com_pin.liberar()
    r = com_pin.cadastrar(pin="5678")
    assert r.json["erro"] == "cadastro_nao_liberado" and "liberar você" in r.json["mensagem"]
    assert com_pin.cadastrar(email="carla.rocha@escola.example").status_code == 201  # cadastro inicial, sim


def test_so_se_libera_aluno_que_teve_o_pin_excluido(com_pin, operador_id):
    con, agora = com_pin.con, com_pin.relogio()
    bruno = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    carla = com_pin.aluno_id("Carla Teste Rocha", "2º B")
    for aluno_id in (bruno, carla):  # um tem PIN; a outra nunca teve
        assert _codigo(regras.liberar_pin_do_aluno, con, agora, operador_id, aluno_id) == "pin_nao_excluido"
    regras.apagar_pin(con, agora, operador_id, carla)  # excluir o que não existe não abre esse caminho
    assert _codigo(regras.liberar_pin_do_aluno, con, agora, operador_id, carla) == "pin_nao_excluido"
    _excluir(com_pin, operador_id)
    regras.definir_aluno_ativo(con, agora, SENHA_ADM, bruno, False)
    assert _codigo(regras.liberar_pin_do_aluno, con, agora, operador_id, bruno) == "aluno_desativado"


def test_liberacao_do_aluno_vale_30_min_e_uma_exclusao(com_pin, operador_id):
    con, relogio = com_pin.con, com_pin.relogio
    aluno_id = _excluir(com_pin, operador_id)
    regras.liberar_pin_do_aluno(con, relogio(), operador_id, aluno_id)
    relogio.avancar(minutes=30)
    assert com_pin.cadastrar(pin="5678").json["erro"] == "cadastro_nao_liberado"
    regras.liberar_pin_do_aluno(con, relogio(), operador_id, aluno_id)
    assert com_pin.cadastrar(pin="5678").status_code == 201
    assert com_pin.cadastrar(pin="9999").json["erro"] == "cadastro_nao_liberado"  # já usou: a turma está fechada
    relogio.avancar(minutes=1)
    _excluir(com_pin, operador_id)  # excluído de novo: a liberação de antes, ainda no prazo, não vale mais
    assert com_pin.cadastrar(pin="9999").json["erro"] == "cadastro_nao_liberado"


def test_conta_adm_nunca_libera(com_pin, operador_id):
    con, agora = com_pin.con, com_pin.relogio()
    aluno_id = _excluir(com_pin, None)  # excluir, o adm pode
    assert _codigo(regras.liberar_cadastro, con, agora, None, "2B") == "use_login_proprio"
    assert _codigo(regras.liberar_pin_do_aluno, con, agora, None, aluno_id) == "use_login_proprio"


def test_operador_exclui_e_libera_pelo_painel(oper, con, relogio, cfg):
    aluno = _com_pin(con, relogio, cfg)
    assert "Liberar novo PIN</button>" not in oper.texto("/painel/turmas?turma=1")
    oper.enviar(f"/painel/alunos/{aluno['id']}/apagar-pin", {"confirmado": "sim"})
    texto = oper.texto("/painel/turmas?turma=1")
    assert texto.count("Liberar novo PIN</button>") == 1 and "PIN excluído" in texto
    texto = oper.enviar(f"/painel/alunos/{aluno['id']}/liberar-pin", {"turma": "1"}).get_data(as_text=True)
    assert "pode criar o PIN novo até 08:30" in texto and "pode criar outro até 08:30" in texto
    assert oper.enviar("/painel/alunos/9999/liberar-pin", {"turma": "1"}).status_code == 200  # não quebra
    assert oper.enviar(f"/painel/alunos/{aluno['id']}/liberar-pin", csrf=False).status_code == 400


def test_operador_libera_a_turma_pelo_painel(oper, con, relogio):
    assert "Liberar cadastro de PIN por" in oper.texto("/painel/turmas?turma=1")
    assert "liberado até 08:30" in oper.enviar("/painel/turmas/liberar", {"turma": "1"}).get_data(as_text=True)
    assert regras.turma_liberada(con, relogio(), "2B")


def test_pin_excluido_so_e_recriado_com_liberacao(com_pin, operador_id):
    com_pin.relogio.avancar(minutes=31)  # a liberação do cadastro inicial já acabou
    aluno_id = _excluir(com_pin, operador_id)
    assert com_pin.login().json["erro"] == "pin_nao_cadastrado"
    assert com_pin.cadastrar(pin="5678").json["erro"] == "cadastro_nao_liberado"
    regras.liberar_pin_do_aluno(com_pin.con, com_pin.relogio(), operador_id, aluno_id)
    assert com_pin.cadastrar(pin="5678").status_code == 201
    com_pin.liberar()
    assert com_pin.cadastrar(pin="9999").json["erro"] == "pin_ja_cadastrado"  # uma vez só
    assert com_pin.login(pin="5678").status_code == 201


def test_operador_nao_faz_o_que_e_do_professor_ou_do_adm(oper, con, relogio, cfg):
    aluno = _com_pin(con, relogio, cfg)
    oper.abrir("/painel/turmas?turma=1")
    negadas = [f"/painel/alunos/{aluno['id']}/zerar-tentativas", "/painel/turmas",
               "/painel/turmas/1/excluir", "/painel/alunos/novo", f"/painel/alunos/{aluno['id']}/editar",
               f"/painel/alunos/{aluno['id']}/ativo",
               "/painel/professores", "/painel/maquinas", "/painel/versoes", "/painel/importar",
               "/painel/importar/confirmar"]
    for url in negadas:
        assert oper.enviar(url, {"turma": "1", "nome": "X"}).status_code == 403, url
    for url in ("/painel/professores", "/painel/maquinas", "/painel/importar", "/painel/alunos/novo"):
        assert oper.cliente.get(url).status_code == 403, url
    texto = oper.texto("/painel/turmas?turma=1")
    for botao in ("Zerar erros", "Nova turma", "Editar", "Desativar"):
        assert botao not in texto


def test_a_regra_tambem_recusa_o_operador(con, relogio, operador_id):
    """Não depende só da tela: mesmo chamando a regra direto."""
    assert _codigo(regras.zerar_tentativas_aluno, con, relogio(), operador_id, 1) == "sem_permissao"


def test_operador_nao_usa_a_api_de_professor(cenario, operador_id):
    r = cenario.cliente.post("/api/professor/login", json={"usuario": "olga", "senha": SENHA_OPER})
    assert r.status_code == 403 and r.json["erro"] == "so_pelo_painel" and "token" not in r.json
    errada = cenario.cliente.post("/api/professor/login", json={"usuario": "olga", "senha": "errada-123"})
    assert errada.status_code == 401


def test_token_de_professor_para_se_ele_virar_operador(cenario, con):
    token = cenario.token_professor()
    con.execute("UPDATE professores SET papel = 'operador' WHERE usuario = 'prof.maria'")
    assert cenario.prof("GET", "/api/professor/alunos", token=token).json["erro"] == "so_pelo_painel"


def test_adm_cadastra_operador_no_painel(adm, app, con):  # noqa: F811
    adm.abrir("/painel/professores")
    dados = {"nome": "Olga", "usuario": "olga", "senha": "inicial-123", "papel": "operador"}
    texto = adm.enviar("/painel/professores", dados).get_data(as_text=True)
    assert "Operador Olga criado" in texto and "<td>operador</td>" in texto
    registro = auditoria(con, "criar_operador")[-1]
    assert (registro["ator_tipo"], registro["alvo"]) == ("adm", "operador:olga")
    assert "Primeiro acesso" in Navegador(app).entrar("olga", "inicial-123").get_data(as_text=True)
    texto = adm.enviar("/painel/professores", {**dados, "usuario": "outro", "papel": "adm"}).get_data(as_text=True)
    assert "Escolha professor ou operador" in texto  # ninguém vira adm por aqui


def test_auditoria_do_operador_usa_o_papel_dele(con, relogio, operador_id):
    regras.autenticar_professor(con, relogio(), "olga", SENHA_OPER)
    assert _codigo(regras.autenticar_professor, con, relogio(), "olga", "errada-123") == "login_invalido"
    assert [auditoria(con, acao)[-1]["ator_tipo"] for acao in ("trocar_senha", "login", "senha_errada")] == [
        "operador"] * 3


def test_operador_desativado_perde_o_acesso_na_hora(oper, operador_id, con, relogio):
    regras.definir_professor_ativo(con, relogio(), SENHA_ADM, operador_id, False)
    assert oper.cliente.get("/painel/sessoes").status_code == 302
    assert auditoria(con, "desativar_professor")[-1]["alvo"] == "operador:olga"


def test_comando_cria_operador(caminho_banco, con, monkeypatch, capsys):
    senhas = iter([SENHA_ADM, "inicial-123", "inicial-123"])
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": next(senhas))
    assert main(["--banco", str(caminho_banco), "criar-professor", "--usuario", "olga", "--nome", "Olga",
                 "--papel", "operador"]) == 0
    assert "Operador olga criado" in capsys.readouterr().out
    assert con.execute("SELECT papel FROM professores WHERE usuario = 'olga'").fetchone()[0] == "operador"


# ========================================================== marca amarela

def test_quatro_erros_nao_marcam_e_cinco_marcam(prof, con, relogio, cfg, maquina):  # noqa: F811
    _com_pin(con, relogio, cfg)
    _errar_pin(con, relogio, cfg, maquina, 4)
    assert "amarela-faixa" not in prof.texto("/painel/sessoes")
    _errar_pin(con, relogio, cfg, maquina, 1)
    for url in ("/painel/sessoes", "/painel/ocorrencias", "/painel/turmas"):
        texto = prof.texto(url)
        assert "1 aluno(s) precisam de reset de PIN" in texto and 'class="amarela-faixa"' in texto, url
    texto = prof.texto("/painel/turmas?turma=1")
    assert "precisa de reset de PIN" in texto and '<tr class="amarelo">' in texto
    secao = texto.split('id="precisam-de-reset"')[1].split("</section>")[0]
    assert "Bruno Exemplo Lima" in secao and BRUNO in secao and "Excluir PIN" in secao


def test_amarelo_nao_e_vermelho_nem_preto(prof, con, relogio, cfg, maquina):  # noqa: F811
    _com_pin(con, relogio, cfg)
    _errar_pin(con, relogio, cfg, maquina, 5)
    texto = prof.texto("/painel/turmas?turma=1")
    assert "burla-faixa" not in texto and '<tr class="alerta">' not in texto
    assert con.execute("SELECT COUNT(*) FROM ocorrencias WHERE tipo NOT LIKE 'versao%'").fetchone()[0] == 0
    assert regras.burlas_nao_verificadas(con) == 0


def test_amarelo_e_burla_aparecem_separados(prof, con, relogio, cfg, maquina):  # noqa: F811
    _burlas(con, relogio, cfg, maquina)
    _errar_pin(con, relogio, cfg, maquina, 5)
    texto = prof.texto("/painel/ocorrencias")
    assert texto.index('class="burla-faixa"') < texto.index('class="amarela-faixa"') < texto.index("<main>")
    assert "PIN" not in texto.split('class="burla-faixa"')[1].split("</a>")[0]


def test_marca_amarela_nao_some_com_o_tempo_mas_a_espera_sim(con, relogio, cfg, maquina):  # noqa: F811
    _com_pin(con, relogio, cfg)
    _errar_pin(con, relogio, cfg, maquina, 5)
    relogio.avancar(hours=2)
    assert len(regras.alunos_para_redefinir_pin(con)) == 1
    assert regras._segundos_de_espera(regras.alunos_para_redefinir_pin(con)[0], relogio()) == 0


@pytest.mark.parametrize("como", ["acertou", "excluiu", "zerou"])
def test_o_que_tira_a_marca_amarela(con, relogio, cfg, maquina, operador_id, como):  # noqa: F811
    aluno = _com_pin(con, relogio, cfg)
    _errar_pin(con, relogio, cfg, maquina, 5)
    relogio.avancar(seconds=30)
    if como == "acertou":
        regras.login_aluno(con, relogio(), cfg, maquina, BRUNO, "2B", "1234")
    elif como == "excluiu":
        regras.apagar_pin(con, relogio(), operador_id, aluno["id"])
    else:
        regras.zerar_tentativas_aluno(con, relogio(), None, aluno["id"])
    assert regras.alunos_para_redefinir_pin(con) == []


def test_excluir_pin_nao_deixa_espera_para_o_pin_novo(com_pin):
    for _ in range(5):
        com_pin.login(pin="0000")
    aluno_id = com_pin.aluno_id("Bruno Exemplo Lima", "2º B")
    com_pin.prof("DELETE", f"/api/professor/alunos/{aluno_id}/pin")
    com_pin.prof("POST", f"/api/professor/alunos/{aluno_id}/liberar-pin")
    assert com_pin.cadastrar(pin="5678").status_code == 201
    assert com_pin.login(pin="5678").status_code == 201


def test_faixa_amarela_nao_aparece_sem_login(nav, con, relogio, cfg, maquina):  # noqa: F811
    _com_pin(con, relogio, cfg)
    _errar_pin(con, relogio, cfg, maquina, 5)
    assert "reset de PIN" not in nav.texto("/painel/login")


def test_caso_em_preto_e_faixa_do_topo_em_vermelho():
    css = (RAIZ / "servidor" / "static" / "painel.css").read_text(encoding="utf-8")
    assert re.search(r"\.burla \{ background: #111;", css)
    assert re.search(r"\.burla-faixa \{[^}]*background: var\(--alerta\)", css)


# ====================================================== domínio do e-mail

def _config(tmp_path, **dados):
    caminho = tmp_path / "servidor.json"
    configuracao.gerar_configuracao(caminho, iteracoes_pin=1_000)
    caminho.write_text(json.dumps({**json.loads(caminho.read_text()), **dados}))
    return caminho


def test_dominio_padrao_e_o_da_escola(tmp_path):
    assert DOMINIOS_PADRAO == ("escola.pr.gov.br",)
    caminho = _config(tmp_path)
    assert json.loads(caminho.read_text())["dominios_email"] == ["escola.pr.gov.br"]
    dados = json.loads(caminho.read_text())
    del dados["dominios_email"]  # configuração antiga, sem o campo
    caminho.write_text(json.dumps(dados))
    assert configuracao.carregar_configuracao(caminho).dominios_validos() == ("escola.pr.gov.br",)


def test_aceita_mais_de_um_dominio(tmp_path):
    cfg = configuracao.carregar_configuracao(_config(tmp_path, dominios_email=["@Escola.PR.gov.br", "outra.edu.br"]))
    assert cfg.dominios_validos() == ("escola.pr.gov.br", "outra.edu.br")


@pytest.mark.parametrize("valor", [[], "escola.pr.gov.br", [""], ["*"], ["a b.br"], ["semponto"], [5], None, ["@"]])
def test_dominio_invalido_na_configuracao_nao_sobe(tmp_path, valor):
    with pytest.raises(ErroConfiguracao):
        configuracao.carregar_configuracao(_config(tmp_path, dominios_email=valor))


@pytest.mark.parametrize("email,aceito", [
    ("ana@escola.pr.gov.br", True), ("ana@gmail.com", False), ("ana@falsa-escola.pr.gov.br", False),
    ("ana@sub.escola.pr.gov.br", False), ("ana@escola.pr.gov.br.golpe.com", False), ("ana@pr.gov.br", False)])
def test_dominio_precisa_ser_exato(con, relogio, email, aceito):
    dominios = ("escola.pr.gov.br",)
    if aceito:
        assert regras.criar_aluno(con, relogio(), SENHA_ADM, "Ana", email, "2B", dominios)
    else:
        assert _codigo(regras.criar_aluno, con, relogio(), SENHA_ADM, "Ana", email, "2B", dominios) \
            == "dominio_nao_aceito"


def test_csv_com_outro_dominio_nao_importa_nada(con, relogio):
    texto = "nome,email,turma\nA,a@escola.pr.gov.br,1º DS\nB,b@gmail.com,1º DS\n"
    dominios = ("escola.pr.gov.br",)
    assert _codigo(regras.previa_importacao, con, texto, dominios) == "csv_dominio_nao_aceito"
    assert _codigo(regras.importar_alunos, con, relogio(), SENHA_ADM, texto=texto, dominios=dominios) \
        == "csv_dominio_nao_aceito"
    assert regras.buscar_turma(con, "1º DS") is None


def test_sem_informar_dominio_vale_o_padrao_e_nunca_qualquer_um(con, relogio):
    assert _codigo(regras.criar_aluno, con, relogio(), SENHA_ADM, "A", "a@gmail.com", "2B") == "dominio_nao_aceito"


def test_aluno_antigo_de_outro_dominio_continua_editavel(con, relogio):
    aluno = con.execute("SELECT * FROM alunos WHERE email = ?", (BRUNO,)).fetchone()
    dominios = ("escola.pr.gov.br",)  # o domínio dele deixou de ser aceito
    regras.alterar_aluno(con, relogio(), SENHA_ADM, aluno["id"], "Bruno", BRUNO, "3A", dominios)  # só a turma
    assert _codigo(regras.alterar_aluno, con, relogio(), SENHA_ADM, aluno["id"], "Bruno", "b@escola.example", "3A",
                   dominios) == "dominio_nao_aceito"


def test_painel_usa_o_dominio_da_configuracao(con, caminho_banco, relogio, cfg):
    cfg = dataclasses.replace(cfg, dominios_email=("escola.pr.gov.br",))
    navegador = Navegador(criar_app(caminho_banco, cfg, relogio=relogio))
    navegador.entrar("adm", SENHA_ADM)
    navegador.abrir("/painel/turmas")
    dados = {"nome": "Ana", "email": "ana@escola.example", "turma": "2º B"}
    assert "@escola.pr.gov.br" in navegador.enviar("/painel/alunos/novo", dados).get_data(as_text=True)
    dados["email"] = "ana@escola.pr.gov.br"
    assert "Aluno cadastrado" in navegador.enviar("/painel/alunos/novo", dados).get_data(as_text=True)
    texto = _enviar_csv(navegador, b"nome,email,turma\nB,b@gmail.com,2B\n").get_data(as_text=True)
    assert "não é @escola.pr.gov.br" in texto


def test_comandos_usam_o_dominio_da_configuracao(caminho_banco, con, tmp_path, monkeypatch, capsys):
    config = tmp_path / "servidor.json"
    assert main(["--banco", str(caminho_banco), "--config", str(config), "instalar", "--iteracoes-pin", "20000",
                 "--dominio-email", "escola.pr.gov.br", "--dominio-email", "outra.edu.br"]) == 0
    assert configuracao.carregar_configuracao(config).dominios_validos() == ("escola.pr.gov.br", "outra.edu.br")
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": SENHA_ADM)
    lista = tmp_path / "l.csv"
    base = ["--banco", str(caminho_banco), "--config", str(config), "importar-alunos", str(lista)]
    lista.write_text("nome,email,turma\nA,a@escola.example,2B\n", encoding="utf-8")
    assert main(base) == 1 and "@escola.pr.gov.br ou @outra.edu.br" in capsys.readouterr().err
    lista.write_text("nome,email,turma\nA,a@outra.edu.br,2B\n", encoding="utf-8")
    assert main(base) == 0


# ================================== CSV abandonado: só ele; registros, nunca

def _pendentes(caminho_banco):
    pasta = Path(caminho_banco).parent / "importacoes"
    return sorted(p.name for p in pasta.iterdir()) if pasta.exists() else []


def _envelhecer(caminho_banco, relogio, nome=None):
    """Marca os arquivos da pasta como gravados agora, pelo relógio do teste."""
    for p in (Path(caminho_banco).parent / "importacoes").iterdir():
        if nome is None or p.name == nome:
            os.utime(p, (relogio().timestamp(),) * 2)


CSV = b"nome,email,turma\nJoao,joao@escola.example,1C\n"


def test_csv_nao_confirmado_e_apagado_depois_de_1_hora(adm, caminho_banco, relogio):  # noqa: F811
    _enviar_csv(adm, CSV)
    _envelhecer(caminho_banco, relogio)
    relogio.avancar(minutes=59)
    adm.abrir("/painel/sessoes")
    assert len(_pendentes(caminho_banco)) == 1
    relogio.avancar(minutes=6)
    adm.abrir("/painel/sessoes")  # qualquer pedido serve (os notebooks mandam sinal a cada 60 s)
    assert _pendentes(caminho_banco) == []
    adm.abrir("/painel/importar")
    assert "Nenhuma importação aguardando" in adm.enviar("/painel/importar/confirmar").get_data(as_text=True)


def test_confirmar_depois_de_1_hora_e_recusado_mesmo_sem_limpeza_antes(adm, con, caminho_banco, relogio):  # noqa: F811
    _enviar_csv(adm, CSV)
    _envelhecer(caminho_banco, relogio)
    relogio.avancar(minutes=60)
    adm.cliente.application.config["PROXIMA_LIMPEZA_IMPORTACOES"] = relogio() + timedelta(days=1)
    assert "Nenhuma importação aguardando" in adm.enviar("/painel/importar/confirmar").get_data(as_text=True)
    assert con.execute("SELECT 1 FROM alunos WHERE email = 'joao@escola.example'").fetchone() is None


def test_confirmar_no_prazo_funciona_e_nao_deixa_arquivo(adm, con, caminho_banco, relogio):  # noqa: F811
    texto = _enviar_csv(adm, CSV).get_data(as_text=True)
    _envelhecer(caminho_banco, relogio)
    relogio.avancar(minutes=30)
    adm.csrf = re.search(r'name="csrf" value="([^"]+)"', texto).group(1)
    assert "1 aluno(s) novo(s)" in adm.enviar("/painel/importar/confirmar").get_data(as_text=True)
    assert _pendentes(caminho_banco) == []


def test_enviar_outro_csv_descarta_o_anterior_nao_confirmado(adm, caminho_banco):  # noqa: F811
    _enviar_csv(adm, CSV)
    primeiro = _pendentes(caminho_banco)
    _enviar_csv(adm, CSV)
    assert len(_pendentes(caminho_banco)) == 1 and _pendentes(caminho_banco) != primeiro


def test_limpeza_so_toca_no_que_o_painel_gerou(adm, caminho_banco, relogio, tmp_path):  # noqa: F811
    _enviar_csv(adm, CSV)
    pasta = Path(caminho_banco).parent / "importacoes"
    fora = tmp_path / "fora.csv"
    fora.write_text("não mexer")
    (pasta / "lista-da-escola.csv").write_text("não mexer")
    (pasta / ("a" * 32 + ".sqlite3")).write_text("não mexer")
    (pasta / ("b" * 32 + ".csv")).symlink_to(fora)
    (pasta / ("c" * 32 + ".csv")).mkdir()
    _envelhecer(caminho_banco, relogio)
    relogio.avancar(days=400)
    adm.abrir("/painel/login")
    assert _pendentes(caminho_banco) == ["a" * 32 + ".sqlite3", "b" * 32 + ".csv", "c" * 32 + ".csv",
                                         "lista-da-escola.csv"]
    assert fora.read_text() == "não mexer"


def test_registros_nao_sao_apagados_com_o_tempo(com_pin, caminho_banco):
    """Um ano parado, com a limpeza rodando: nenhum registro some."""
    con = com_pin.con
    sessao = com_pin.login().json["sessao_id"]
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao}/encerramento")
    com_pin.nb("POST", "/api/notebook/ocorrencias", {"tipo": "uso_sem_sessao"})
    com_pin.login(email="fora@escola.example")
    tabelas = list(cadeia.CAMPOS) + ["sessoes", "alunos", "turmas", "maquinas", "liberacoes_cadastro"]
    contar = lambda: {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tabelas}  # noqa: E731
    antes, pontas = contar(), {t: cadeia.ponta_da_cadeia(con, t) for t in cadeia.CAMPOS}
    assert all(antes[t] for t in ("registros_sessao", "ocorrencias", "auditoria", "sessoes"))
    for _ in range(13):
        com_pin.relogio.avancar(days=30)
        com_pin.cliente.get("/painel/login")
        com_pin.nb("GET", "/api/notebook/turmas")
    assert contar() == antes
    assert {t: cadeia.ponta_da_cadeia(con, t) for t in cadeia.CAMPOS} == pontas
    assert cadeia.verificar_tudo(con) == []


def test_nenhum_codigo_do_servidor_apaga_registro():
    """Trava: se alguém escrever um DELETE (ou DROP) novo, este teste cobra uma
    decisão. Limpeza de fim de retenção é um processo deliberado, à parte."""
    achados = []
    for arquivo in (RAIZ / "servidor").rglob("*.py"):
        for alvo in re.findall(r"(?:DELETE\s+FROM|DROP\s+TABLE|TRUNCATE|REPLACE\s+INTO)\s+(\w+)",
                               arquivo.read_text(encoding="utf-8"), re.IGNORECASE):
            achados.append((arquivo.name, alvo))
    assert achados == [("regras.py", "turmas")]  # só turma vazia e nunca usada


def test_nenhum_codigo_do_servidor_altera_a_cadeia():
    tabelas = "|".join(cadeia.CAMPOS)
    for arquivo in (RAIZ / "servidor").rglob("*.py"):
        texto = arquivo.read_text(encoding="utf-8")
        assert not re.search(rf"UPDATE\s+({tabelas})\b", texto, re.IGNORECASE), arquivo.name


def test_turma_que_ja_teve_liberacao_nao_e_excluida(con, relogio):
    regras.criar_turma(con, relogio(), SENHA_ADM, "1º DS")
    aluno = regras.criar_aluno(con, relogio(), SENHA_ADM, "Ana", "ana@escola.example", "1º DS")
    professor = con.execute("SELECT id FROM professores").fetchone()["id"]
    regras.liberar_cadastro(con, relogio(), professor, "1º DS")
    regras.alterar_aluno(con, relogio(), SENHA_ADM, aluno, "Ana", "ana@escola.example", "2º B")
    turma_id = regras.buscar_turma(con, "1º DS")["id"]
    assert _codigo(regras.excluir_turma, con, relogio(), SENHA_ADM, turma_id) == "turma_ja_usada"


# ======================================================== desativar aluno

def _desativar(con, relogio, email=BRUNO, ativo=False):
    aluno_id = con.execute("SELECT id FROM alunos WHERE email = ?", (email,)).fetchone()["id"]
    regras.definir_aluno_ativo(con, relogio(), SENHA_ADM, aluno_id, ativo)
    return aluno_id


def test_aluno_desativado_nao_entra_e_o_historico_fica(com_pin):
    con, relogio = com_pin.con, com_pin.relogio
    sessao = com_pin.login().json["sessao_id"]
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao}/encerramento")
    aluno_id = _desativar(con, relogio)
    r = com_pin.login()
    assert r.status_code == 403 and r.json["erro"] == "acesso_nao_autorizado"
    assert r.json == com_pin.login(email="ninguem@escola.example").json  # igual a quem não está na lista
    assert len(regras.acessos_nao_autorizados(con)) == 2  # e a tentativa fica registrada
    # nada foi apagado: cadastro, PIN, sessão e auditoria continuam
    aluno = regras._aluno(con, aluno_id)
    assert (aluno["nome"], aluno["ativo"]) == ("Bruno Exemplo Lima", 0) and aluno["pin_hash"]
    assert com_pin.sessao(sessao)["aluno_id"] == aluno_id
    assert "Bruno Exemplo Lima" in com_pin.auditoria("desativar_aluno")[-1]["alvo"]
    assert cadeia.verificar_tudo(con) == []


def test_desativado_nao_cria_pin(cenario):
    cenario.liberar()
    _desativar(cenario.con, cenario.relogio)
    assert cenario.cadastrar().json["erro"] == "acesso_nao_autorizado"


def test_desativado_com_sessao_aberta_nao_volta_da_tela_bloqueada(com_pin):
    sessao = com_pin.login().json["sessao_id"]
    _desativar(com_pin.con, com_pin.relogio)
    r = com_pin.nb("POST", f"/api/notebook/sessoes/{sessao}/confirmar-pin", {"pin": "1234"})
    assert r.status_code == 403 and "desativado" in r.json["mensagem"]


@pytest.mark.parametrize("pin", [None, "1234"])
def test_desativado_nao_retoma_sessao(com_pin, pin):
    token = "t" * 30
    com_pin.nb("POST", "/api/notebook/login", {"email": BRUNO, "turma": "2B", "pin": "1234", "token_sessao": token})
    com_pin.relogio.avancar(minutes=10)
    regras.encerrar_sessoes_sem_sinal(com_pin.con, com_pin.relogio())
    _desativar(com_pin.con, com_pin.relogio)
    corpo = {"token_sessao": token, "token_novo": "n" * 30, **({"pin": pin} if pin else {})}
    assert com_pin.nb("POST", "/api/notebook/sessoes/retomar", corpo).json["erro"] == "retomada_recusada"
    assert com_pin.con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 1


def test_reativar_devolve_o_acesso_com_o_mesmo_pin(com_pin):
    _desativar(com_pin.con, com_pin.relogio)
    _desativar(com_pin.con, com_pin.relogio, ativo=True)
    assert com_pin.login().status_code == 201
    assert com_pin.auditoria("ativar_aluno")
    antes = len(com_pin.auditoria())
    _desativar(com_pin.con, com_pin.relogio, ativo=True)  # já ativo: nada a fazer
    assert len(com_pin.auditoria()) == antes


def test_desativado_nao_conta_na_turma_nem_na_marca_amarela(con, relogio, cfg, maquina):  # noqa: F811
    _com_pin(con, relogio, cfg)
    _errar_pin(con, relogio, cfg, maquina, 5)
    antes = regras.listar_turmas(con)[0]["alunos"]
    _desativar(con, relogio)
    assert regras.alunos_para_redefinir_pin(con) == []
    assert regras.listar_turmas(con)[0]["alunos"] == antes - 1


def test_importar_nao_reativa_e_avisa(con, relogio):
    _desativar(con, relogio)
    texto = f"nome,email,turma\nBruno Exemplo Lima,{BRUNO},2B\n"
    esperado = [{"nome": "Bruno Exemplo Lima", "email": BRUNO}]
    assert regras.previa_importacao(con, texto)["desativados"] == esperado
    assert regras.importar_alunos(con, relogio(), SENHA_ADM, texto=texto)["desativados"] == esperado
    assert con.execute("SELECT ativo FROM alunos WHERE email = ?", (BRUNO,)).fetchone()[0] == 0


def test_painel_desativa_e_reativa_so_o_adm(adm, app, con):  # noqa: F811
    from tests.conftest import SENHA_PROF
    aluno_id = con.execute("SELECT id FROM alunos WHERE email = ?", (BRUNO,)).fetchone()["id"]
    adm.abrir("/painel/turmas?turma=1")
    texto = adm.enviar(f"/painel/alunos/{aluno_id}/ativo", {"ativo": "0"}).get_data(as_text=True)
    assert "O histórico dele fica" in texto and "Reativar" in texto and '<tr class="inativo">' in texto
    adm.enviar(f"/painel/alunos/{aluno_id}/ativo", {"ativo": "1"})
    assert con.execute("SELECT ativo FROM alunos WHERE id = ?", (aluno_id,)).fetchone()[0] == 1
    assert adm.enviar("/painel/alunos/9999/ativo", {"ativo": "0"}).status_code == 200  # não quebra
    professor = Navegador(app)
    professor.entrar("prof.maria", SENHA_PROF)
    professor.abrir("/painel/turmas?turma=1")
    assert professor.enviar(f"/painel/alunos/{aluno_id}/ativo", {"ativo": "0"}).status_code == 403
