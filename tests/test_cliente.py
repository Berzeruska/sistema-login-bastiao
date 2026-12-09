"""Cliente (arquitetura online): fila só na memória, login só com o
servidor (sem login provisório), sessão que continua numa queda curta,
retomada, espera de 30 s, re-lock com o PIN do mesmo aluno, desbloqueio do adm
só online, configuração na primeira abertura e aviso de BURLA DO LOGIN.

Os testes usam o servidor de verdade (waitress, HTTP real) num banco
temporário, e um relógio falso compartilhado pelo servidor e pelo cliente.
"""

import json
import socket
import threading
import time
from datetime import timedelta, timezone
from pathlib import Path

import pytest

from cliente import nucleo as N
from cliente.armazenamento import Armazenamento
from cliente.burla import FORA, INCERTA, NA_FRENTE
from cliente.configuracao import ConfiguracaoCliente
from cliente.integridade import hash_da_versao
from cliente.interface import Interface
from cliente.plataforma import PlataformaFalsa
from cliente.rede import Servidor
from servidor import cadeia, regras
from servidor.api import criar_app
from servidor.banco import conectar
from tests.conftest import CSV_EXEMPLO, SENHA_ADM, SENHA_PROF, Relogio
from tests.site_de_teste import SiteDeTeste

FORA_DO_AR = "http://127.0.0.1:1"  # porta fechada: recusa na hora


class Ambiente:
    def __init__(self, tmp_path, cfg_servidor):
        self.tmp = tmp_path
        self.relogio = Relogio()
        self.caminho = tmp_path / "servidor.sqlite3"
        self.con = conectar(self.caminho)
        agora = self.relogio()
        regras.criar_adm(self.con, agora, SENHA_ADM)
        prof_id = regras.criar_professor(self.con, agora, SENHA_ADM, "prof.maria", "Maria", SENHA_PROF)
        regras.importar_alunos(self.con, agora, SENHA_ADM, CSV_EXEMPLO)
        self.token = regras.registrar_maquina(self.con, agora, SENHA_ADM, "NB-ESC-01", "01")
        self.token2 = regras.registrar_maquina(self.con, agora, SENHA_ADM, "NB-ESC-02")
        regras.registrar_versao_cliente(self.con, agora, SENHA_ADM, hash_da_versao(), "testes")
        regras.liberar_cadastro(self.con, agora, prof_id, "2B")
        regras.cadastrar_pin(self.con, agora, cfg_servidor, "bruno.lima@escola.example", "2B", "1234", "1234")
        regras.cadastrar_pin(self.con, agora, cfg_servidor, "ana.ficticia@escola.example", "2B", "4321", "4321")

        self.cfg_servidor = cfg_servidor
        app = criar_app(self.caminho, cfg_servidor, relogio=self.relogio)
        self.http = SiteDeTeste(app, threads=4)
        self.url = self.http.url
        self.desvio_relogio_cliente = timedelta()
        self.plataforma = PlataformaFalsa()
        self.nucleo = self.novo_nucleo()

    def relogio_cliente(self):
        return (self.relogio() + self.desvio_relogio_cliente).astimezone()

    def novo_nucleo(self, token=None):
        """Um cliente recém-aberto: nada do anterior sobrevive, porque nada vai ao disco."""
        cfg = ConfiguracaoCliente(servidor=self.url, numero="01", token=token or self.token)
        servidor = Servidor(cfg.servidor, cfg.token, hash_da_versao(), timeout=3, permitir_local=True)
        return N.Nucleo(cfg, servidor, Armazenamento(), self.plataforma, relogio=self.relogio_cliente,
                        monotonico=lambda: self.relogio().timestamp())

    # ---- rede
    def cair_rede(self):
        self.nucleo.servidor.url = FORA_DO_AR

    def voltar_rede(self):
        self.nucleo.servidor.url = self.url

    def avancar(self, **kwargs):
        """Avança o relógio (servidor e cliente) e roda um ciclo do cliente."""
        self.relogio.avancar(**kwargs)
        self.nucleo.ciclo()

    def usar(self, segundos, tela=FORA, ocioso=0.2, ciclo=True):
        """Alguém mexe no notebook por tantos segundos, com a tela nesta situação."""
        self.plataforma.tela, self.plataforma.ocioso = tela, ocioso
        for _ in range(segundos):
            self.relogio.avancar(seconds=1)
            self.nucleo.vigiar()
        if ciclo:
            self.nucleo.ciclo()  # o que foi marcado sobe

    def passar_da_tolerancia(self):
        self.usar(11, tela=NA_FRENTE)

    def passar_minutos(self, minutos):
        for _ in range(minutos):
            self.avancar(seconds=60)

    def varrer(self):
        return regras.encerrar_sessoes_sem_sinal(self.con, self.relogio())

    # ---- consultas no servidor
    def sessoes(self):
        return self.con.execute("SELECT * FROM sessoes ORDER BY id").fetchall()

    def ocorrencias(self):
        return [o["tipo"] for o in self.con.execute("SELECT tipo FROM ocorrencias ORDER BY id")]

    def fechar(self):
        self.http.fechar()
        self.con.close()


@pytest.fixture
def amb(tmp_path, cfg):
    ambiente = Ambiente(tmp_path, cfg)
    ambiente.nucleo.iniciar()
    yield ambiente
    ambiente.fechar()


def entrar(amb, email="bruno.lima@escola.example", turma="2º B", pin="1234"):
    return amb.nucleo.entrar(turma, email, pin)


# =================================================================== fila

def test_fila_guarda_em_ordem_na_memoria():
    from datetime import datetime, timezone
    agora = datetime(2026, 11, 18, 8, 0, tzinfo=timezone.utc)
    arm = Armazenamento()
    for i in range(3):
        arm.adicionar("sinal", {"sessao": "L-1"}, agora)
    arm.remover(1)
    assert [i["seq"] for i in arm.itens()] == [2, 3] and arm.primeiro()["seq"] == 2
    assert arm.adicionar("sinal", {"sessao": "L-2"}, agora)["seq"] == 4  # número não se repete
    assert arm.remover_da_sessao("L-1") == 2 and len(arm) == 1
    assert Armazenamento().instancia != arm.instancia


def test_nada_do_cliente_vai_para_o_disco(amb, tmp_path, monkeypatch):
    """Um dia de uso inteiro com toda escrita em arquivo proibida."""
    import builtins
    import os
    import threading as t
    principal, real_open, real_os_open = t.get_ident(), builtins.open, os.open

    def open_vigiado(arquivo, modo="r", *a, **k):
        if t.get_ident() == principal and any(c in modo for c in "wax+"):
            raise AssertionError(f"o cliente gravou {arquivo}")
        return real_open(arquivo, modo, *a, **k)

    def os_open_vigiado(caminho, flags, *a, **k):
        if t.get_ident() == principal and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            raise AssertionError(f"o cliente gravou {caminho}")
        return real_os_open(caminho, flags, *a, **k)

    monkeypatch.setattr(builtins, "open", open_vigiado)
    monkeypatch.setattr(os, "open", os_open_vigiado)
    entrar(amb, pin="0000")
    assert entrar(amb).ok
    amb.passar_minutos(2)
    amb.cair_rede()
    amb.passar_minutos(2)
    amb.plataforma.ocioso = 120
    amb.avancar(seconds=1)
    amb.plataforma.ocioso = 0
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert amb.nucleo.voltar_da_tela_apagada("1234").ok
    amb.nucleo.outro_aluno()
    amb.nucleo.desbloquear_adm(SENHA_ADM)
    amb.nucleo.sair_da_manutencao()
    amb.nucleo.desligamento()


