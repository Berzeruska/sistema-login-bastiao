"""Arquitetura online, etapa 5: a trava que relança sozinha e a BURLA DO LOGIN
só com uso contínuo.

Nenhum teste abre janela: a tela é um dublê, ou um processo que só dorme."""

import itertools
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from cliente import nucleo as N
from cliente import vigia as V
from cliente.burla import FORA, INCERTA, NA_FRENTE, DetectorDeUso, classificar_tela, na_faixa
from cliente.plataforma import PlataformaFalsa
from cliente.trava import reforcar_trava
from servidor import configuracao, regras
from servidor.configuracao import ErroConfiguracao
from tests.conftest import SENHA_ADM
from tests.test_ajustes_20nov import JanelaDeMentira
from tests.test_cliente import InterfaceFalsa, amb, entrar  # noqa: F401 (amb é fixture)

RAIZ = Path(__file__).resolve().parent.parent


# ================================================ a conta da burla (burla.py)

def _olhar(detector, segundos, situacao=FORA, ocioso=0.2, inicio=0.0):
    """Uma olhada por segundo; devolve os segundos em que marcou."""
    return [t for t in range(int(inicio), int(inicio) + segundos)
            if detector.observar(float(t), situacao, ocioso) is not None]


def _pronto():
    """Um detector já fora da tolerância (o relógio dele está em 11)."""
    detector = DetectorDeUso()
    detector.abriu(0.0)
    assert _olhar(detector, 11, NA_FRENTE) == []
    return detector


def test_uso_continuo_por_mais_de_5_s_marca():
    assert _olhar(_pronto(), 30, inicio=11)[0] == 16  # 1º toque em 11; 5 s depois


@pytest.mark.parametrize("segundos", [1, 2, 3, 4, 5])
def test_menos_que_isso_nao_marca(segundos):
    detector = _pronto()
    assert _olhar(detector, segundos, inicio=11) == []
    assert _olhar(detector, 5, NA_FRENTE, inicio=11 + segundos) == []


def test_janela_que_aparece_e_some_repetidas_vezes_nao_soma():
    detector, marcas, t = _pronto(), [], 11
    for _ in range(50):
        marcas += _olhar(detector, 4, FORA, inicio=t)
        marcas += _olhar(detector, 1, NA_FRENTE, inicio=t + 4)
        t += 5
    assert marcas == []


def test_tela_fora_da_frente_sem_ninguem_mexer_nunca_marca():
    assert _olhar(_pronto(), 600, FORA, ocioso=30, inicio=11) == []


def test_digitou_antes_de_a_tela_perder_a_frente_nao_conta():
    """Um aviso do Windows aparece logo depois de alguém digitar: o último toque foi antes."""
    detector = _pronto()
    assert [t for t in range(11, 60) if detector.observar(float(t), FORA, t - 10.5 + 1) is not None] == []


def test_toques_soltos_nao_sao_uso_continuo():
    detector = _pronto()  # um toque a cada 5 s
    assert [t for t in range(11, 300)
            if detector.observar(float(t), FORA, 0.2 if t % 5 == 0 else t % 5) is not None] == []


def test_pausas_curtas_nao_escondem_o_uso():
    detector = _pronto()  # mexe, para 1 s, mexe...
    assert [t for t in range(11, 40) if detector.observar(float(t), FORA, 0.2 if t % 2 else 1.6) is not None]


@pytest.mark.parametrize("situacao", [NA_FRENTE, INCERTA])
def test_na_duvida_nao_marca(situacao):
    assert _olhar(_pronto(), 600, situacao, inicio=11) == []


def test_uma_leitura_incerta_no_meio_recomeca_a_conta():
    detector = _pronto()
    assert _olhar(detector, 4, inicio=11) == []
    detector.observar(15.0, INCERTA, 0.2)
    assert _olhar(detector, 5, inicio=16) == []


def test_tolerancia_ao_abrir():
    detector = DetectorDeUso()
    detector.abriu(0.0)
    assert _olhar(detector, 15) == []          # 0 a 14: os 10 s de tolerância não contam para o uso
    assert _olhar(detector, 5, inicio=15) == [15]


