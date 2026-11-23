"""Cliente (módulo 2, ajustado em 20/11/2026): fila cifrada, login só com o
servidor (sem login provisório), sessão que continua numa queda curta,
retomada, espera de 30 s, tela apagada, desbloqueio do adm só online,
detecção de adulteração e aviso de BURLA DO LOGIN.

Os testes usam o servidor de verdade (waitress, HTTP real) num banco
temporário, e um relógio falso compartilhado pelo servidor e pelo cliente.
"""

import json
import socket
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
import waitress
from cryptography.fernet import Fernet

from cliente import nucleo as N
from cliente.armazenamento import Armazenamento
from cliente.configuracao import ConfiguracaoCliente
from cliente.integridade import hash_da_versao
from cliente.interface import Interface
from cliente.plataforma import PlataformaFalsa
from cliente.rede import Servidor
from servidor import cadeia, regras
from servidor.api import criar_app
from servidor.banco import conectar
from tests.conftest import CSV_EXEMPLO, SENHA_ADM, SENHA_PROF, Relogio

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
        self.token = regras.registrar_maquina(self.con, agora, SENHA_ADM, "NB-ESC-01")
        self.token2 = regras.registrar_maquina(self.con, agora, SENHA_ADM, "NB-ESC-02")
        regras.registrar_versao_cliente(self.con, agora, SENHA_ADM, hash_da_versao(), "testes")
        regras.liberar_cadastro(self.con, agora, prof_id, "2B")
        regras.cadastrar_pin(self.con, agora, cfg_servidor, "bruno.lima@escola.example", "2B", "1234", "1234")
        regras.cadastrar_pin(self.con, agora, cfg_servidor, "ana.ficticia@escola.example", "2B", "4321", "4321")

        app = criar_app(self.caminho, cfg_servidor, relogio=self.relogio)
        self.http = waitress.create_server(app, host="127.0.0.1", port=0, threads=4)
        threading.Thread(target=self.http.run, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.effective_port}"
        self.desvio_relogio_cliente = timedelta()
        self.plataforma = PlataformaFalsa()
        self.nucleo = self.novo_nucleo()

    def relogio_cliente(self):
        return (self.relogio() + self.desvio_relogio_cliente).astimezone()

    def novo_nucleo(self, pasta="cliente", token=None):
        cfg = ConfiguracaoCliente(servidor=self.url, maquina="NB-ESC-01", token=token or self.token,
                                  chave_fila=getattr(self, "chave", None) or Fernet.generate_key().decode(),
                                  pasta_dados=str(self.tmp / pasta))
        self.chave = cfg.chave_fila
        servidor = Servidor(cfg.servidor, cfg.token, hash_da_versao(), timeout=3)
        return N.Nucleo(cfg, servidor, Armazenamento(cfg.pasta_dados, cfg.chave_fila), self.plataforma,
                        relogio=self.relogio_cliente)

    # ---- rede
    def cair_rede(self):
        self.nucleo.servidor.url = FORA_DO_AR

    def voltar_rede(self):
        self.nucleo.servidor.url = self.url

    def avancar(self, **kwargs):
        """Avança o relógio (servidor e cliente) e roda um ciclo do cliente."""
        self.relogio.avancar(**kwargs)
        self.nucleo.ciclo()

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
        self.http.close()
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

def test_fila_guarda_em_ordem_e_cifrada(tmp_path):
    chave = Fernet.generate_key().decode()
    arm = Armazenamento(tmp_path, chave)
    assert arm.abrir() == []
    from datetime import datetime, timezone
    agora = datetime(2026, 11, 18, 8, 0, tzinfo=timezone.utc)
    for i in range(3):
        arm.adicionar("sinal", {"sessao": "L-1", "pin": "4321"}, agora)
    arm.remover(1)
    # reabrindo, continua igual
    outra = Armazenamento(tmp_path, chave)
    assert outra.abrir() == []
    assert [i["seq"] for i in outra.itens()] == [2, 3]
    assert outra.adicionar("sinal", {}, agora)["seq"] == 4
    bruto = (tmp_path / "fila.bin").read_bytes()
    assert b"4321" not in bruto and b"sinal" not in bruto