def test_cliente_nao_tem_mais_arquivo_de_fila_nem_de_log():
    pasta = Path(__file__).resolve().parent.parent / "cliente"
    for arquivo in pasta.glob("*.py"):
        texto = arquivo.read_text(encoding="utf-8")
        for proibido in ("Fernet", "fila.bin", "fila.id", "FileHandler", "pasta_dados", "adm_hash"):
            assert proibido not in texto, (arquivo.name, proibido)


# ================================================================ online

def test_login_online_sinais_e_outro_aluno(amb):
    r = entrar(amb)
    assert r.ok
    assert amb.nucleo.modo == N.SESSAO
    sessao = amb.sessoes()[-1]
    assert (sessao["origem"], sessao["suspeita"]) == ("online", 0)

    amb.passar_minutos(3)
    sinais = amb.con.execute("SELECT COUNT(*) FROM registros_sessao WHERE tipo = 'sinal'").fetchone()[0]
    assert sinais == 3

    amb.nucleo.outro_aluno()
    assert amb.nucleo.modo == N.LOGIN
    assert amb.sessoes()[-1]["tipo_encerramento"] == "normal"
    assert len(amb.nucleo.arm) == 0


def test_dados_errados_online(amb):
    r = entrar(amb, pin="9999")
    assert not r.ok and r.mensagem == "Dados não conferem."
    assert amb.nucleo.modo == N.LOGIN


def test_maquina_apresenta_a_versao_oficial(amb):
    entrar(amb)
    maquina = amb.con.execute("SELECT versao_status FROM maquinas WHERE nome = 'NB-ESC-01'").fetchone()
    assert maquina["versao_status"] == "ok"
    assert amb.ocorrencias() == []


def test_primeiro_acesso_so_com_rede(amb):
    amb.cair_rede()
    r = amb.nucleo.primeiro_acesso("2B", "carla.rocha@escola.example", "5555", "5555")
    assert not r.ok and "conexão" in r.mensagem
    amb.voltar_rede()
    amb.relogio.avancar(seconds=11)  # passa a espera entre tentativas de rede
    r = amb.nucleo.primeiro_acesso("2B", "carla.rocha@escola.example", "5555", "5555")
    assert r.ok and amb.nucleo.modo == N.SESSAO


def test_primeiro_acesso_sem_turma_liberada(amb):
    r = amb.nucleo.primeiro_acesso("3A", "Fabio Simulado Reis", "5555", "5555")
    assert not r.ok and "liberado" in r.mensagem


# ================================================= sem servidor, não entra

def _itens_da_fila(amb):
    return [i["tipo"] for i in amb.nucleo.arm.itens()]


@pytest.mark.parametrize("dados", [
    {},                                              # aluno certo, PIN certo
    {"pin": "9999"},                                 # PIN errado
    {"email": "fulano.inventado@escola.example", "turma": "9Z"},      # fora da lista
])
def test_sem_servidor_o_login_nao_libera(amb, dados):
    amb.cair_rede()
    inicio = time.perf_counter()
    r = entrar(amb, **dados)
    assert time.perf_counter() - inicio < 1
    assert not r.ok and r.mensagem == "Sem conexão com o servidor — chame o responsável"
    assert amb.nucleo.modo == N.LOGIN                # continua travado
    assert _itens_da_fila(amb) == []                 # nada de "conferir depois"
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert amb.sessoes() == []                       # e nada aparece depois


def test_servidor_que_nao_responde_em_3_s_mantem_o_notebook_travado(amb):
    buraco = socket.socket()
    buraco.bind(("127.0.0.1", 0))
    buraco.listen(5)  # aceita a conexão e nunca responde
    amb.nucleo.servidor.url = f"http://127.0.0.1:{buraco.getsockname()[1]}"
    inicio = time.perf_counter()
    r = entrar(amb)
    duracao = time.perf_counter() - inicio
    buraco.close()
    assert not r.ok and r.mensagem == N.SEM_CONEXAO and amb.nucleo.modo == N.LOGIN
    assert duracao < 3.6


def test_login_funciona_assim_que_a_rede_volta(amb):
    amb.cair_rede()
    assert not entrar(amb).ok
    amb.voltar_rede()                                # sem esperar os 10 s entre tentativas
    assert entrar(amb).ok and amb.nucleo.modo == N.SESSAO
    assert [s["origem"] for s in amb.sessoes()] == ["online"]


def test_sessao_verificada_continua_numa_queda_curta(amb):
    assert entrar(amb).ok
    amb.cair_rede()
    amb.passar_minutos(2)                            # aula segue; sinais na fila
    assert amb.nucleo.modo == N.SESSAO
    assert _itens_da_fila(amb) == ["sinal", "sinal"]
    amb.voltar_rede()
    amb.avancar(seconds=60)
    (sessao,) = amb.sessoes()                        # a mesma sessão, ainda aberta
    assert sessao["saida"] is None and sessao["origem"] == "online"
    sinais = amb.con.execute("SELECT horario FROM registros_sessao WHERE tipo = 'sinal' ORDER BY id").fetchall()
    assert [s[0][11:16] for s in sinais] == ["11:01", "11:02", "11:03"]  # hora do evento, não da chegada
    assert len(amb.nucleo.arm) == 0


def test_fila_atrasada_sobe_antes_do_proximo_login(amb):
    assert entrar(amb).ok
    amb.cair_rede()
    amb.passar_minutos(1)
    amb.nucleo.outro_aluno()                         # encerramento fica na fila
    assert _itens_da_fila(amb) == ["sinal", "encerramento"]
    amb.voltar_rede()
    assert entrar(amb, email="ana.ficticia@escola.example", pin="4321").ok
    primeira, segunda = amb.sessoes()
    assert primeira["tipo_encerramento"] == "normal" and segunda["saida"] is None


def test_reenvio_depois_de_resposta_perdida_nao_duplica(amb):
    entrar(amb)
    amb.cair_rede()
    amb.passar_minutos(1)
    item = amb.nucleo.arm.primeiro()
    amb.voltar_rede()
    corpo = amb.nucleo._traduzir(item)
    # o servidor recebe, mas a resposta "se perde": o cliente manda de novo
    amb.nucleo.servidor.pedir(*corpo)
    amb.avancar(seconds=11)
    sinais = amb.con.execute("SELECT COUNT(*) FROM registros_sessao WHERE tipo = 'sinal'").fetchone()[0]
    assert sinais == 1  # o ciclo reenvia o mesmo item; o servidor reconhece e não grava de novo