def test_notebook_que_dormiu_ou_travou_recomeca_a_conta():
    detector = _pronto()
    assert _olhar(detector, 4, inicio=11) == []
    assert detector.observar(500.0, FORA, 0.2) is None
    assert detector.observar(100.0, FORA, 0.2) is None  # relógio para trás também não


@pytest.mark.parametrize("limite", [3, 5, 20])
def test_limite_configuravel(limite):
    detector = _pronto()
    detector.limite_s = limite
    assert _olhar(detector, 60, inicio=11)[0] == 11 + limite


# --------------------------------------------------- onde está a tela

@pytest.mark.parametrize("frente,ponto,esperado", [
    (1, 1, NA_FRENTE), (1, 9, NA_FRENTE),   # nossa janela em primeiro plano
    (9, 1, NA_FRENTE),                      # outro programa com o foco, mas escondido atrás da nossa tela
    (9, 9, FORA),                           # outra janela em primeiro plano e à vista
    (9, 5, INCERTA), (9, None, INCERTA), (None, 9, INCERTA), (None, None, INCERTA),
])
def test_classificacao_da_tela(frente, ponto, esperado):
    assert classificar_tela(1, frente, ponto) == esperado


# ==================================================== no cliente de verdade

def test_relancar_nunca_gera_burla(amb):
    """Fechar a tela 100 vezes, com a máquina em uso o tempo todo."""
    for _ in range(100):
        amb.nucleo = amb.novo_nucleo()
        amb.nucleo.iniciar()
        amb.usar(3)  # até a tela nova voltar, o desktop aparece
    assert amb.ocorrencias() == [] and regras.burlas_nao_verificadas(amb.con) == 0


def test_tela_que_volta_da_sessao_tem_tolerancia(amb):
    amb.passar_da_tolerancia()
    entrar(amb)
    amb.usar(30)
    amb.nucleo.outro_aluno()  # a tela volta enquanto o aluno ainda mexe em outra janela
    amb.usar(9)
    assert amb.ocorrencias() == []


def test_relock_por_cima_de_outro_programa_com_foco_nao_e_burla(amb):
    """O Windows pode deixar o foco no programa que ficou atrás da tela."""
    entrar(amb)
    amb.plataforma.ocioso = 300
    amb.avancar(seconds=1)
    amb.usar(120, tela=classificar_tela(1, 9, 1))
    assert amb.ocorrencias() == []


def test_janela_escondida_sozinha_nao_marca_na_hora(amb):
    amb.passar_da_tolerancia()
    amb.usar(3)
    amb.usar(10, tela=NA_FRENTE)
    assert amb.ocorrencias() == []
    assert not hasattr(amb.nucleo, "janela_contornada")


def test_deteccao_nao_depende_da_rede(amb):
    """Com o ciclo preso num timeout, a sentinela continua olhando."""
    amb.passar_da_tolerancia()
    amb.cair_rede()
    solto, preso = threading.Event(), threading.Event()

    def ciclo_preso():
        with amb.nucleo._trava:
            preso.set()
            solto.wait(10)
    fio = threading.Thread(target=ciclo_preso)
    fio.start()
    preso.wait(5)
    amb.usar(7, ciclo=False)
    assert [i["dados"]["tipo_ocorrencia"] for i in amb.nucleo.arm.itens()] == ["uso_sem_sessao"]
    solto.set()
    fio.join()
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert amb.ocorrencias() == ["uso_sem_sessao"]  # subiu quando a rede voltou


def test_sentinela_roda_uma_vez_por_segundo_e_nao_morre():
    chamadas = []

    class Nucleo:
        def vigiar(self):
            chamadas.append(1)
            raise RuntimeError("erro qualquer")
    sentinela = N.Sentinela(Nucleo(), intervalo_s=0.01)
    sentinela.start()
    time.sleep(0.2)
    sentinela.parar.set()
    sentinela.join(2)
    assert len(chamadas) > 3


# ------------------------------------------------------- desligamento

def test_desligamento_cancelado_nao_abre_a_trava_nem_desliga_a_vigilancia(amb):
    """Começar a desligar e cancelar não pode ser um jeito de contornar."""
    amb.passar_da_tolerancia()
    amb.plataforma.ao_desligar(amb.nucleo.desligamento_comecou, amb.nucleo.desligamento,
                               amb.nucleo.desligamento_cancelado)
    amb.plataforma.simular_desligamento(cancelar=True)
    assert amb.nucleo.modo == N.LOGIN and not amb.nucleo.desligando()
    amb.passar_da_tolerancia()
    amb.usar(7)
    assert amb.ocorrencias() == ["uso_sem_sessao"]