def test_fila_mexida_e_detectada(tmp_path):
    chave = Fernet.generate_key().decode()
    arm = Armazenamento(tmp_path, chave)
    arm.abrir()
    arquivo = tmp_path / "fila.bin"
    dados = bytearray(arquivo.read_bytes())
    dados[40] ^= 0x01
    arquivo.write_bytes(bytes(dados))
    ocorrencias = Armazenamento(tmp_path, chave).abrir()
    assert [o["tipo"] for o in ocorrencias] == ["fila_adulterada"]
    assert list(tmp_path.glob("fila.adulterada-*.bin"))  # a cópia mexida fica guardada


def test_fila_apagada_e_detectada(tmp_path):
    chave = Fernet.generate_key().decode()
    Armazenamento(tmp_path, chave).abrir()
    (tmp_path / "fila.bin").unlink()
    assert [o["tipo"] for o in Armazenamento(tmp_path, chave).abrir()] == ["fila_apagada"]


def test_fila_com_chave_errada_conta_como_adulterada(tmp_path):
    Armazenamento(tmp_path, Fernet.generate_key().decode()).abrir()
    ocorrencias = Armazenamento(tmp_path, Fernet.generate_key().decode()).abrir()
    assert ocorrencias[0]["tipo"] == "fila_adulterada"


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
    amb.plataforma.ocioso = 5 * 60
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
    outro = Servidor(amb.url, amb.token2, hash_da_versao())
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
    guardado = json.dumps(amb.nucleo.arm._dados)
    assert "pbkdf2" not in guardado and "adm_hash" not in guardado and SENHA_ADM not in guardado


def test_hash_do_adm_de_versao_antiga_e_apagado_ao_iniciar(amb):
    amb.nucleo.arm.gravar_estado(adm_hash="pbkdf2_sha256$600000$aa$bb")
    novo = amb.novo_nucleo()
    novo.iniciar()
    assert novo.arm.estado("adm_hash") is None
    novo.arm.abrir()  # relê do disco
    assert "adm_hash" not in json.dumps(novo.arm._dados)


# ======================================================= lista de turmas

def test_lista_de_turmas_vem_do_servidor_ao_iniciar(amb):
    assert amb.nucleo.turmas == ["2º B", "3º A"]
    assert (N.TURMAS, "") in list(amb.nucleo.eventos.queue)


def test_turma_nova_chega_em_ate_30_min_ou_quando_a_rede_volta(amb):
    regras.criar_turma(amb.con, amb.relogio(), SENHA_ADM, "1º DS")
    amb.avancar(minutes=29)
    assert "1º DS" not in amb.nucleo.turmas
    amb.avancar(minutes=1)
    assert amb.nucleo.turmas == ["1º DS", "2º B", "3º A"]
    regras.criar_turma(amb.con, amb.relogio(), SENHA_ADM, "2º DS")
    amb.cair_rede()
    assert not entrar(amb).ok  # uma tentativa sem rede: o cliente percebe que caiu
    assert amb.nucleo.turmas == ["1º DS", "2º B", "3º A"]  # sem rede, a lista que já veio continua
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert "2º DS" in amb.nucleo.turmas


def test_lista_de_turmas_fica_so_na_memoria(amb):
    assert "3º A" not in json.dumps(amb.nucleo.arm._dados, ensure_ascii=False)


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

def test_cliente_encerrado_a_forca_vira_ocorrencia(amb):
    entrar(amb)
    amb.passar_minutos(1)
    # processo morto: nada de desligamento(); um cliente novo abre a mesma pasta
    amb.nucleo = amb.novo_nucleo()
    amb.nucleo.iniciar()
    assert amb.nucleo.modo == N.LOGIN
    ocorrencia = amb.con.execute("SELECT * FROM ocorrencias WHERE tipo = 'cliente_encerrado_a_forca'").fetchone()
    assert ocorrencia is not None
    assert ocorrencia["aluno_id"] == amb.sessoes()[-1]["aluno_id"]  # com o aluno da sessão


def test_desligamento_normal_nao_gera_ocorrencia(amb):
    entrar(amb)
    amb.nucleo.desligamento()
    assert amb.sessoes()[-1]["tipo_encerramento"] == "normal"
    amb.nucleo = amb.novo_nucleo()
    amb.nucleo.iniciar()
    assert "cliente_encerrado_a_forca" not in amb.ocorrencias()