def test_aluno_fora_da_lista_recebe_acesso_nao_autorizado(amb):
    r = entrar(amb, email="fulano.inventado@escola.example", turma="9Z")
    assert not r.ok and r.mensagem.startswith("Acesso não autorizado")
    assert amb.nucleo.modo == N.LOGIN and amb.sessoes() == []
    recusa = regras.acessos_nao_autorizados(amb.con)[0]
    assert (recusa["email_digitado"], recusa["turma_digitada"], recusa["maquina"]) == ("fulano.inventado@escola.example", "9Z",
                                                                                     "NB-ESC-01")


# ======================================================= espera de 30 s

def test_espera_informada_pelo_servidor_vale_offline(amb):
    for _ in range(4):
        assert entrar(amb, pin="0000").mensagem == "Dados não conferem."
    r = entrar(amb, pin="0000")
    assert r.segundos_espera == 30

    amb.cair_rede()
    amb.relogio.avancar(seconds=10)
    r = entrar(amb, turma="2-b", email=" Bruno.Lima@ESCOLA.example ")  # mesmo aluno, digitado diferente
    assert not r.ok and r.segundos_espera == 20
    assert amb.nucleo.modo == N.LOGIN

    amb.relogio.avancar(seconds=20)
    r = entrar(amb)
    assert not r.ok and r.mensagem == N.SEM_CONEXAO  # passou a espera, mas sem servidor não entra


def test_espera_de_um_aluno_nao_atinge_outro(amb):
    for _ in range(5):
        entrar(amb, pin="0000")
    r = entrar(amb, email="ana.ficticia@escola.example", pin="4321")
    assert r.ok


# ======================================================== tela apagada

def test_inatividade_apaga_a_tela_e_pede_o_pin(amb):
    entrar(amb)
    amb.plataforma.ocioso = 2 * 60
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.TELA_APAGADA
    assert not amb.nucleo.voltar_da_tela_apagada("9999").ok
    amb.plataforma.ocioso = 0
    assert amb.nucleo.voltar_da_tela_apagada("1234").ok
    assert amb.nucleo.modo == N.SESSAO
    assert len(amb.sessoes()) == 1  # a mesma sessão continua


def test_bloqueio_do_windows_apaga_a_tela(amb):
    entrar(amb)
    amb.plataforma.bloqueada = True
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.TELA_APAGADA


def test_outro_aluno_na_tela_apagada(amb):
    entrar(amb)
    amb.plataforma.ocioso = 600
    amb.avancar(seconds=1)
    amb.plataforma.ocioso = 0
    amb.nucleo.outro_aluno()
    assert amb.nucleo.modo == N.LOGIN
    assert amb.sessoes()[-1]["tipo_encerramento"] == "normal"
    assert entrar(amb, email="ana.ficticia@escola.example", pin="4321").ok
    assert [s["aluno_id"] for s in amb.sessoes()] == [2, 1]


def test_tela_apagada_sem_rede_continua_bloqueada(amb):
    entrar(amb)
    amb.cair_rede()
    amb.plataforma.ocioso = 600
    amb.avancar(seconds=1)
    amb.plataforma.ocioso = 0
    for pin in ("9999", "1234"):  # nem o PIN certo libera sem o servidor
        r = amb.nucleo.voltar_da_tela_apagada(pin)
        assert not r.ok and r.mensagem == N.SEM_CONEXAO
        assert amb.nucleo.modo == N.TELA_APAGADA
    assert "confirmar_pin" not in _itens_da_fila(amb)
    amb.voltar_rede()
    assert not amb.nucleo.voltar_da_tela_apagada("9999").ok
    assert amb.nucleo.voltar_da_tela_apagada("1234").ok
    assert amb.nucleo.modo == N.SESSAO
    assert amb.sessoes()[-1]["suspeita"] == 0


# =============================================================== retomada

def test_retomada_automatica_quando_a_tela_nao_apagou(amb):
    entrar(amb)
    amb.cair_rede()
    amb.passar_minutos(5)              # o notebook segue em uso, sinais na fila
    assert amb.varrer() == 1           # o servidor fechou a sessão por falta de sinal
    amb.voltar_rede()
    amb.avancar(seconds=11)
    original, retomada = amb.sessoes()
    assert original["motivo_encerramento"] == regras.MOTIVO_SEM_SINAL
    assert (retomada["origem"], retomada["sessao_anterior_id"], retomada["saida"]) == ("retomada", original["id"], None)
    assert amb.nucleo.modo == N.SESSAO
    assert len(amb.nucleo.arm) == 0
    assert cadeia.verificar_tudo(amb.con) == []

    amb.passar_minutos(1)              # e continua mandando sinais na sessão nova
    assert amb.con.execute("SELECT ultimo_sinal FROM sessoes WHERE id = ?",
                           (retomada["id"],)).fetchone()[0] > retomada["entrada"]


def test_com_tela_apagada_a_retomada_espera_o_pin(amb):
    entrar(amb)
    amb.cair_rede()
    amb.passar_minutos(5)
    amb.varrer()
    amb.plataforma.ocioso = 600
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert amb.nucleo.modo == N.TELA_APAGADA
    assert len(amb.sessoes()) == 1     # não retomou sozinho
    amb.plataforma.ocioso = 0
    assert not amb.nucleo.voltar_da_tela_apagada("9999").ok
    assert len(amb.sessoes()) == 1
    assert amb.nucleo.voltar_da_tela_apagada("1234").ok
    assert [s["origem"] for s in amb.sessoes()] == ["online", "retomada"]


def test_sessao_tomada_por_outra_maquina_volta_ao_login(amb):
    entrar(amb)
    amb.cair_rede()
    amb.passar_minutos(1)
    # o mesmo aluno entra em outro notebook
    outro = Servidor(amb.url, amb.token2, hash_da_versao(), permitir_local=True)
    outro.pedir("POST", "/api/notebook/login", {"turma": "2B", "email": "bruno.lima@escola.example", "pin": "1234"})
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert amb.nucleo.modo == N.LOGIN
    assert len(amb.nucleo.arm) == 0
    motivos = [s["motivo_encerramento"] for s in amb.sessoes()]
    assert regras.MOTIVO_NOVO_LOGIN_ALUNO in motivos


# ========================================================== desbloqueio adm

def test_desbloqueio_adm_online(amb):
    assert not amb.nucleo.desbloquear_adm("errada-xxxxxx").ok
    assert amb.nucleo.desbloquear_adm(SENHA_ADM).ok
    assert amb.nucleo.modo == N.MANUTENCAO
    assert amb.con.execute("SELECT COUNT(*) FROM auditoria WHERE acao = 'desbloquear_maquina'").fetchone()[0] == 1
    amb.nucleo.sair_da_manutencao()
    assert amb.nucleo.modo == N.LOGIN


def test_sem_rede_o_adm_nao_desbloqueia(amb):
    """Desde 23/11/2026: só online."""
    assert amb.nucleo.desbloquear_adm(SENHA_ADM).ok  # já desbloqueou antes, com rede
    amb.nucleo.sair_da_manutencao()
    amb.cair_rede()
    for senha in (SENHA_ADM, "errada-xxxxxx"):
        r = amb.nucleo.desbloquear_adm(senha)
        assert not r.ok and r.mensagem == N.ADM_SEM_CONEXAO
    assert amb.nucleo.modo == N.LOGIN and _itens_da_fila(amb) == []
    amb.voltar_rede()
    assert amb.nucleo.desbloquear_adm(SENHA_ADM).ok  # voltou a rede: tenta na hora, sem espera