def test_desligamento_cancelado_nao_derruba_a_sessao(amb):
    entrar(amb)
    amb.nucleo.desligamento_comecou()
    amb.nucleo.desligamento_cancelado()
    assert amb.nucleo.modo == N.SESSAO and amb.sessoes()[0]["saida"] is None


def test_desligamento_que_nunca_se_conclui_deixa_de_valer(amb):
    amb.passar_da_tolerancia()
    amb.nucleo.desligamento_comecou()  # e nem confirma nem cancela
    amb.usar(59)
    assert amb.ocorrencias() == []
    amb.usar(1 + 10 + 7)
    assert amb.ocorrencias() == ["uso_sem_sessao"]


def test_desligamento_confirmado_encerra_a_sessao(amb):
    entrar(amb)
    amb.plataforma.ao_desligar(amb.nucleo.desligamento_comecou, amb.nucleo.desligamento,
                               amb.nucleo.desligamento_cancelado)
    amb.plataforma.simular_desligamento()
    assert amb.sessoes()[0]["tipo_encerramento"] == "normal"


# ------------------------------------------------------- configurável

def test_notebook_recebe_a_configuracao_do_site(amb):
    assert (amb.nucleo.detector.limite_s, amb.nucleo.detector.tolerancia_s) == (5, 10)
    amb.nucleo._atualizar_turmas()
    real = amb.nucleo.servidor.pedir

    def pedir(metodo, caminho, corpo=None):
        resposta = real(metodo, caminho, corpo)
        if "/turmas" in caminho:
            resposta.dados["vigia"] = {"segundos": 8, "tolerancia": 20}
        return resposta
    amb.nucleo.servidor.pedir = pedir
    amb.avancar(minutes=30)
    assert (amb.nucleo.detector.limite_s, amb.nucleo.detector.tolerancia_s) == (8, 20)


@pytest.mark.parametrize("valor,esperado", [(8, 8), (0, 3), (-5, 3), (10**9, 60), ("8", 5), (None, 5), (True, 5),
                                            (7.5, 5)])
def test_valor_absurdo_nao_desliga_a_deteccao(valor, esperado):
    assert na_faixa(valor, (3, 60), 5) == esperado


def _config(tmp_path, vigia):
    caminho = tmp_path / "servidor.json"
    configuracao.gerar_configuracao(caminho, iteracoes_pin=1_000)
    caminho.write_text(json.dumps({**json.loads(caminho.read_text()), "vigia": vigia}))
    return configuracao.carregar_configuracao(caminho)


def test_configuracao_da_vigia_no_servidor(tmp_path):
    assert _config(tmp_path, None).vigia_valida() == {"segundos": 5, "tolerancia": 10}
    (tmp_path / "servidor.json").unlink()
    assert _config(tmp_path, {"segundos": 8}).vigia_valida() == {"segundos": 8, "tolerancia": 10}


@pytest.mark.parametrize("vigia", [[], {"x": 1}, {"segundos": 1}, {"segundos": 61}, {"segundos": "5"},
                                   {"segundos": True}, {"tolerancia": 0}])
def test_configuracao_invalida_da_vigia_nao_sobe(tmp_path, vigia):
    with pytest.raises(ErroConfiguracao):
        _config(tmp_path, vigia)


# ========================================================== a vigia (dublê)

class Processo:
    _pids = itertools.count(1000)

    def __init__(self, argumentos=()):
        self.argumentos, self.pid, self.saida = list(argumentos), next(self._pids), None

    def codigo(self):
        return self.saida


class ProcessosFalsos:
    def __init__(self):
        self.abertos, self.adotados, self.falhas = [], {}, 0

    def iniciar(self, argumentos):
        if self.falhas:
            self.falhas -= 1
            raise OSError("sem memória")
        self.abertos.append(Processo(argumentos))
        return self.abertos[-1]

    def adotar(self, pid):
        return self.adotados.setdefault(pid, Processo())