def test_desligamento_sem_rede_vai_na_proxima_vez(amb):
    entrar(amb)
    amb.cair_rede()
    amb.nucleo.desligamento()
    amb.nucleo = amb.novo_nucleo()
    amb.nucleo.iniciar()  # religou, com rede
    assert amb.sessoes()[-1]["tipo_encerramento"] == "normal"


def test_fila_apagada_no_notebook_chega_ao_servidor(amb):
    entrar(amb)
    amb.cair_rede()
    amb.passar_minutos(2)
    (Path(amb.nucleo.cfg.pasta_dados) / "fila.bin").unlink()  # alguém apaga a fila
    amb.nucleo = amb.novo_nucleo()
    amb.nucleo.iniciar()
    amb.voltar_rede()
    amb.avancar(seconds=11)
    assert "fila_apagada" in amb.ocorrencias()


def test_fila_trocada_chega_ao_servidor_mesmo_sem_o_marcador(amb):
    entrar(amb)
    amb.passar_minutos(1)  # o primeiro sinal leva a instância desta fila ao servidor
    pasta = Path(amb.nucleo.cfg.pasta_dados)
    (pasta / "fila.bin").unlink()
    (pasta / "fila.id").unlink()  # apagou tudo: o cliente não percebe...
    amb.nucleo = amb.novo_nucleo()
    amb.nucleo.iniciar()
    entrar(amb)
    amb.passar_minutos(1)
    assert "fila_reiniciada" in amb.ocorrencias()  # ...mas o servidor percebe


def test_uso_sem_sessao_vira_ocorrencia(amb):
    amb.plataforma.primeiro_plano = False  # a tela de login não está na frente
    amb.plataforma.ocioso = 2              # e alguém mexe no notebook
    amb.avancar(seconds=1)
    amb.avancar(seconds=1)                 # não repete a cada segundo
    assert amb.ocorrencias().count("uso_sem_sessao") == 1


def test_tela_de_bloqueio_empurrada_para_tras_vira_burla_com_o_aluno(amb):
    entrar(amb)
    amb.plataforma.ocioso = 600
    amb.avancar(seconds=1)
    assert amb.nucleo.modo == N.TELA_APAGADA
    amb.plataforma.primeiro_plano = False  # a tela de bloqueio não está na frente
    amb.plataforma.ocioso = 2              # e alguém usa o notebook
    amb.avancar(seconds=1)
    ocorrencia = amb.con.execute("SELECT * FROM ocorrencias WHERE tipo = 'janela_contornada'").fetchone()
    assert ocorrencia is not None
    assert ocorrencia["aluno_id"] == amb.sessoes()[-1]["aluno_id"]  # dono da sessão bloqueada
    assert regras.severidade_da_ocorrencia("janela_contornada") == "alta"


def test_janela_minimizada_avisada_pela_tela_vira_ocorrencia(amb):
    assert amb.nucleo.janela_contornada("janela minimizada ou escondida")
    assert not amb.nucleo.janela_contornada("de novo")  # no máximo uma a cada 10 min
    amb.avancar(seconds=1)
    assert amb.ocorrencias().count("janela_contornada") == 1
    entrar(amb)
    amb.relogio.avancar(minutes=11)
    assert not amb.nucleo.janela_contornada("em sessão")  # com sessão aberta a tela fica escondida mesmo


def test_burla_mostra_aviso_na_tela_do_notebook(amb):
    amb.plataforma.primeiro_plano = False  # tela de login empurrada para trás
    amb.plataforma.ocioso = 2              # com a máquina em uso
    amb.avancar(seconds=1)
    assert amb.nucleo.aviso_atual() == regras.AVISO_BURLA_DO_LOGIN
    assert "BURLA DO LOGIN" in amb.nucleo.aviso_atual()
    eventos = []
    while not amb.nucleo.eventos.empty():
        eventos.append(amb.nucleo.eventos.get_nowait())
    assert (N.AVISO, regras.AVISO_BURLA_DO_LOGIN) in eventos
    # o aviso fica até o próximo login verificado, mesmo se o cliente reiniciar
    amb.nucleo.desligamento()
    amb.nucleo = amb.novo_nucleo()
    amb.nucleo.iniciar()
    assert amb.nucleo.aviso_atual()
    amb.plataforma.primeiro_plano = True
    assert entrar(amb).ok
    assert amb.nucleo.aviso_atual() == ""