def test_notebook_nao_guarda_nada_da_senha_do_adm(amb):
    amb.nucleo.desbloquear_adm(SENHA_ADM)
    amb.passar_minutos(31)
    guardado = repr(amb.nucleo.arm._estado) + repr(amb.nucleo.arm._itens)
    assert "pbkdf2" not in guardado and SENHA_ADM not in guardado


# ======================================================= lista de turmas

def test_lista_de_turmas_vem_do_servidor_ao_iniciar(amb):
    assert amb.nucleo.turmas == ["2º B", "3º A"]
    assert (N.TURMAS, "") in list(amb.nucleo.eventos.queue)


def test_turma_nova_chega_em_ate_1_min_ou_quando_a_rede_volta(amb):
    amb.avancar(seconds=1)
    regras.criar_turma(amb.con, amb.relogio(), SENHA_ADM, "1º DS")
    amb.avancar(seconds=30)
    assert "1º DS" not in amb.nucleo.turmas
    amb.avancar(seconds=30)
    assert amb.nucleo.turmas == ["1º DS", "2º B", "3º A"]
    regras.criar_turma(amb.con, amb.relogio(), SENHA_ADM, "2º DS")
    amb.cair_rede()
    assert not entrar(amb).ok  # uma tentativa sem rede: o cliente percebe que caiu
    assert amb.nucleo.turmas == ["1º DS", "2º B", "3º A"]  # sem rede, a lista que já veio continua
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert "2º DS" in amb.nucleo.turmas


def test_login_sem_turma_ou_sem_email_nem_chega_ao_servidor(amb):
    for turma, email in (("", "bruno.lima@escola.example"), ("2º B", "  "), (None, None)):
        assert "turma" in amb.nucleo.entrar(turma, email, "1234").mensagem


def test_sessao_mostra_o_nome_e_a_turma_do_cadastro(amb):
    assert entrar(amb, turma="2b", email="BRUNO.LIMA@escola.example").ok
    sessao = amb.nucleo.sessao_atual()
    assert (sessao["nome"], sessao["turma"], sessao["email"]) == ("Bruno Exemplo Lima", "2º B",
                                                                  "bruno.lima@escola.example")


# ======================================================= horário e relógio

def test_relogio_do_notebook_errado_e_compensado(amb):
    amb.desvio_relogio_cliente = timedelta(minutes=-40)  # notebook 40 min atrasado
    entrar(amb)
    amb.cair_rede()
    amb.passar_minutos(2)
    amb.voltar_rede()
    amb.avancar(seconds=11)
    sessao = amb.sessoes()[-1]
    assert sessao["entrada"] == "2026-11-18T11:00:00+00:00"
    assert sessao["revisar_relogio"] == 1


# ======================================================= adulteração

def test_cliente_fechado_a_forca_volta_travado_e_o_servidor_fecha_a_sessao(amb):
    entrar(amb)
    amb.passar_minutos(1)
    amb.nucleo = amb.novo_nucleo()  # processo morto: nada de desligamento()
    amb.nucleo.iniciar()
    assert amb.nucleo.modo == N.LOGIN and amb.nucleo.sessao_atual() is None  # ninguém herda a sessão
    amb.passar_minutos(4)
    amb.varrer()
    sessao = amb.sessoes()[-1]
    assert (sessao["tipo_encerramento"], sessao["saida"]) == ("sem_aviso", "2026-11-18T11:01:00+00:00")
    assert amb.ocorrencias() == []  # abrir de novo não é ocorrência nenhuma


def test_desligamento_normal_encerra_a_sessao(amb):
    entrar(amb)
    amb.nucleo.desligamento()
    assert amb.sessoes()[-1]["tipo_encerramento"] == "normal"


def test_desligamento_sem_rede_e_fechado_pelo_ultimo_sinal(amb):
    entrar(amb)
    amb.passar_minutos(1)
    amb.cair_rede()
    amb.nucleo.desligamento()
    amb.nucleo = amb.novo_nucleo()
    amb.relogio.avancar(minutes=4)
    amb.varrer()
    sessao = amb.sessoes()[-1]
    assert (sessao["tipo_encerramento"], sessao["saida"]) == ("sem_aviso", "2026-11-18T11:01:00+00:00")


def test_sinais_descartados_de_uma_sessao_tomada_nao_viram_adulteracao(amb):
    entrar(amb)
    amb.cair_rede()
    amb.passar_minutos(5)  # 5 sinais na fila
    outro = Servidor(amb.url, amb.token2, hash_da_versao(), permitir_local=True)
    outro.pedir("POST", "/api/notebook/login", {"turma": "2B", "email": "bruno.lima@escola.example", "pin": "1234"})
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert amb.nucleo.modo == N.LOGIN and len(amb.nucleo.arm) == 0
    assert entrar(amb, email="ana.ficticia@escola.example", pin="4321").ok
    amb.passar_minutos(1)
    assert amb.ocorrencias() == []


def test_rede_que_volta_nao_derruba_a_sessao_do_aluno_em_outra_maquina(amb):
    """O servidor fechou a sessão por falta de sinal e o aluno foi para outro notebook."""
    entrar(amb)
    amb.cair_rede()
    amb.passar_minutos(5)
    amb.varrer()
    outro = Servidor(amb.url, amb.token2, hash_da_versao(), permitir_local=True)
    r = outro.pedir("POST", "/api/notebook/login",
                    {"turma": "2B", "email": "bruno.lima@escola.example", "pin": "1234"})
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert amb.nucleo.modo == N.LOGIN  # este volta ao login...
    assert [(s["id"], s["origem"], s["saida"]) for s in amb.sessoes()][1:] == [(r.dados["sessao_id"], "online", None)]


def test_abrir_o_cliente_varias_vezes_nao_gera_ocorrencia(amb):
    for _ in range(4):
        assert entrar(amb).ok
        amb.passar_minutos(2)
        amb.nucleo.outro_aluno()
        amb.nucleo = amb.novo_nucleo()
        amb.nucleo.iniciar()
    assert amb.ocorrencias() == []


def test_uso_continuo_na_tela_de_login_vira_burla(amb):
    amb.passar_da_tolerancia()
    amb.usar(5)
    assert amb.ocorrencias() == []       # do 1º ao 5º toque são 4 s: ainda não
    amb.usar(1)
    assert amb.ocorrencias() == ["uso_sem_sessao"]
    amb.usar(60)
    assert amb.ocorrencias() == ["uso_sem_sessao"]  # no máximo um caso a cada 10 min


def test_uso_por_cima_da_tela_bloqueada_vira_burla_com_o_aluno(amb):
    entrar(amb)
    amb.plataforma.ocioso = 120
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.TELA_APAGADA
    amb.passar_da_tolerancia()
    amb.usar(7)
    ocorrencia = amb.con.execute("SELECT * FROM ocorrencias WHERE tipo = 'janela_contornada'").fetchone()
    assert ocorrencia["aluno_id"] == amb.sessoes()[-1]["aluno_id"]  # dono da sessão bloqueada
    assert json.loads(ocorrencia["detalhes"])["segundos_de_uso_continuo"] >= 5
    assert regras.severidade_da_ocorrencia("janela_contornada") == "alta"