class Cena:
    """Roda a vigia com um relógio falso; `roteiro` decide o que acontece a cada passo."""

    def __init__(self, roteiro):
        self.t, self.esperas, self.roteiro = 0.0, [], roteiro
        self.processos = ProcessosFalsos()
        self.vigia = V.Vigia(self.processos, "c.json", meu_pid=42, relogio=lambda: self.t, dormir=self.dormir)

    def dormir(self, segundos):
        self.t += segundos
        self.esperas.append(segundos)
        assert self.t < 10_000, "a vigia não terminou"
        self.roteiro(self)

    @property
    def tela(self):
        return self.processos.abertos[-1]


def _fechar_apos(quantas, intervalo=10.0):
    """Mata a tela `quantas` vezes, a cada `intervalo` s; depois o adm fecha."""
    estado = {"proxima": intervalo, "mortes": 0}

    def roteiro(cena):
        if cena.t >= estado["proxima"] and cena.tela.saida is None:
            estado["proxima"] = cena.t + intervalo
            estado["mortes"] += 1
            cena.tela.saida = 1 if estado["mortes"] <= quantas else V.SAIDA_AUTORIZADA
    return roteiro


def test_vigia_abre_a_tela_e_reabre_sempre_que_fecham():
    cena = Cena(_fechar_apos(20))
    assert cena.vigia.rodar() == 0
    assert len(cena.processos.abertos) == 21 and cena.vigia.relancamentos == 20
    assert cena.tela.argumentos == ["--tela", "--config", "c.json", "--vigia-pid", "42"]
    assert set(cena.esperas) == {V.INTERVALO_S}  # reabre na hora: menos de 1 s de área de trabalho


@pytest.mark.parametrize("codigo", [0, 1, -9, 15, 0xC0000005])
def test_so_o_adm_faz_a_vigia_parar(codigo):
    vez = {"n": 0}

    def roteiro(cena):
        if cena.tela.saida is None:
            vez["n"] += 1
            cena.tela.saida = codigo if vez["n"] < 3 else V.SAIDA_AUTORIZADA
    cena = Cena(roteiro)
    assert cena.vigia.rodar() == 0 and len(cena.processos.abertos) == 3


def test_tela_que_cai_sem_parar_e_freada_mas_nunca_abandonada():
    cena = Cena(_fechar_apos(30, intervalo=0.1))
    assert cena.vigia.rodar() == 0
    assert len(cena.processos.abertos) == 31 and V.FREIO_S in cena.esperas
    assert cena.esperas.index(V.FREIO_S) >= V.QUEDAS_ANTES_DE_FREAR - 1


def test_vigia_insiste_se_nao_conseguir_abrir():
    cena = Cena(_fechar_apos(1))
    cena.processos.falhas = 4
    assert cena.vigia.rodar() == 0 and len(cena.processos.abertos) == 2


def test_no_desligamento_a_vigia_nao_reabre_mas_se_cancelarem_reabre():
    def roteiro(cena):
        if 1.0 <= cena.t < 1.3 and cena.tela.saida is None:
            cena.vigia.desligamento_comecou()
            cena.tela.saida = 1
        if cena.t >= 20 and cena.vigia.desligando():
            assert len(cena.processos.abertos) == 1
            cena.vigia.desligamento_cancelado()
        if cena.t >= 30:
            cena.tela.saida = V.SAIDA_AUTORIZADA
    cena = Cena(roteiro)
    cena.vigia.rodar()
    assert len(cena.processos.abertos) == 2


def test_desligamento_que_nao_se_conclui_nao_para_a_vigia():
    def roteiro(cena):
        if 1.0 <= cena.t < 1.3 and cena.tela.saida is None:
            cena.vigia.desligamento_comecou()
            cena.tela.saida = 1
        if cena.t >= 90:
            cena.tela.saida = V.SAIDA_AUTORIZADA
    cena = Cena(roteiro)
    cena.vigia.rodar()
    assert len(cena.processos.abertos) == 2


def test_vigia_nova_adota_a_tela_que_ja_esta_aberta():
    def roteiro(cena):
        if cena.t >= 5:
            cena.processos.adotados[777].saida = V.SAIDA_AUTORIZADA
    cena = Cena(roteiro)
    assert cena.vigia.rodar(adotar=777) == 0 and cena.processos.abertos == []


# --------------------------------------------- a guarda, dentro da tela

