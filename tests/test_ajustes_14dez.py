"""Lote de 14/12/2026: sessão de 50 min, inatividade de 5 min, botão "Sair",
suspensão, "Crie seu PIN" já preenchido, refazer PIN da turma, mandar ao login,
senha mestra por máquina (sai a senha do dia e o Ctrl+Shift+F12), eventos da
máquina guardados sem internet e "fechado à força" x "desligamento inesperado".

Só dados fictícios. Nenhum teste abre janela."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from cliente import nucleo as N
from cliente import pendentes as P
from cliente import senha_mestra as SM
from servidor import cadeia, regras
from servidor.regras import ADM_AUTENTICADO
from tests.conftest import SENHA_ADM
from tests.test_cliente import amb, entrar  # noqa: F401 (fixture)
from tests.test_painel import Navegador, adm, app, nav, prof  # noqa: F401 (fixtures)

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def mestra_rapida(monkeypatch):
    monkeypatch.setattr(regras, "ITERACOES_SENHA_MESTRA", 100_000)  # o mínimo que o cliente aceita


def _maquina(amb, nome="NB-ESC-01"):
    return amb.con.execute("SELECT * FROM maquinas WHERE nome = ?", (nome,)).fetchone()


def _ultima_sessao(amb):
    return amb.sessoes()[-1]


# ====================================================== 5 min e 50 min

def test_inatividade_agora_e_5_minutos(amb):  # noqa: F811
    entrar(amb)
    amb.plataforma.ocioso = 4 * 60 + 59
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.SESSAO
    amb.plataforma.ocioso = 5 * 60
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.TELA_APAGADA  # pede só o PIN do mesmo aluno
    amb.plataforma.ocioso = 0
    assert amb.nucleo.voltar_da_tela_apagada("1234").ok and amb.nucleo.modo == N.SESSAO


def test_50_minutos_pede_login_completo_com_aviso_1_minuto_antes(amb):  # noqa: F811
    entrar(amb)
    eventos = []
    for _ in range(49):
        amb.passar_minutos(1)
    while not amb.nucleo.eventos.empty():
        eventos.append(amb.nucleo.eventos.get_nowait())
    assert (N.AVISO_TEMPO, N.FALTA_UM_MINUTO) in eventos and amb.nucleo.modo == N.SESSAO
    amb.passar_minutos(1)
    assert amb.nucleo.modo == N.LOGIN and amb.nucleo.sessao_atual() is None
    amb.avancar(seconds=1)  # sobe o encerramento
    sessao = _ultima_sessao(amb)
    assert sessao["tipo_encerramento"] == "normal" and sessao["motivo_encerramento"] == regras.MOTIVO_TEMPO_MAXIMO
    # Qualquer aluno entra, inclusive o mesmo.
    assert entrar(amb).ok and amb.nucleo.modo == N.SESSAO
    assert len(amb.sessoes()) == 2


def test_50_minutos_com_a_tela_bloqueada_fecha_na_hora_do_bloqueio(amb):  # noqa: F811
    entrar(amb)
    amb.passar_minutos(40)
    amb.plataforma.ocioso = 5 * 60
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.TELA_APAGADA
    bloqueada_em = amb.nucleo.arm.estado("bloqueada_em")
    amb.passar_minutos(10)
    assert amb.nucleo.modo == N.LOGIN
    amb.plataforma.ocioso = 0
    amb.avancar(seconds=1)
    sessao = _ultima_sessao(amb)
    assert sessao["tipo_encerramento"] == "inatividade"
    assert datetime.fromisoformat(sessao["saida"]) <= bloqueada_em.astimezone(timezone.utc) + timedelta(seconds=1)


def test_outro_aluno_e_sair_continuam_e_a_tela_tem_o_botao_sair(amb):  # noqa: F811
    entrar(amb)
    amb.nucleo.outro_aluno()  # é o que o botão "Sair" chama, durante a sessão
    assert amb.nucleo.modo == N.LOGIN
    assert _ultima_sessao(amb)["motivo_encerramento"] == regras.MOTIVO_NORMAL
    tela = (RAIZ / "cliente" / "tela.py").read_text(encoding="utf-8")
    assert 'text="Sair", command=self._outro_aluno' in tela and '"Outro aluno"' in tela


def test_volta_da_suspensao_pede_o_pin(amb):  # noqa: F811
    entrar(amb)
    amb.nucleo.vigiar()
    amb.relogio.avancar(minutes=3)  # notebook suspenso: o relógio pulou entre duas voltas da sentinela
    amb.plataforma.ocioso = 0       # (a conta do Windows pode não ver o tempo parado)
    amb.nucleo.vigiar()
    amb.nucleo.ciclo()
    assert amb.nucleo.modo == N.TELA_APAGADA


def test_tela_do_windows_bloqueada_ou_outro_usuario_pede_o_pin(amb):  # noqa: F811
    entrar(amb)
    amb.plataforma.bloqueada = True  # Win+L, ou troca para outro usuário do Windows
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.TELA_APAGADA


# ============================================================ PIN

def test_pin_excluido_leva_direto_a_crie_seu_pin(amb):  # noqa: F811
    aluno = amb.con.execute("SELECT id FROM alunos WHERE email = 'bruno.lima@escola.example'").fetchone()["id"]
    regras.apagar_pin(amb.con, amb.relogio(), None, aluno)
    r = entrar(amb)
    assert not r.ok and r.criar_pin
    assert amb.nucleo.primeiro_acesso("2º B", "bruno.lima@escola.example", "5678", "5678").ok
    tela = (RAIZ / "cliente" / "tela.py").read_text(encoding="utf-8")
    assert "if r.criar_pin:" in tela and "self.pa_turma.escolher(turma)" in tela  # já preenchido


def test_refazer_pin_da_turma_exclui_todos_e_so_dela(amb):  # noqa: F811
    con = amb.con
    turma = con.execute("SELECT id FROM turmas WHERE nome = '2º B'").fetchone()["id"]
    excluidos = regras.refazer_pin_da_turma(con, amb.relogio(), ADM_AUTENTICADO, turma)
    assert excluidos == 2  # Bruno e Ana tinham PIN
    assert regras.quantos_com_pin(con, turma) == 0
    assert not entrar(amb).ok and entrar(amb).criar_pin
    assert not entrar(amb, email="ana.ficticia@escola.example", pin="4321").ok
    assert amb.nucleo.primeiro_acesso("2º B", "ana.ficticia@escola.example", "1111", "1111").ok
    auditoria = con.execute("SELECT acao, detalhes FROM auditoria WHERE acao IN ('apagar_pin', 'refazer_pin_da_turma') "
                            "ORDER BY id").fetchall()
    assert [a["acao"] for a in auditoria] == ["apagar_pin", "apagar_pin", "refazer_pin_da_turma"]
    assert json.loads(auditoria[-1]["detalhes"]) == {"pins_excluidos": 2}
    assert cadeia.verificar_tudo(con) == []


def test_refazer_pin_da_turma_exige_o_adm(amb):  # noqa: F811
    with pytest.raises(regras.ErroRegra):
        regras.refazer_pin_da_turma(amb.con, amb.relogio(), "senha-errada", 1)


def test_painel_refazer_pin_pede_confirmacao_com_turma_e_contagem(adm, con, relogio, cfg):  # noqa: F811
    turma = con.execute("SELECT id FROM turmas WHERE nome = '2º B'").fetchone()["id"]
    regras.liberar_cadastro(con, relogio(), None, "2º B")
    for email, pin in (("bruno.lima@escola.example", "1234"), ("ana.ficticia@escola.example", "4321")):
        regras.cadastrar_pin(con, relogio(), cfg, email, "2º B", pin, pin)
    assert "Refazer PIN da turma" in adm.texto(f"/painel/turmas?turma={turma}")
    pergunta = adm.texto(f"/painel/turmas/{turma}/refazer-pin")
    assert "Refazer o PIN dos 2 alunos do 2º B?" in pergunta
    adm.enviar(f"/painel/turmas/{turma}/refazer-pin", {})  # sem o "confirmado": nada muda
    assert regras.quantos_com_pin(con, turma) == 2
    texto = adm.enviar(f"/painel/turmas/{turma}/refazer-pin", {"confirmado": "sim"}).get_data(as_text=True)
    assert "PIN de 2 aluno(s) da turma 2º B excluído" in texto
    assert regras.quantos_com_pin(con, turma) == 0


def test_professor_nao_refaz_o_pin_da_turma(prof, con):  # noqa: F811
    turma = con.execute("SELECT id FROM turmas WHERE nome = '2º B'").fetchone()["id"]
    assert "Refazer PIN da turma" not in prof.texto(f"/painel/turmas?turma={turma}")
    assert prof.cliente.get(f"/painel/turmas/{turma}/refazer-pin").status_code == 403
    assert prof.enviar(f"/painel/turmas/{turma}/refazer-pin", {"confirmado": "sim"}, seguir=False).status_code == 403


# ===================================================== mandar ao login

def test_mandar_todos_ao_login_encerra_a_sessao_no_minuto_seguinte(amb):  # noqa: F811
    amb.avancar(seconds=1)  # o notebook vê a ordem atual (referência)
    entrar(amb)
    prof_id = amb.con.execute("SELECT id FROM professores WHERE usuario = 'prof.maria'").fetchone()["id"]
    regras.mandar_ao_login(amb.con, amb.relogio(), prof_id)
    amb.avancar(seconds=30)
    assert amb.nucleo.modo == N.SESSAO  # ainda não consultou
    amb.avancar(seconds=31)
    assert amb.nucleo.modo == N.LOGIN
    amb.avancar(seconds=1)
    assert _ultima_sessao(amb)["motivo_encerramento"] == regras.MOTIVO_PELO_PAINEL
    assert entrar(amb).ok  # pode entrar de novo logo depois
    acao = amb.con.execute("SELECT * FROM auditoria WHERE acao = 'mandar_ao_login'").fetchone()
    assert (acao["ator_tipo"], acao["alvo"]) == ("professor", "maquinas:todas")


def test_ordem_para_outro_notebook_nao_afeta_este(amb):  # noqa: F811
    amb.avancar(seconds=1)
    entrar(amb)
    regras.mandar_ao_login(amb.con, amb.relogio(), None, "NB-ESC-02")
    amb.passar_minutos(2)
    assert amb.nucleo.modo == N.SESSAO
    regras.mandar_ao_login(amb.con, amb.relogio(), None, "NB-ESC-01")
    amb.passar_minutos(2)
    assert amb.nucleo.modo == N.LOGIN


def test_ordem_dada_antes_de_o_programa_abrir_nao_vale(amb):  # noqa: F811
    regras.mandar_ao_login(amb.con, amb.relogio(), None)
    amb.nucleo = amb.novo_nucleo()
    amb.avancar(seconds=1)
    entrar(amb)
    amb.passar_minutos(2)
    assert amb.nucleo.modo == N.SESSAO


def test_operador_nao_manda_ao_login(amb):  # noqa: F811
    operador = regras.criar_professor(amb.con, amb.relogio(), SENHA_ADM, "op.lia", "Lia", "senha-operador-1",
                                      papel="operador")
    with pytest.raises(regras.ErroRegra):
        regras.mandar_ao_login(amb.con, amb.relogio(), operador)


def test_painel_mandar_ao_login_para_adm_e_professor(prof, con):  # noqa: F811
    regras.registrar_maquina(con, datetime(2026, 11, 18, 11, tzinfo=timezone.utc), SENHA_ADM, "NB-ESC-09", "09")
    texto = prof.texto("/painel/turmas")
    assert "Mandar TODOS os notebooks ao login" in texto and "nº 09 — NB-ESC-09" in texto
    resposta = prof.enviar("/painel/mandar-ao-login", {"maquina": "NB-ESC-09"}).get_data(as_text=True)
    assert "O notebook NB-ESC-09 vão ao login" in resposta or "NB-ESC-09" in resposta
    maquina = con.execute("SELECT * FROM maquinas WHERE nome = 'NB-ESC-09'").fetchone()
    assert regras.ordem_login(con, maquina) == 1


# ======================================================== senha mestra

def test_senha_mestra_e_por_maquina_e_o_notebook_so_guarda_a_impressao(amb):  # noqa: F811
    chave = amb.cfg_servidor.chave_secreta
    um, dois = _maquina(amb)["id"], _maquina(amb, "NB-ESC-02")["id"]
    assert regras.senha_mestra(chave, um, 0) != regras.senha_mestra(chave, dois, 0)
    assert regras.senha_mestra(chave, um, 0) != regras.senha_mestra(chave, um, 1)
    amb.avancar(seconds=1)  # consulta do minuto: recebe a impressão
    guardada = amb.nucleo.senha_mestra
    assert guardada["geracao"] == 0 and guardada["impressao"].startswith("pbkdf2_sha256$")
    senha = regras.senha_mestra(chave, um, 0)
    assert senha not in json.dumps(guardada) and senha.replace("-", "") not in json.dumps(guardada)
    assert SM.conferir(senha.lower().replace("-", " "), guardada)  # aceita minúscula e espaço
    assert not SM.conferir(regras.senha_mestra(chave, dois, 0), guardada)  # a de outro notebook não serve


def test_senha_mestra_funciona_sem_internet_e_vira_manutencao(amb):  # noqa: F811
    chave, maquina = amb.cfg_servidor.chave_secreta, _maquina(amb)
    amb.avancar(seconds=1)
    entrar(amb)
    amb.plataforma.ocioso = 5 * 60
    amb.avancar(seconds=1)
    amb.cair_rede()
    assert not amb.nucleo.voltar_da_tela_apagada("ZZZZZ-ZZZZZ").ok
    r = amb.nucleo.voltar_da_tela_apagada(regras.senha_mestra(chave, maquina["id"], 0))
    assert r.ok and amb.nucleo.saida_autorizada  # fecha agora; a vigia não reabre
    assert [i["tipo"] for i in amb.nucleo.pendentes.itens()] == ["senha_mestra_usada"]
    # A internet volta (no próximo logon): sobe como MANUTENÇÃO e a senha muda.
    amb.voltar_rede()
    amb.nucleo.enviar_fila()
    amb.nucleo.enviar_pendentes()
    assert len(amb.nucleo.pendentes) == 0
    ocorrencia = amb.con.execute("SELECT * FROM ocorrencias WHERE tipo = 'senha_mestra_usada'").fetchone()
    assert ocorrencia is not None and regras.severidade_da_ocorrencia("senha_mestra_usada") == "manutencao"
    assert regras.burlas_nao_verificadas(amb.con) == 0  # nunca vermelho
    assert regras.geracao_da_senha_mestra(amb.con, maquina["id"]) == 1
    # O próximo programa recebe a impressão nova; a senha usada não vale mais.
    amb.nucleo = amb.novo_nucleo()
    amb.avancar(seconds=1)
    assert amb.nucleo.senha_mestra["geracao"] == 1
    assert not amb.nucleo.entrar("", "", regras.senha_mestra(chave, maquina["id"], 0)).ok
    assert amb.nucleo.entrar("", "", regras.senha_mestra(chave, maquina["id"], 1)).ok


def test_senha_mestra_errada_5_vezes_espera_30_s(amb):  # noqa: F811
    amb.avancar(seconds=1)
    for _ in range(5):
        assert not amb.nucleo.entrar("", "", "AAAAA-AAAAA").ok
    r = amb.nucleo.entrar("", "", regras.senha_mestra(amb.cfg_servidor.chave_secreta, _maquina(amb)["id"], 0))
    assert not r.ok and r.segundos_espera == 30
    amb.relogio.avancar(seconds=30)
    assert amb.nucleo.entrar("", "", regras.senha_mestra(amb.cfg_servidor.chave_secreta,
                                                         _maquina(amb)["id"], 0)).ok


def test_sem_ter_recebido_a_impressao_a_senha_mestra_nao_abre(amb):  # noqa: F811
    amb.nucleo = amb.novo_nucleo()  # recém-instalado, ainda sem a impressão
    amb.cair_rede()
    r = amb.nucleo.entrar("", "", regras.senha_mestra(amb.cfg_servidor.chave_secreta, _maquina(amb)["id"], 0))
    assert not r.ok and r.mensagem == N.SEM_SENHA_MESTRA


def test_aviso_repetido_nao_troca_a_senha_duas_vezes(amb):  # noqa: F811
    maquina = _maquina(amb)
    for _ in range(2):
        regras.registrar_ocorrencia_do_cliente(amb.con, amb.relogio(), maquina, "senha_mestra_usada",
                                               regras.Momento(amb.relogio()), None, {"geracao": 0})
    assert regras.geracao_da_senha_mestra(amb.con, maquina["id"]) == 1


def test_impressao_guardada_no_cliente_json(tmp_path):
    from cliente.configuracao import ConfiguracaoCliente, carregar, gravar, gravar_senha_mestra
    caminho = tmp_path / "cliente.json"
    cfg = ConfiguracaoCliente("https://x.example", "01", "t" * 30)
    gravar(caminho, cfg)
    impressao = regras.impressao_da_senha_mestra("chave-de-teste", 1, 0)
    assert gravar_senha_mestra(caminho, cfg, {"geracao": 0, "impressao": impressao})
    assert carregar(caminho).senha_mestra == {"geracao": 0, "impressao": impressao}
    assert SM.conferir(regras.senha_mestra("chave-de-teste", 1, 0), carregar(caminho).senha_mestra)
    dados = json.loads(caminho.read_text())
    dados["senha_mestra"] = {"geracao": 0, "impressao": "pbkdf2_sha256$1$aa$bb"}  # mexido: ignora
    caminho.write_text(json.dumps(dados))
    assert carregar(caminho).senha_mestra is None


def test_painel_mostra_numero_e_senha_mestra_e_os_usos(adm, con, relogio, cfg):  # noqa: F811
    regras.registrar_maquina(con, relogio(), SENHA_ADM, "NB-ESC-07", "07")
    maquina = con.execute("SELECT * FROM maquinas WHERE nome = 'NB-ESC-07'").fetchone()
    texto = adm.texto("/painel/maquinas")
    assert "Senha mestra de cada notebook" in texto and regras.senha_mestra(cfg.chave_secreta, maquina["id"], 0) in texto
    assert "Senha do dia" not in texto
    regras.registrar_ocorrencia_do_cliente(con, relogio(), maquina, "senha_mestra_usada", regras.Momento(relogio()),
                                           None, {"geracao": 0})
    texto = adm.texto("/painel/maquinas")
    assert "MANUTENÇÃO — senha mestra usada" in texto
    assert regras.senha_mestra(cfg.chave_secreta, maquina["id"], 1) in texto  # já trocou


def test_professor_nao_ve_as_senhas_mestras(prof):  # noqa: F811
    assert prof.cliente.get("/painel/maquinas").status_code == 403


def test_saiu_a_senha_do_dia(amb):  # noqa: F811
    assert not hasattr(regras, "senha_do_dia") and not hasattr(regras, "desbloqueio_maquina_pelo_adm")
    assert not hasattr(amb.nucleo, "entrar_com_senha_do_dia")


# ============================================== pendentes e fechado à força

def test_pendentes_sem_dado_de_aluno_e_com_teto(tmp_path):
    agora = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
    pendentes = P.Pendentes(tmp_path, relogio=lambda: agora)
    pendentes.adicionar("senha_mestra_usada", agora, {"geracao": 0})
    arquivo = next((tmp_path / "pendentes").glob("*.json"))
    assert set(json.loads(arquivo.read_text())) == {"id", "tipo", "hora", "detalhes"}
    for i in range(250):
        pendentes.adicionar("desligamento_inesperado", agora + timedelta(seconds=i))
    assert len(pendentes) == P.TETO_DE_ITENS
    depois = P.Pendentes(tmp_path, relogio=lambda: agora + timedelta(days=8))
    depois.adicionar("fechado_a_forca", agora + timedelta(days=8))
    assert [i["tipo"] for i in depois.itens()] == ["fechado_a_forca"]  # mais de 7 dias saem


def test_cliente_nao_grava_dado_de_aluno_nos_pendentes(amb, tmp_path):  # noqa: F811
    amb.nucleo.pendentes = P.Pendentes(tmp_path / "local")
    amb.avancar(seconds=1)
    entrar(amb)
    amb.cair_rede()
    amb.nucleo.voltar_da_tela_apagada("x")  # nada
    amb.nucleo.entrar("", "", regras.senha_mestra(amb.cfg_servidor.chave_secreta, _maquina(amb)["id"], 0))
    texto = "".join(a.read_text() for a in (tmp_path / "local").rglob("*.json"))
    for dado in ("bruno", "Bruno", "2º B", "1234", "escola.example"):
        assert dado not in texto, dado


BOOT_ANTIGO = datetime(2026, 12, 14, 7, tzinfo=timezone.utc)
MARCA = {"desde": "2026-12-14T10:00:00+00:00"}
BOOT_NOVO = datetime(2026, 12, 14, 11, tzinfo=timezone.utc)


@pytest.mark.parametrize("marca,boot,eventos,esperado", [
    (None, BOOT_NOVO, False, None),                               # terminou direito
    (MARCA, BOOT_ANTIGO, None, P.FECHADO_A_FORCA),                # mesmo boot: morto com o PC ligado
    (MARCA, BOOT_NOVO, True, P.DESLIGAMENTO_INESPERADO),          # o Windows registrou a queda
    (MARCA, BOOT_NOVO, False, P.FECHADO_A_FORCA),                 # reiniciou direito, mas o Bastião já estava morto
    (MARCA, BOOT_NOVO, None, P.DESLIGAMENTO_INESPERADO),          # não deu para ler os eventos: nunca acusa
    (MARCA, None, None, P.DESLIGAMENTO_INESPERADO),
    ({"desde": "lixo"}, BOOT_ANTIGO, False, P.DESLIGAMENTO_INESPERADO),
])
def test_separa_fechado_a_forca_de_desligamento_inesperado(marca, boot, eventos, esperado):
    assert P.avaliar_encerramento_anterior(marca, boot, lambda desde: eventos) == esperado


def test_a_vigia_confere_e_marca_mas_a_vigia_reaberta_nao_acusa(tmp_path):
    from cliente.plataforma import PlataformaFalsa
    from cliente.principal import conferir_encerramento_anterior
    plataforma = PlataformaFalsa()
    plataforma.boot, plataforma.inesperado = datetime(2026, 1, 1, tzinfo=timezone.utc), False
    pendentes = P.Pendentes(tmp_path)
    assert conferir_encerramento_anterior(pendentes, plataforma, adotando=False) is None  # primeira vez
    assert pendentes.marca() is not None
    assert conferir_encerramento_anterior(pendentes, plataforma, adotando=True) is None  # só a vigia caiu
    assert conferir_encerramento_anterior(pendentes, plataforma, adotando=False) == P.FECHADO_A_FORCA
    pendentes.limpar_rodando()  # saída autorizada ou Windows desligando
    assert conferir_encerramento_anterior(pendentes, plataforma, adotando=False) is None
    assert [i["tipo"] for i in pendentes.itens()] == [P.FECHADO_A_FORCA]


def test_fechado_a_forca_e_burla_e_desligamento_inesperado_nao(amb):  # noqa: F811
    amb.nucleo.pendentes.adicionar(P.FECHADO_A_FORCA, amb.relogio())
    amb.nucleo.pendentes.adicionar(P.DESLIGAMENTO_INESPERADO, amb.relogio())
    amb.avancar(seconds=11)  # confere os pendentes a cada 10 s
    assert len(amb.nucleo.pendentes) == 0
    assert sorted(amb.ocorrencias()) == ["desligamento_inesperado", "fechado_a_forca"]
    assert regras.burlas_nao_verificadas(amb.con) == 1
    assert "fechado à força" in amb.nucleo.aviso_atual()


def test_item_repetido_nao_duplica_no_site(amb):  # noqa: F811
    item = amb.nucleo.pendentes.adicionar(P.DESLIGAMENTO_INESPERADO, amb.relogio())
    amb.avancar(seconds=1)
    amb.nucleo.pendentes._memoria[item["id"]] = item  # a confirmação se perdeu: manda de novo
    amb.nucleo.enviar_pendentes()
    assert amb.ocorrencias() == ["desligamento_inesperado"]