def test_com_sessao_aberta_ou_manutencao_usar_o_notebook_e_normal(amb):
    entrar(amb)
    amb.usar(60)
    amb.nucleo.outro_aluno()
    amb.nucleo.desbloquear_adm(SENHA_ADM)
    amb.usar(60)
    assert amb.ocorrencias() == []


def test_burla_mostra_aviso_na_tela_do_notebook(amb):
    amb.passar_da_tolerancia()
    amb.usar(7)
    assert amb.nucleo.aviso_atual() == regras.AVISO_BURLA_DO_LOGIN
    eventos = []
    while not amb.nucleo.eventos.empty():
        eventos.append(amb.nucleo.eventos.get_nowait())
    assert (N.AVISO, regras.AVISO_BURLA_DO_LOGIN) in eventos
    # o aviso fica até o próximo login verificado (ou o cliente fechar: só há memória)
    amb.avancar(minutes=5)
    assert amb.nucleo.aviso_atual()
    assert entrar(amb).ok
    assert amb.nucleo.aviso_atual() == ""


def test_arquivo_do_cliente_alterado_muda_o_hash(tmp_path):
    import shutil
    copia = tmp_path / "cliente"
    shutil.copytree(Path(__file__).resolve().parent.parent / "cliente", copia,
                    ignore=shutil.ignore_patterns("__pycache__"))
    original = hash_da_versao(copia)
    (copia / "nucleo.py").write_text((copia / "nucleo.py").read_text() + "\n# mexido\n")
    assert hash_da_versao(copia) != original


def test_cliente_alterado_deixa_a_maquina_suspeita(amb):
    amb.nucleo.servidor._versao = "f" * 64
    entrar(amb)
    assert "versao_desconhecida" in amb.ocorrencias()
    assert [m["nome"] for m in regras.maquinas_suspeitas(amb.con)] == ["NB-ESC-01"]


def test_token_revogado_mantem_a_fila_e_nao_libera(amb):
    assert entrar(amb).ok
    regras.revogar_maquina(amb.con, amb.relogio(), SENHA_ADM, "NB-ESC-01")
    amb.passar_minutos(1)
    assert amb.nucleo.token_recusado
    assert "sinal" in _itens_da_fila(amb)  # nada se perde até o TI reemitir o token
    amb.nucleo.outro_aluno()
    r = entrar(amb, email="ana.ficticia@escola.example", pin="4321")
    assert not r.ok and r.mensagem == N.MAQUINA_RECUSADA and amb.nucleo.modo == N.LOGIN


# ============================================================ configuração

class InterfaceFalsa(Interface):
    """Dublê da tela: anota o que o cliente pediu, sem abrir janela nenhuma."""

    def __init__(self, acao=None, digitar=None):
        self.rodou_com = None
        self.acao = acao  # o que o "aluno" faz enquanto a tela está aberta
        self.digitar = list(digitar or [])  # o que o responsável digita na configuração
        self.motivos, self.mensagens = [], []

    def configurar(self, motivo, tentar, dev=False):
        self.motivos.append(motivo)
        for dados in self.digitar:
            self.mensagens.append(tentar(*dados))
            if not self.mensagens[-1]:
                return True
        return False

    def rodar(self, nucleo, dev=False):
        self.rodou_com = (nucleo, dev)
        if self.acao:
            self.acao(nucleo)


def _main(amb, config, tela, *extra):
    from cliente.principal import main
    return main(["--config", str(config), *extra], interface=tela)


@pytest.fixture
def site(amb, monkeypatch):
    """O endereço vem no programa; nos testes, aponta para o site de teste."""
    monkeypatch.setenv("BASTIAO_SITE", amb.url)
    return amb


def _maquina(amb, numero):
    return amb.con.execute("SELECT * FROM maquinas WHERE numero_fisico = ?", (numero,)).fetchone()


def test_primeira_abertura_pede_so_o_numero_e_segue_para_o_login(site, tmp_path):
    amb = site
    config = tmp_path / "pasta" / "cliente.json"
    tela = InterfaceFalsa(digitar=[("07",)])
    assert _main(amb, config, tela, "--dev") == 0
    assert tela.motivos == ["Este notebook ainda não foi configurado."] and tela.mensagens == [""]
    assert tela.rodou_com is not None  # configurou e já abriu o login
    gravado = json.loads(config.read_text())
    assert set(gravado) == {"servidor", "numero", "token"} and gravado["servidor"] == amb.url  # e só isso
    assert gravado["numero"] == "07" and _maquina(amb, "07")["nome"] == "NB-07"
    assert [p.name for p in config.parent.iterdir()] == ["cliente.json"]
    acao = amb.con.execute("SELECT acao, alvo FROM auditoria ORDER BY id DESC LIMIT 1").fetchone()
    assert tuple(acao) == ("notebook_configurado", "maquina:NB-07")
    # da segunda vez, não pergunta mais
    tela = InterfaceFalsa()
    assert _main(amb, config, tela, "--dev") == 0 and tela.motivos == []


def test_sem_configurar_nao_chega_ao_login(amb, tmp_path):
    tela = InterfaceFalsa()
    assert _main(amb, tmp_path / "nao-existe.json", tela, "--dev") == 1
    assert tela.rodou_com is None


@pytest.mark.parametrize("numero", ["", "  ", "1 2", "x" * 21, "7/8"])
def test_numero_errado_nao_e_gravado(site, tmp_path, numero):
    config = tmp_path / "cliente.json"
    tela = InterfaceFalsa(digitar=[(numero,)])
    assert _main(site, config, tela, "--dev") == 1
    assert "número da máquina" in tela.mensagens[0] and not config.exists()


def test_numero_que_ja_existe_assume_a_maquina_e_o_token_antigo_para_de_valer(site, tmp_path):
    amb = site
    tela = InterfaceFalsa(digitar=[("01",)])
    assert _main(amb, tmp_path / "c.json", tela, "--dev") == 0
    assert json.loads((tmp_path / "c.json").read_text())["token"] != amb.token
    assert amb.con.execute("SELECT COUNT(*) FROM maquinas WHERE numero_fisico = '01'").fetchone()[0] == 1
    antigo = amb.novo_nucleo()  # o notebook que tinha o número 01 antes
    antigo.iniciar()
    assert antigo.token_recusado and antigo.precisa_reconfigurar()


def test_token_recusado_apaga_a_configuracao_para_pedir_o_numero_de_novo(site, tmp_path):
    amb = site
    assert _main(amb, tmp_path / "novo.json", InterfaceFalsa(digitar=[("01",)]), "--dev") == 0  # outro pega o 01
    velho = tmp_path / "velho.json"
    velho.write_text(json.dumps({"servidor": amb.url, "numero": "01", "token": amb.token}))
    tela = InterfaceFalsa(acao=lambda nucleo: nucleo.iniciar())
    assert _main(amb, velho, tela, "--dev") == 0
    assert not velho.exists()  # na próxima abertura, a tela pede o número


def test_site_fora_do_ar_nao_configura(amb, tmp_path, monkeypatch):
    monkeypatch.setenv("BASTIAO_SITE", FORA_DO_AR)
    config = tmp_path / "c.json"
    tela = InterfaceFalsa(digitar=[("01",)])
    assert _main(amb, config, tela, "--dev") == 1
    assert "Não consegui falar com o site" in tela.mensagens[0] and not config.exists()