def test_guarda_abre_outra_vigia_que_adota_esta_tela():
    processos, t = ProcessosFalsos(), [0.0]
    guarda = V.Guarda(processos, "c.json", 500, meu_pid=77, relogio=lambda: t[0])
    guarda.passo()
    assert processos.abertos == []
    processos.adotados[500].saida = 1  # mataram a vigia
    guarda.passo()
    assert [p.argumentos for p in processos.abertos] == [["--config", "c.json", "--adotar", "77"]]
    guarda.passo()
    assert len(processos.abertos) == 1  # a nova está viva
    processos.abertos[0].saida = 1
    t[0] = 1.0
    guarda.passo()
    assert len(processos.abertos) == 1  # não dispara uma atrás da outra...
    t[0] = 5.0
    guarda.passo()
    assert len(processos.abertos) == 2  # ...mas não desiste


def test_guarda_nao_abre_vigia_durante_o_desligamento():
    processos = ProcessosFalsos()
    guarda = V.Guarda(processos, "c.json", 500, desligando=lambda: True)
    processos.adotados[500].saida = 1
    guarda.passo()
    assert processos.abertos == []


# ============================================ a vigia (processos de verdade)

linux = pytest.mark.skipif(sys.platform != "linux", reason="usa /proc e socket abstrato")


class Cenario:
    def __init__(self, tmp_path):
        self.config = tmp_path / "c.json"
        self.config.write_text("{}")
        self.registro = Path(str(self.config) + ".log")

    def abrir(self):
        return subprocess.Popen([sys.executable, str(RAIZ / "tests" / "vigia_de_mentira.py"),
                                 "--config", str(self.config)], start_new_session=True)

    def pids(self, papel):
        if not self.registro.exists():
            return []
        return [int(linha.split()[1]) for linha in self.registro.read_text().splitlines() if linha.startswith(papel)]

    def esperar(self, condicao, segundos=15):
        fim = time.monotonic() + segundos
        while time.monotonic() < fim:
            if condicao():
                return
            time.sleep(0.02)
        raise AssertionError(f"não aconteceu a tempo: {self.registro.read_text()}")

    def vivo(self, pid):
        return V._AdotadoPosix(pid).codigo() is None

    def limpar(self):
        self.config.unlink(missing_ok=True)  # as telas e vigias de mentira saem sozinhas
        for pid in self.pids("tela") + self.pids("vigia"):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.fixture
def cena(tmp_path):
    c = Cenario(tmp_path)
    yield c
    c.limpar()


@linux
def test_de_verdade_tela_morta_volta_em_menos_de_1_s(cena):
    vigia = cena.abrir()
    cena.esperar(lambda: len(cena.pids("tela")) == 1)
    for n in range(1, 4):
        inicio = time.monotonic()
        os.kill(cena.pids("tela")[-1], signal.SIGKILL)
        cena.esperar(lambda n=n: len(cena.pids("tela")) == n + 1)
        assert time.monotonic() - inicio < 1.5  # folga para máquina carregada
    Path(str(cena.config) + ".fechar").touch()
    assert vigia.wait(10) == 0  # o adm fechou: a vigia sai e não reabre
    time.sleep(0.5)
    assert len(cena.pids("tela")) == 4


@linux
def test_de_verdade_vigia_morta_volta_e_continua_protegendo_a_mesma_tela(cena):
    vigia = cena.abrir()
    cena.esperar(lambda: len(cena.pids("tela")) == 1)
    tela = cena.pids("tela")[0]
    vigia.kill()
    vigia.wait()
    cena.esperar(lambda: len(cena.pids("vigia")) == 2)
    time.sleep(0.5)
    assert cena.pids("tela") == [tela] and cena.vivo(tela)  # não abriu uma segunda tela
    os.kill(tela, signal.SIGKILL)
    cena.esperar(lambda: len(cena.pids("tela")) == 2)  # a vigia nova reabre


@linux
def test_de_verdade_abrir_o_programa_de_novo_nao_duplica(cena):
    cena.abrir()
    cena.esperar(lambda: len(cena.pids("tela")) == 1)
    assert cena.abrir().wait(10) == 0
    assert len(cena.pids("vigia")) == 1 and len(cena.pids("tela")) == 1


# ======================================================== programa principal

