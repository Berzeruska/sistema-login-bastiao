"""Arquitetura online, etapa 6: os documentos dizem o que o programa faz.

Se um valor mudar no código e não no documento (ou o contrário), um teste falha."""

import json
import re
from pathlib import Path

import pytest

from cliente import burla, configuracao as cfg_cliente, nucleo
from servidor import configuracao, limites, painel, regras
from servidor.cli import montar_parser

RAIZ = Path(__file__).resolve().parent.parent
DOCS = {n: (RAIZ / n).read_text(encoding="utf-8")
        for n in ("CLAUDE.md", "docs/ESPECIFICACAO.md", "docs/INSTALACAO.md", "docs/ARQUITETURA_ONLINE.md")}
CLAUDE, ESPEC, INSTALA, ARQ = DOCS.values()
CLAUDE_ATUAL = CLAUDE.split("## Registro de decisões")[0]  # o registro, no fim, é histórico
ATUAIS = {**DOCS, "CLAUDE.md": CLAUDE_ATUAL}


def _liso(texto):
    """Sem negrito e com espaços simples, para procurar frases."""
    return re.sub(r"\s+", " ", texto.replace("**", "")).lower()


# =================================================== limites, explícitos

@pytest.mark.parametrize("nome", ATUAIS)
def test_finalizar_arvore_passa_sem_registro_e_a_defesa_e_a_entrega_fisica(nome):
    texto = _liso(ATUAIS[nome])
    assert "finalizar árvore" in texto
    assert "passa sem registro até o próximo logon" in texto
    assert "entrega física pela operadora" in texto
    # a defesa vem logo depois do limite, e não perdida em outra parte
    trecho = texto[texto.index("passa sem registro até o próximo logon"):][:500]
    assert "entrega física pela operadora" in trecho


@pytest.mark.parametrize("nome", ATUAIS)
def test_impedimento_forte_e_nao_tranca_absoluta(nome):
    texto = _liso(ATUAIS[nome])
    assert "impedimento forte" in texto and "não" in texto and "tranca absoluta" in texto


@pytest.mark.parametrize("nome", ATUAIS)
def test_so_a_tela_principal(nome):
    texto = _liso(ATUAIS[nome])
    assert re.search(r"só (a|na) tela principal", texto)
    assert "segundo monitor" in texto and "projetor" in texto and "por ora" in texto


def test_aviso_de_antivirus_e_smartscreen_antes_do_piloto():
    secao = INSTALA.split("## 6. ")[1].split("## 7. ")[0]
    texto = _liso(secao)
    for trecho in ("antes do piloto", "não tem assinatura digital", "smartscreen", "antivírus", "sha256",
                   "não desative o antivírus", "a cada versão"):
        assert trecho in texto, trecho
    assert "SHA-256" in secao and "publicar-cliente" in secao
    assert "antivírus ou pelo smartscreen" in _liso(ESPEC)  # e é critério de aceite


def test_nenhum_documento_promete_trava_absoluta():
    for nome, texto in ATUAIS.items():
        for promessa in ("impossível de burlar", "não há como contornar", "totalmente seguro", "100% seguro",
                         "impede qualquer"):
            assert promessa not in texto.lower(), (nome, promessa)


# ========================================== nada do modelo antigo sobrou

@pytest.mark.parametrize("nome", ["docs/ESPECIFICACAO.md", "docs/INSTALACAO.md", "CLAUDE.md"])
def test_modelo_antigo_saiu(nome):
    texto = _liso(ATUAIS[nome])
    for antigo in ("linux mint", "só rede interna", "ufw allow from", "fernet", "fila local cifrada", "0.0.0.0",
                   "sala e nome", "nome + sala", "nome, sala", "cadastro-nao-liberado", "bloqueiam por 15",
                   "bloqueados por 15", "desbloqueio offline", "guia em transição", "etapa 6)"):
        assert antigo not in texto, antigo