def test_muitos_cadastros_do_mesmo_ip_esperam(site, tmp_path):
    for i in range(20):
        assert _main(site, tmp_path / f"{i}.json", InterfaceFalsa(digitar=[(f"N{i}",)]), "--dev") == 0
    tela = InterfaceFalsa(digitar=[("N99",)])
    assert _main(site, tmp_path / "x.json", tela, "--dev") == 1 and "Muitas tentativas" in tela.mensagens[0]


def test_o_programa_ja_vem_com_o_site_da_escola(monkeypatch):
    from cliente import configuracao
    monkeypatch.delenv("BASTIAO_SITE", raising=False)
    assert configuracao.site_do_programa() == configuracao.SITE_DO_PROGRAMA
    assert configuracao.validar_endereco(configuracao.SITE_DO_PROGRAMA) == configuracao.SITE_DO_PROGRAMA


@pytest.mark.parametrize("conteudo", ["", "{quebrado", "[]", "{}", '{"servidor": "https://x.example"}',
                                      '{"servidor": "http://x.example", "numero": "01", "token": "' + "t" * 30 + '"}',
                                      '{"servidor": "https://x.example", "numero": "", "token": "' + "t" * 30 + '"}',
                                      '{"servidor": 5, "numero": 7, "token": null}'])
def test_configuracao_mexida_ou_apagada_volta_a_tela_de_configuracao(amb, tmp_path, conteudo):
    config = tmp_path / "cliente.json"
    config.write_text(conteudo)
    tela = InterfaceFalsa()
    assert _main(amb, config, tela, "--tela") == 1
    assert len(tela.motivos) == 1 and tela.rodou_com is None  # nunca segue sem uma configuração válida


def test_editar_o_arquivo_nao_muda_o_tempo_de_ociosidade(tmp_path):
    from cliente.configuracao import carregar
    config = tmp_path / "cliente.json"
    config.write_text(json.dumps({"servidor": "https://x.example", "numero": "01", "token": "t" * 30,
                                  "minutos_inatividade": 9999, "intervalo_sinal_s": 1}))
    cfg = carregar(config)
    assert (cfg.minutos_inatividade, cfg.intervalo_sinal_s) == (2, 60)


@pytest.mark.parametrize("digitado,esperado", [
    ("bastiao.exemplo", "https://bastiao.exemplo"), (" https://bastiao.exemplo/ ", "https://bastiao.exemplo"),
    ("https://bastiao.exemplo:8443", "https://bastiao.exemplo:8443"),
    ("http://bastiao.exemplo", None), ("http://127.0.0.1:8080", None), ("http://localhost", None),
    ("ftp://bastiao.exemplo", None), ("https://bastiao.exemplo/painel/", None), ("https://a@bastiao.exemplo", None),
    ("https://u:s@bastiao.exemplo", None), ("https://bastiao.exemplo?x=1", None), ("https://", None), ("", None),
    (None, None), ("https://bastiao .exemplo", None), ("https://bastiao.exemplo:porta", None),
])
def test_endereco_so_https(digitado, esperado):
    from cliente.configuracao import ErroConfiguracaoCliente, validar_endereco
    if esperado:
        assert validar_endereco(digitado) == esperado
    else:
        with pytest.raises(ErroConfiguracaoCliente):
            validar_endereco(digitado)


@pytest.mark.parametrize("url,aceita", [("http://127.0.0.1:8080", True), ("http://localhost:8080", True),
                                        ("http://[::1]:8080", True), ("http://192.168.0.5", False),
                                        ("http://127.0.0.1.golpe.example", False), ("http://localhost.example", False)])
def test_http_so_no_dev_e_so_para_a_propria_maquina(url, aceita):
    from cliente.configuracao import ErroConfiguracaoCliente, validar_endereco
    with pytest.raises(ErroConfiguracaoCliente):
        validar_endereco(url)  # sem --dev, nunca
    with pytest.raises(ValueError):
        Servidor(url, "t", "v")
    if aceita:
        assert validar_endereco(url, permitir_local=True) == url
        assert Servidor(url, "t", "v", permitir_local=True)
    else:
        with pytest.raises(ErroConfiguracaoCliente):
            validar_endereco(url, permitir_local=True)
        with pytest.raises(ValueError):
            Servidor(url, "t", "v", permitir_local=True)


def test_sem_dev_a_configuracao_local_nao_vale(site, tmp_path):
    config = tmp_path / "cliente.json"
    config.write_text(json.dumps({"servidor": site.url, "numero": "01", "token": site.token}))
    tela = InterfaceFalsa(digitar=[("01",)])
    assert _main(site, config, tela, "--tela") == 1
    assert "https://" in tela.motivos[0] and "https://" in tela.mensagens[0]


def test_cliente_configurado_abre_a_tela_com_o_nucleo(amb, tmp_path):
    config = tmp_path / "cliente.json"
    config.write_text(json.dumps({"servidor": amb.url, "numero": "01", "token": amb.token}))

    def aluno_entra(nucleo):
        nucleo.iniciar()
        assert nucleo.entrar("2B", "bruno.lima@escola.example", "1234").ok

    tela = InterfaceFalsa(acao=aluno_entra)
    assert _main(amb, config, tela, "--dev") == 0
    nucleo, dev = tela.rodou_com
    assert dev is True and nucleo.modo == N.SESSAO
    assert amb.sessoes()[-1]["origem"] == "online"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("cliente")] == ["cliente.json"]


# ============================================= re-lock: 2 min, só o PIN

def test_relock_so_depois_de_2_minutos(amb):
    entrar(amb)
    amb.plataforma.ocioso = 119
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.SESSAO  # lendo ou vendo um vídeo curto
    amb.plataforma.ocioso = 120
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.TELA_APAGADA


def test_relock_pede_so_o_pin_do_mesmo_aluno_e_continua_a_mesma_sessao(amb):
    import inspect
    assert list(inspect.signature(amb.nucleo.voltar_da_tela_apagada).parameters) == ["pin"]  # nem turma nem e-mail
    entrar(amb)
    for _ in range(5):
        amb.plataforma.ocioso = 120
        amb.avancar(seconds=1)
        amb.plataforma.ocioso = 0
        assert amb.nucleo.modo == N.TELA_APAGADA
        assert amb.nucleo.voltar_da_tela_apagada("1234").ok and amb.nucleo.modo == N.SESSAO
    assert len(amb.sessoes()) == 1 and amb.sessoes()[0]["saida"] is None  # uma sessão só, sem login de novo


def test_relock_nao_aceita_o_pin_de_outro_aluno(amb):
    entrar(amb)
    amb.plataforma.ocioso = 120
    amb.avancar(seconds=1)
    assert not amb.nucleo.voltar_da_tela_apagada("4321").ok  # o PIN da Ana
    assert amb.nucleo.modo == N.TELA_APAGADA


def test_na_tela_bloqueada_nao_da_para_fazer_login_por_cima(amb):
    entrar(amb)
    amb.plataforma.ocioso = 120
    amb.avancar(seconds=1)
    assert not entrar(amb, email="ana.ficticia@escola.example", pin="4321").ok
    assert amb.nucleo.modo == N.TELA_APAGADA