def test_fora_do_windows_a_trava_nao_liga(tmp_path, capsys, monkeypatch):
    from cliente.principal import main
    monkeypatch.setattr("cliente.principal.rodar_vigia", lambda a: pytest.fail("ligaria a vigia"))
    monkeypatch.setattr("cliente.principal.InterfaceTk", lambda: pytest.fail("abriria a tela"))
    for argumentos in ([], ["--tela"]):
        assert main(["--config", str(tmp_path / "c.json"), *argumentos]) == 2
        assert "--dev" in capsys.readouterr().err


def test_no_windows_sem_opcoes_roda_a_vigia(tmp_path, monkeypatch):
    from cliente import principal
    chamado = {}
    monkeypatch.setattr(principal, "pode_travar", lambda: True)

    class VigiaFalsa:
        def __init__(self, processos, config):
            chamado["config"] = config

        def rodar(self, adotar):
            chamado["adotar"] = adotar
            return 0

        def desligamento_comecou(self):
            pass

        desligamento_cancelado = desligamento_comecou
    monkeypatch.setattr(principal, "Vigia", VigiaFalsa)
    config = str(tmp_path / "c.json")
    assert principal.main(["--config", config, "--adotar", "123"]) == 0
    assert chamado == {"config": config, "adotar": 123}


def _tela(amb, tmp_path, monkeypatch, interface, *extra):  # noqa: F811
    from cliente import principal
    from cliente.configuracao import carregar
    from cliente.rede import Servidor
    config = tmp_path / "cliente.json"
    config.write_text(json.dumps({"servidor": amb.url, "numero": "01", "token": amb.token}))
    monkeypatch.setattr(principal, "carregar", lambda *a, **k: carregar(config, permitir_local=True))
    monkeypatch.setattr(principal, "Servidor", lambda *a, **k: Servidor(*a, **{**k, "permitir_local": True}))
    return principal.main(["--config", str(config), "--tela", *extra], interface=interface)