def test_registro_de_decisoes_foi_preservado():
    registro = CLAUDE.split("## Registro de decisões")[1]
    for trecho in ("2026-11-04: especificação escrita", "2026-11-18: módulo 1.", "2026-11-18: módulo 2.",
                   "2026-11-18: módulo 3.", "2026-11-20 (2ª rodada)", "(etapa 1)", "(etapa 2)", "(etapa 3)",
                   "(etapa 4)", "(etapa 5)", "(etapa 6)"):
        assert trecho in registro, trecho


# ============================================== valores iguais aos do código

def test_tempos_da_especificacao_sao_os_do_codigo():
    texto = _liso(ESPEC)
    assert cfg_cliente.MINUTOS_INATIVIDADE == 5 and "5 minutos sem teclado nem mouse" in texto
    assert cfg_cliente.MINUTOS_MAXIMOS_DE_SESSAO == 50 and "50 minutos depois do login" in texto
    assert nucleo.AVISO_ANTES_DO_FIM.total_seconds() == 60 and "aviso 1 minuto antes" in texto
    assert nucleo.LIMITE_TELA_BLOQUEADA.total_seconds() == 1800 and "30 minutos na tela bloqueada" in texto
    assert (burla.LIMITE_S, burla.TOLERANCIA_S) == (5, 10)
    assert "contínua por 5 segundos" in texto and "10 segundos de tolerância" in texto
    assert configuracao.VIGIA_PADRAO == {"segundos": burla.LIMITE_S, "tolerancia": burla.TOLERANCIA_S}
    assert regras.LIMITE_SEM_SINAL.total_seconds() == 180 and "3 minutos sem sinal" in texto
    assert regras.DURACAO_LIBERACAO.total_seconds() == 1800 and "turma por 30 minutos" in texto
    assert regras.ESPERA_DEPOIS_DE_ERROS.total_seconds() == 30 and regras.MAXIMO_PINS_ERRADOS == 5
    assert "a partir do 5º pin errado seguido" in texto and "30 segundos depois da anterior" in texto
    assert cfg_cliente.ConfiguracaoCliente("", "", "").intervalo_sinal_s == 60 and "a cada 60 segundos" in texto
    assert painel.VALIDADE_IMPORTACAO.total_seconds() == 3600 and "apagado em 1 hora" in texto
    assert regras.LIMITE_DIFERENCA_RELOGIO.total_seconds() == 300 and "acima de 5 minutos" in texto


def test_senhas_e_espera_crescente():
    assert (regras.TAMANHO_MINIMO_SENHA_PROFESSOR, regras.TAMANHO_MINIMO_SENHA_ADM) == (10, 12)
    assert ESPEC.count("(mín. 10)") == 2 and ESPEC.count("(mín. 12)") == 1
    assert (limites.ERROS_SEM_ESPERA, limites.ESPERA_MAXIMA_S) == (10, 30)
    assert "depois de 10 erros seguidos, espera crescente de 1 a 30 segundos" in _liso(ESPEC)


def test_dominio_do_email():
    for texto in (ESPEC, INSTALA, ARQ):
        assert configuracao.DOMINIOS_PADRAO[0] in texto


def test_faixas_e_padroes_do_servidor_json():
    tabela = INSTALA.split("| Campo do `servidor.json`")[1].split("\n\n")[0]
    faixa = configuracao.VIGIA_FAIXA
    assert f"({faixa['segundos'][0]} a {faixa['segundos'][1]})" in tabela
    assert f"({faixa['tolerancia'][0]} a {faixa['tolerancia'][1]})" in tabela
    padrao = limites.LIMITES_PADRAO
    assert all(v.segundos == 60 for v in padrao.values())
    ordem = [padrao[n].pedidos for n in ("maquina", "aluno", "painel_ip", "token_invalido_ip")]
    assert ordem == [30, 20, 60, 120] and "30, 20, 60 e 120 por minuto" in tabela
    for nome in padrao:
        assert f"`{nome}`" in tabela