def test_outro_aluno_exige_o_login_completo(amb):
    entrar(amb)
    amb.plataforma.ocioso = 120
    amb.avancar(seconds=1)
    amb.nucleo.outro_aluno()
    assert amb.nucleo.modo == N.LOGIN and amb.nucleo.sessao_atual() is None
    assert amb.sessoes()[0]["tipo_encerramento"] == "normal"
    assert not amb.nucleo.voltar_da_tela_apagada("1234").ok  # não há mais o que desbloquear só com PIN
    assert not amb.nucleo.entrar("", "", "4321").ok
    assert entrar(amb, email="ana.ficticia@escola.example", pin="4321").ok


def test_relock_mantem_a_espera_de_30_s_do_pin(amb):
    entrar(amb)
    amb.plataforma.ocioso = 120
    amb.avancar(seconds=1)
    for _ in range(5):
        r = amb.nucleo.voltar_da_tela_apagada("0000")
    assert r.segundos_espera == 30 and not amb.nucleo.voltar_da_tela_apagada("1234").ok
    amb.relogio.avancar(seconds=30)
    assert amb.nucleo.voltar_da_tela_apagada("1234").ok


def test_contador_do_windows_que_da_a_volta_nao_impede_o_relock():
    from cliente.plataforma import segundos_entre_ticks
    assert segundos_entre_ticks(130_000, 10_000) == 120
    assert segundos_entre_ticks(60_000, 2**32 - 60_000) == 120          # deu a volta (49,7 dias)
    assert segundos_entre_ticks(2**31 + 120_000 - 2**32, 2**31) == 120  # entregue negativo (24,8 dias)


# ===================================== só vale o que o Bastião responde

class _SiteFalso:
    """Responde sempre a mesma coisa, como um portal de Wi-Fi ou a hospedagem em manutenção."""

    def __init__(self, status, corpo, cabecalhos=()):
        self.pedidos = []

        def app(environ, start_response):
            self.pedidos.append((environ["PATH_INFO"], environ.get("HTTP_AUTHORIZATION")))
            start_response(f"{status} X", [("Content-Type", "text/html"), *cabecalhos])
            return [corpo]
        self.http = SiteDeTeste(app)
        self.url = self.http.url


@pytest.mark.parametrize("status,corpo", [
    (200, b"<html>Aceite os termos do Wi-Fi</html>"), (200, b"[]"), (200, b'"ok"'), (200, b""), (200, b"{}"),
    (201, b'{"ok": true}'), (404, b"<html>nao achei</html>"), (403, b"<html>bloqueado</html>"),
    (503, b'{"erro": "manutencao"}'),
])
def test_resposta_que_nao_e_do_bastiao_nao_libera_o_login(amb, status, corpo):
    falso = _SiteFalso(status, corpo)
    amb.nucleo.servidor.url = falso.url
    r = entrar(amb)
    assert not r.ok and amb.nucleo.modo == N.LOGIN and amb.nucleo.sessao_atual() is None
    assert amb.nucleo.desbloquear_adm("x").ok is (corpo == b'{"ok": true}')  # (forjar o site todo exige o certificado)
    falso.http.fechar()


@pytest.mark.parametrize("status,corpo", [
    (200, b"<html>portal</html>"), (200, b"{}"), (200, b'{"ok": "true"}'), (200, b'{"ok": 1}'), (404, b"<html>"),
    (502, b"")])
def test_resposta_que_nao_e_do_bastiao_nao_tira_da_tela_bloqueada(amb, status, corpo):
    entrar(amb)
    amb.plataforma.ocioso = 120
    amb.avancar(seconds=1)
    falso = _SiteFalso(status, corpo)
    amb.nucleo.servidor.url = falso.url
    assert not amb.nucleo.voltar_da_tela_apagada("1234").ok
    assert amb.nucleo.modo == N.TELA_APAGADA
    falso.http.fechar()


def test_pagina_de_erro_da_hospedagem_nao_descarta_registro_da_fila(amb):
    entrar(amb)
    for status, corpo in ((404, b"<html>"), (403, b"<html>"), (200, b"<html>"), (500, b"{}")):
        falso = _SiteFalso(status, corpo)
        amb.nucleo.servidor.url = falso.url
        amb.passar_minutos(1)
        falso.http.fechar()
    assert len(amb.nucleo.arm) == 4
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert len(amb.nucleo.arm) == 0


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirecionamento_e_recusado_e_o_token_nao_vai_junto(amb, status):
    outro = _SiteFalso(201, b'{"sessao_id": 1, "ok": true}')
    falso = _SiteFalso(status, b"", [("Location", outro.url + "/api/notebook/login")])
    amb.nucleo.servidor.url = falso.url
    assert not entrar(amb).ok
    assert falso.pedidos and outro.pedidos == []
    falso.http.fechar()
    outro.http.fechar()


def test_certificado_invalido_nao_conecta(amb, tmp_path):
    """Um site falso com certificado próprio não engana o cliente."""
    import shutil
    import ssl
    import subprocess
    if not shutil.which("openssl"):
        pytest.skip("sem openssl")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj",
                    "/CN=localhost", "-addext", "subjectAltName=DNS:localhost", "-keyout", str(tmp_path / "k.pem"),
                    "-out", str(tmp_path / "c.pem")], check=True, capture_output=True)
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexto.load_cert_chain(tmp_path / "c.pem", tmp_path / "k.pem")
    escuta = socket.create_server(("127.0.0.1", 0))
    recebidos = []

    def atender():
        try:
            with contexto.wrap_socket(escuta.accept()[0], server_side=True) as conexao:
                recebidos.append(conexao.recv(4096))
        except OSError:
            pass
    fio = threading.Thread(target=atender, daemon=True)
    fio.start()
    amb.nucleo.servidor.url = f"https://localhost:{escuta.getsockname()[1]}"
    r = entrar(amb)
    fio.join(5)
    assert not r.ok and r.mensagem == N.SEM_CONEXAO
    assert not any(recebidos)  # nem o token nem o PIN saíram
    escuta.close()


# ===================================================== nada de janelas

def test_os_testes_nao_tem_display_nem_tkinter():
    import os
    assert "DISPLAY" not in os.environ and "WAYLAND_DISPLAY" not in os.environ
    with pytest.raises(ImportError, match="proibido nos testes"):
        import tkinter  # noqa: F401


def test_so_a_tela_importa_tkinter():
    """A lógica do cliente não conhece o Tkinter; só tela.py o importa."""
    import ast
    pasta = Path(__file__).resolve().parent.parent / "cliente"
    culpados = []
    for arquivo in pasta.glob("*.py"):
        if arquivo.name == "tela.py":
            continue
        for no in ast.walk(ast.parse(arquivo.read_text(encoding="utf-8"))):
            nomes = []
            if isinstance(no, ast.Import):
                nomes = [a.name for a in no.names]
            elif isinstance(no, ast.ImportFrom):
                nomes = [no.module or ""]
            if any(n == "tkinter" or n.startswith("tkinter.") for n in nomes):
                culpados.append(arquivo.name)
    assert culpados == []