def test_fechar_autorizado_so_com_a_senha_mestra(amb, tmp_path, monkeypatch):  # noqa: F811
    """14/12/2026: no notebook, a única saída autorizada é a senha mestra da máquina."""
    from servidor import regras as R
    maquina = amb.con.execute("SELECT id FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()["id"]

    def sem_senha(nucleo):
        nucleo._atualizar_turmas()
        assert not nucleo.entrar("", "", "AAAAA-BBBBB").ok and not nucleo.saida_autorizada

    def com_senha(nucleo):
        nucleo._atualizar_turmas()  # recebe a impressão da senha mestra
        senha = R.senha_mestra(amb.cfg_servidor.chave_secreta, maquina, 0)
        assert nucleo.entrar("", "", senha).ok and nucleo.saida_autorizada
    assert _tela(amb, tmp_path, monkeypatch, InterfaceFalsa(acao=sem_senha)) != V.SAIDA_AUTORIZADA
    assert _tela(amb, tmp_path, monkeypatch, InterfaceFalsa(acao=com_senha)) == V.SAIDA_AUTORIZADA


def test_segunda_tela_nao_abre(amb, tmp_path, monkeypatch):  # noqa: F811
    segunda = InterfaceFalsa()

    def abrir_outra(_nucleo):
        assert _tela(amb, tmp_path, monkeypatch, segunda) == V.SAIDA_JA_ABERTA
    _tela(amb, tmp_path, monkeypatch, InterfaceFalsa(acao=abrir_outra))
    assert segunda.rodou_com is None


def test_inicio_automatico_sem_administrador():
    fonte = (RAIZ / "cliente" / "plataforma_windows.py").read_text(encoding="utf-8")
    assert "HKEY_CURRENT_USER" in fonte and "HKEY_LOCAL_MACHINE" not in fonte


def test_comando_do_exe_e_do_codigo_fonte(monkeypatch):
    assert V.comando(["--tela"]) == [sys.executable, "-m", "cliente", "--tela"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert V.comando(["--tela"]) == [sys.executable, "--tela"]


# ==================================================================== a tela

def test_erro_de_foco_do_tk_nao_para_a_trava():
    janela = JanelaDeMentira()

    def foco():
        raise KeyError("popdown")  # o Tk faz isso com as janelas internas dele
    janela.focus_get = foco
    reforcar_trava(janela)
    assert janela.atributos == {"-fullscreen": True, "-topmost": True} and "focus_force" not in janela.chamadas


def test_a_tela_nao_usa_lista_suspensa_e_o_laco_sempre_continua():
    fonte = (RAIZ / "cliente" / "tela.py").read_text(encoding="utf-8")
    assert "Combobox(" not in fonte and "OptionMenu(" not in fonte  # abririam outra janela, que a trava esconderia
    laco = fonte.split("    def _laco(self):\n        try:\n            self._um_passo()")[1].split("def _um_passo")[0]
    assert "finally:\n            self.root.after(250, self._laco)" in laco


def test_plataforma_falsa_cumpre_o_contrato():
    plataforma = PlataformaFalsa()
    assert plataforma.situacao_da_tela() == NA_FRENTE
    plataforma.tela = INCERTA
    assert plataforma.situacao_da_tela() == INCERTA


# ================================= código só-Windows, com a API simulada

@pytest.fixture
def windows(monkeypatch):
    """Importa plataforma_windows no Linux, com user32/kernel32 de mentira.
    Confere a nossa lógica, não o Windows: isso só no notebook do piloto."""
    import ctypes
    import importlib
    from unittest.mock import MagicMock
    dlls = {"user32": MagicMock(), "kernel32": MagicMock(), "ole32": MagicMock()}
    monkeypatch.setattr(ctypes, "WinDLL", lambda nome, **k: dlls[nome], raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    monkeypatch.setattr(ctypes, "set_last_error", lambda n: None, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)
    dlls["kernel32"].GetModuleHandleW.return_value = 0x7FF600000000  # endereço de 64 bits, como no Windows real
    dlls["user32"].CreateWindowExW.return_value = 1
    dlls["user32"].GetMessageW.return_value = 0
    sys.modules.pop("cliente.plataforma_windows", None)
    modulo = importlib.import_module("cliente.plataforma_windows")
    yield modulo, dlls["user32"], dlls["kernel32"]
    sys.modules.pop("cliente.plataforma_windows", None)


def _donos(user32, donos):
    """GetWindowThreadProcessId devolvendo o pid de cada janela de mentira."""
    def pid(janela, saida):
        saida._obj.value = donos[janela]
        return 1
    user32.GetWindowThreadProcessId.side_effect = pid


def _janela(user32, frente, no_ponto, visivel=1, minimizada=0, ret=(0, 0, 100, 60)):
    user32.GetForegroundWindow.return_value = frente
    user32.IsWindowVisible.return_value, user32.IsIconic.return_value = visivel, minimizada

    def retangulo(_janela, saida):
        saida._obj.left, saida._obj.top, saida._obj.right, saida._obj.bottom = ret
        return 1
    user32.GetWindowRect.side_effect = retangulo
    user32.WindowFromPoint.return_value = no_ponto


@pytest.mark.parametrize("cena,esperado", [
    (dict(frente=1, no_ponto=1), NA_FRENTE), (dict(frente=9, no_ponto=9), FORA),
    (dict(frente=9, no_ponto=1), NA_FRENTE), (dict(frente=None, no_ponto=9), INCERTA),
    (dict(frente=9, no_ponto=None), INCERTA), (dict(frente=9, no_ponto=9, visivel=0), INCERTA),
    (dict(frente=9, no_ponto=9, minimizada=1), INCERTA), (dict(frente=9, no_ponto=9, ret=(5, 5, 5, 5)), INCERTA)])
def test_windows_situacao_da_tela(windows, cena, esperado):
    modulo, user32, kernel32 = windows
    kernel32.GetCurrentProcessId.return_value = 100
    _donos(user32, {1: 100, 9: 900})
    _janela(user32, **cena)
    assert modulo.PlataformaWindows().situacao_da_tela() == esperado


def test_windows_olha_o_meio_da_janela_da_frente(windows):
    modulo, user32, kernel32 = windows
    kernel32.GetCurrentProcessId.return_value = 100
    _donos(user32, {9: 900})
    _janela(user32, 9, 9, ret=(-200, 10, -100, 50))  # em outro monitor
    assert modulo.PlataformaWindows().situacao_da_tela() == FORA
    ponto = user32.WindowFromPoint.call_args[0][0]
    assert (ponto.x, ponto.y) == (-150, 30)


def test_windows_desligamento_comeca_confirma_e_cancela(windows):
    modulo, user32, _ = windows
    plataforma, avisos = modulo.PlataformaWindows(), []
    plataforma.ao_desligar(lambda: avisos.append("comecou"), lambda: avisos.append("confirmou"),
                           lambda: avisos.append("cancelou"))
    fim = time.monotonic() + 5
    while plataforma._proc is None and time.monotonic() < fim:
        time.sleep(0.01)
    assert plataforma._proc(1, modulo.WM_QUERYENDSESSION, 0, 0) == 1  # nunca impede o desligamento
    plataforma._proc(1, modulo.WM_ENDSESSION, 0, 0)
    plataforma._proc(1, modulo.WM_ENDSESSION, 1, 0)
    assert avisos == ["comecou", "cancelou", "confirmou"]
    while not user32.CreateWindowExW.called and time.monotonic() < fim:
        time.sleep(0.01)
    assert user32.CreateWindowExW.call_args[0][10] == 0x7FF600000000  # o handle chega inteiro


def test_windows_todo_handle_tem_tipo_declarado():
    """Sem restype/argtypes, um handle de 64 bits seria cortado."""
    import re
    fonte = (RAIZ / "cliente" / "plataforma_windows.py").read_text(encoding="utf-8")
    usadas = set(re.findall(r"((?:user32|kernel32)\.[A-Z]\w+)\(", fonte))
    sem_parametro_nem_handle = {"user32.GetForegroundWindow", "kernel32.GetTickCount", "kernel32.GetTickCount64",
                                "kernel32.GetCurrentProcessId"}
    for funcao in usadas - sem_parametro_nem_handle:
        assert f"{funcao}.argtypes" in fonte, funcao
    for funcao in ("user32.GetForegroundWindow", "user32.WindowFromPoint", "user32.CreateWindowExW",
                   "user32.OpenInputDesktop", "kernel32.GetModuleHandleW", "kernel32.OpenProcess",
                   "kernel32.CreateMutexW"):
        assert f"{funcao}.restype" in fonte, funcao


def test_windows_erro_num_aviso_nao_impede_os_outros(windows):
    modulo, *_ = windows
    plataforma, avisos = modulo.PlataformaWindows(), []
    plataforma._funcoes = [(lambda: 1 / 0,) * 3, (lambda: avisos.append(1),) * 3]
    plataforma._avisar(0)
    assert avisos == [1]


def test_windows_processo_adotado(windows):
    modulo, _, kernel32 = windows
    kernel32.OpenProcess.return_value = 5
    kernel32.WaitForSingleObject.return_value = modulo.WAIT_TIMEOUT
    processo = modulo.ProcessoAdotado(123)
    assert processo.codigo() is None

    def saiu(_handle, saida):
        saida._obj.value = V.SAIDA_AUTORIZADA
        return 1
    kernel32.WaitForSingleObject.return_value = 0
    kernel32.GetExitCodeProcess.side_effect = saiu
    assert processo.codigo() == V.SAIDA_AUTORIZADA
    kernel32.OpenProcess.return_value = None  # já não existe
    assert modulo.ProcessoAdotado(123).codigo() == 1


def test_windows_mutex_de_instancia_unica(windows, monkeypatch):
    import ctypes
    modulo, _, kernel32 = windows
    kernel32.CreateMutexW.return_value = 7
    assert modulo.criar_mutex("Bastiao-x") == 7
    assert kernel32.CreateMutexW.call_args[0][2] == "Local\\Bastiao-x"
    monkeypatch.setattr(ctypes, "get_last_error", lambda: modulo.ERROR_ALREADY_EXISTS)
    assert modulo.criar_mutex("Bastiao-x") is None


def test_windows_ociosidade_com_o_contador_dando_a_volta(windows):
    modulo, user32, kernel32 = windows

    def ultimo_toque(saida):
        saida._obj.dwTime = 2**31
        return 1
    user32.GetLastInputInfo.side_effect = ultimo_toque
    kernel32.GetTickCount.return_value = 2**31 + 130_000 - 2**32  # negativo, como o ctypes entrega
    assert modulo.PlataformaWindows().segundos_ocioso() == 130