def test_todo_campo_do_servidor_json_esta_no_guia(tmp_path):
    caminho = tmp_path / "s.json"
    configuracao.gerar_configuracao(caminho, iteracoes_pin=1_000)
    campos = set(json.loads(caminho.read_text())) | {"vigia", "limites"}
    segredos_ou_calibrados = {"pepper", "chave_secreta", "iteracoes_pin"}
    tabela = INSTALA.split("| Campo do `servidor.json`")[1].split("\n\n")[0]
    for campo in campos - segredos_ou_calibrados:
        assert f"`{campo}`" in tabela, campo
    for campo in re.findall(r"^\| `(\w+)`", tabela, re.M):
        assert campo in campos, campo  # e o guia não cita campo que não existe


# ========================================= o que o guia manda fazer existe

def test_comandos_e_opcoes_do_guia_existem():
    escolhas = montar_parser()._subparsers._group_actions[0].choices
    citados = re.findall(r"(?:python|\$PY) -m servidor (?:--(?:banco|config) \S+ )*([a-z][a-z-]+)([^\n`|]*)", INSTALA)
    assert len(citados) >= 12
    for comando, resto in citados:
        assert comando in escolhas, comando
        opcoes = {o for acao in escolhas[comando]._actions for o in acao.option_strings}
        for opcao in re.findall(r"(--[a-z-]+)", resto):
            assert opcao in opcoes, (comando, opcao)


def test_botoes_e_telas_citados_existem_no_painel():
    html = "\n".join(p.read_text(encoding="utf-8") for p in (RAIZ / "servidor" / "templates").rglob("*.html"))
    for rotulo in ("Liberar cadastro de PIN", "Excluir PIN", "Senha mestra", "Verificado", "Turmas e PINs",
                   "Refazer PIN da turma", "Mandar ao login", "MANUTENÇÃO — senha mestra usada",
                   "Professores e operadores", "Importar alunos", "Editar", "Desativar", "Revogar", "Publicar"):
        assert rotulo in INSTALA or rotulo in ESPEC, rotulo
        assert rotulo in html, rotulo
    tela = (RAIZ / "cliente" / "tela.py").read_text(encoding="utf-8")
    assert "Outro aluno" in tela and '"Sair"' in tela and "Control-Shift-F12" not in tela


def test_proxy_do_guia_combina_com_o_programa():
    from servidor.cli import opcoes_do_waitress
    opcoes = opcoes_do_waitress(configuracao.Configuracao(b"", 1, "", ""))
    assert opcoes["trusted_proxy"] == "127.0.0.1" and opcoes["trusted_proxy_headers"] == {
        "x-forwarded-for", "x-forwarded-proto"}
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in INSTALA  # sobrescreve o que o cliente inventar
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in INSTALA
    assert "--host" not in INSTALA  # o padrão (127.0.0.1) é o seguro


def test_o_que_depende_da_etapa_7_esta_marcado():
    assert INSTALA.count("**[etapa 7]**") >= 2  # a publicação do programa já não depende dela (09/12)
    assert "não num VPS real, nem com certificado público" in INSTALA and "ainda não no PythonAnywhere" in INSTALA
    assert "Pedir autorização antes do push" in CLAUDE_ATUAL


def test_dados_reais_so_com_autorizacao_por_escrito():
    for texto in (CLAUDE_ATUAL, ESPEC, INSTALA):
        assert "autorização por escrito" in _liso(texto)


def test_especificacao_nao_diz_que_a_v2_ja_foi_validada():
    assert "ainda precisa ser apresentada ao ti e à direção" in _liso(ESPEC)
    assert "versão validada pelo ti" not in _liso(ESPEC)


def test_links_internos_da_especificacao():
    titulos = {re.sub(r"[^\w\- ]", "", t.lower()).replace(" ", "-") for t in re.findall(r"^#+ (.+)$", ESPEC, re.M)}
    for ancora in re.findall(r"\]\(#([^)]+)\)", ESPEC):
        assert ancora in titulos, ancora