def test_logica_do_cliente_carrega_sem_tkinter():
    import importlib
    for modulo in ("armazenamento", "configuracao", "integridade", "interface", "normalizacao",
                   "nucleo", "plataforma", "principal", "rede"):
        importlib.import_module(f"cliente.{modulo}")  # com o tkinter bloqueado, não pode falhar


def test_comando_configurar_gera_arquivo_protegido(amb, tmp_path, capsys):
    import os
    import stat
    from cliente.principal import main
    caminho = tmp_path / "cliente.json"
    base = ["configurar", "--numero", "01", "--config", str(caminho), "--servidor", amb.url]
    assert main(base) == 1  # http sem --dev
    assert "https://" in capsys.readouterr().err and not caminho.exists()
    assert main([*base, "--dev"]) == 0
    assert set(json.loads(caminho.read_text())) == {"servidor", "numero", "token"}
    if os.name == "posix":
        assert stat.S_IMODE(caminho.stat().st_mode) == 0o600
    assert main([*base, "--dev"]) == 1  # não sobrescreve
    assert "já existe" in capsys.readouterr().err


# ================================== tela bloqueada por 30 min: inatividade

def _bloquear(amb, uso_min=3):
    entrar(amb)
    amb.passar_minutos(uso_min)
    amb.plataforma.ocioso = 120
    amb.avancar(seconds=30)
    amb.plataforma.ocioso = 0
    assert amb.nucleo.modo == N.TELA_APAGADA
    return amb.nucleo.arm.estado("bloqueada_em").astimezone(timezone.utc).isoformat()


def test_30_min_bloqueada_encerra_com_a_saida_no_bloqueio(amb):
    bloqueada_em = _bloquear(amb)
    amb.passar_minutos(29)
    assert amb.nucleo.modo == N.TELA_APAGADA and amb.sessoes()[0]["saida"] is None
    amb.passar_minutos(1)
    sessao = amb.sessoes()[0]
    assert (sessao["tipo_encerramento"], sessao["motivo_encerramento"]) == ("inatividade", regras.MOTIVO_INATIVIDADE)
    assert sessao["saida"] == bloqueada_em == "2026-11-18T11:03:30+00:00"  # 30 min antes de agora
    assert amb.nucleo.modo == N.LOGIN and amb.nucleo.sessao_atual() is None
    assert (N.LOGIN, N.POR_INATIVIDADE) in list(amb.nucleo.eventos.queue)
    assert cadeia.verificar_tudo(amb.con) == []


def test_fim_por_inatividade_nao_e_burla_nem_suspeita(amb):
    _bloquear(amb)
    amb.passar_minutos(31)
    assert amb.ocorrencias() == [] and regras.burlas_nao_verificadas(amb.con) == 0
    assert amb.sessoes()[0]["suspeita"] == 0


def test_depois_da_inatividade_so_com_login_novo(amb):
    _bloquear(amb)
    amb.passar_minutos(31)
    assert not amb.nucleo.voltar_da_tela_apagada("1234").ok
    assert entrar(amb).ok
    assert [s["origem"] for s in amb.sessoes()] == ["online", "online"]  # sessão nova, não retomada


def test_quem_volta_antes_dos_30_min_continua_a_sessao(amb):
    _bloquear(amb)
    amb.passar_minutos(29)
    assert amb.nucleo.voltar_da_tela_apagada("1234").ok
    amb.passar_minutos(10)
    assert amb.nucleo.modo == N.SESSAO and amb.sessoes()[0]["saida"] is None  # a contagem recomeça a cada bloqueio


def test_pin_digitado_depois_do_prazo_nao_salva_a_sessao(amb):
    _bloquear(amb)
    amb.relogio.avancar(minutes=31)  # o ciclo ainda não rodou (rede lenta, por exemplo)
    r = amb.nucleo.voltar_da_tela_apagada("1234")
    assert not r.ok and r.mensagem == N.POR_INATIVIDADE and amb.nucleo.modo == N.LOGIN


def test_sinais_da_tela_bloqueada_ficam_marcados_na_cadeia(amb):
    _bloquear(amb)
    amb.passar_minutos(2)
    detalhes = [r["detalhe"] for r in amb.con.execute("SELECT detalhe FROM registros_sessao WHERE tipo = 'sinal'")]
    assert detalhes[:3] == [None] * 3 and set(detalhes[3:]) == {'{"tela": "bloqueada"}'}


def test_inatividade_sem_rede_nao_reabre_a_sessao_que_o_servidor_fechou(amb):
    _bloquear(amb)
    amb.cair_rede()
    amb.passar_minutos(31)
    amb.varrer()  # o servidor já fechou por falta de sinal
    assert amb.nucleo.modo == N.LOGIN
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert len(amb.sessoes()) == 1 and amb.sessoes()[0]["motivo_encerramento"] == regras.MOTIVO_SEM_SINAL
    assert len(amb.nucleo.arm) == 0


def test_notebook_que_dormiu_bloqueado_encerra_ao_acordar(amb):
    entrar(amb)
    amb.passar_minutos(3)
    amb.relogio.avancar(hours=2)      # tampa fechada, sem sinal nenhum
    amb.plataforma.ocioso = 2 * 3600
    amb.nucleo.ciclo()                # acordou
    assert amb.nucleo.modo == N.LOGIN  # já passou dos 30 min: login novo
    assert amb.sessoes()[0]["saida"] <= "2026-11-18T11:05:00+00:00"


def test_notebook_nao_consegue_encurtar_o_tempo_de_uso(com_pin):
    sessao = com_pin.login().json["sessao_id"]
    com_pin.relogio.avancar(minutes=2)
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao}/sinal", {})
    com_pin.relogio.avancar(minutes=1)
    agora = com_pin.relogio()
    r = com_pin.nb("POST", f"/api/notebook/sessoes/{sessao}/encerramento", {
        "motivo": "inatividade", "hora_evento": (agora - timedelta(hours=5)).isoformat(),
        "hora_envio": agora.isoformat()})
    assert r.status_code == 200
    assert com_pin.sessao(sessao)["saida"] == "2026-11-18T11:02:00+00:00"  # o último sinal em uso
    assert cadeia.verificar_tudo(com_pin.con) == []


def test_painel_mostra_encerrada_por_inatividade(com_pin):
    from servidor.painel import descrever_encerramento, marcas_da_sessao
    sessao = com_pin.login().json["sessao_id"]
    com_pin.nb("POST", f"/api/notebook/sessoes/{sessao}/encerramento", {"motivo": "inatividade"})
    linha = com_pin.sessao(sessao)
    assert descrever_encerramento(linha) == "encerrada por inatividade" and marcas_da_sessao(linha, []) == []


# ============================ token com "-" na frente (teste instável, 30/11)

def test_token_gerado_nunca_comeca_com_hifen(monkeypatch):
    from servidor import seguranca
    sorteios = iter(["-comeca-com-hifen", "_bom"])
    monkeypatch.setattr(seguranca.secrets, "token_urlsafe", lambda n: next(sorteios))
    assert seguranca.gerar_token() == "_bom"
    monkeypatch.undo()
    assert not any(seguranca.gerar_token().startswith("-") for _ in range(2000))