def test_cliente_encerrado_a_forca_nao_e_burla_nem_mostra_aviso(amb):
    entrar(amb)
    amb.passar_minutos(1)
    amb.nucleo = amb.novo_nucleo()  # processo morto (ou bateria acabou); o cliente volta
    amb.nucleo.iniciar()
    assert "cliente_encerrado_a_forca" in amb.ocorrencias()  # fica registrado, como ocorrência comum
    assert regras.severidade_da_ocorrencia("cliente_encerrado_a_forca") == "normal"
    assert amb.nucleo.aviso_atual() == ""
    assert regras.ocorrencias_de_burla(amb.con) == []


def test_ocorrencia_comum_nao_mostra_aviso(amb):
    amb.nucleo.desligamento()
    (Path(amb.nucleo.cfg.pasta_dados) / "fila.bin").unlink()
    amb.nucleo = amb.novo_nucleo()
    amb.nucleo.iniciar()
    assert "fila_apagada" in amb.ocorrencias()
    assert amb.nucleo.aviso_atual() == ""


def test_uso_com_a_tela_de_login_na_frente_nao_e_ocorrencia(amb):
    amb.plataforma.ocioso = 2
    amb.avancar(seconds=1)
    assert "uso_sem_sessao" not in amb.ocorrencias()


def test_arquivo_do_cliente_alterado_muda_o_hash(tmp_path):
    import shutil
    copia = tmp_path / "cliente"
    shutil.copytree(Path(__file__).resolve().parent.parent / "cliente", copia,
                    ignore=shutil.ignore_patterns("__pycache__"))
    original = hash_da_versao(copia)
    (copia / "nucleo.py").write_text((copia / "nucleo.py").read_text() + "\n# mexido\n")
    assert hash_da_versao(copia) != original


def test_cliente_alterado_deixa_a_maquina_suspeita(amb):
    amb.nucleo.servidor.versao_hash = "f" * 64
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

    def __init__(self, acao=None):
        self.erros = []
        self.rodou_com = None
        self.acao = acao  # o que o "aluno" faz enquanto a tela está aberta

    def mostrar_erro(self, texto):
        self.erros.append(texto)

    def rodar(self, nucleo, dev=False):
        self.rodou_com = (nucleo, dev)
        if self.acao:
            self.acao(nucleo)


def test_sem_configuracao_o_cliente_explica_o_que_fazer(tmp_path, capsys):
    from cliente.principal import main
    tela = InterfaceFalsa()
    assert main(["--config", str(tmp_path / "nao-existe.json")], interface=tela) == 1
    assert len(tela.erros) == 1
    assert "configurar" in tela.erros[0] and "--token" in tela.erros[0]
    assert tela.rodou_com is None  # não chegou a abrir a tela de login
    assert "configurar" in capsys.readouterr().err  # e também sai no terminal


def test_cliente_configurado_abre_a_tela_com_o_nucleo(amb, tmp_path):
    from cliente.configuracao import gerar
    from cliente.principal import main
    config = tmp_path / "cliente.json"
    gerar(config, amb.url, "NB-ESC-01", amb.token, pasta_dados=tmp_path / "dados-main")

    def aluno_entra(nucleo):
        nucleo.iniciar()
        assert nucleo.entrar("2B", "bruno.lima@escola.example", "1234").ok

    tela = InterfaceFalsa(acao=aluno_entra)
    assert main(["--config", str(config), "--dev"], interface=tela) == 0
    nucleo, dev = tela.rodou_com
    assert dev is True and nucleo.modo == N.SESSAO
    assert tela.erros == []
    assert amb.sessoes()[-1]["origem"] == "online"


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


def test_configurar_gera_arquivo_protegido(tmp_path):
    import os
    import stat
    from cliente.principal import main
    caminho = tmp_path / "cliente.json"
    assert main(["configurar", "--servidor", "http://10.0.0.5:8080", "--maquina", "NB-ESC-07",
                 "--token", "abc", "--config", str(caminho)]) == 0
    dados = json.loads(caminho.read_text())
    assert dados["maquina"] == "NB-ESC-07" and len(dados["chave_fila"]) == 44
    if os.name == "posix":
        assert stat.S_IMODE(caminho.stat().st_mode) == 0o600
    assert main(["configurar", "--servidor", "http://x", "--maquina", "y", "--token", "z",
                 "--config", str(caminho)]) == 1  # não sobrescreve
