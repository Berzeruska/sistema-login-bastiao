"""Ajustes de 20/11/2026 (segunda rodada): quando a BURLA DO LOGIN dispara,
--dev sem trava, só rede interna e o instalador do servidor.

Nenhum teste abre janela (a janela é de mentira) e nenhum mexe no sistema:
o instalador roda em modo simulação, que só mostra os comandos."""

import os
import subprocess
from pathlib import Path

import pytest

from cliente import nucleo as N
from cliente.trava import TAMANHO_JANELA_DEV, configurar_janela, deve_reforcar
from servidor import regras
from servidor.api import criar_app
from servidor.cli import main
from servidor.rede_interna import e_endereco_interno, e_rede_interna
from tests.conftest import SENHA_ADM
from tests.test_ajustes_20nov import JanelaDeMentira
from tests.test_cliente import Ambiente, InterfaceFalsa, amb, entrar  # noqa: F401 (amb é fixture)

RAIZ = Path(__file__).resolve().parent.parent
INSTALADOR = RAIZ / "instalador" / "instalar-servidor.sh"


# ============================= 2. BURLA DO LOGIN só com a máquina em uso

def _empurrar_tela_para_tras(amb, ocioso=2):
    amb.plataforma.primeiro_plano = False
    amb.plataforma.ocioso = ocioso


def test_tela_empurrada_para_tras_com_a_maquina_em_uso_e_burla(amb):
    _empurrar_tela_para_tras(amb)
    amb.avancar(seconds=1)
    assert amb.ocorrencias() == ["uso_sem_sessao"]
    assert len(regras.ocorrencias_de_burla(amb.con)) == 1


def test_maquina_parada_nao_e_burla(amb):
    _empurrar_tela_para_tras(amb, ocioso=120)  # ninguém mexe: não está em uso
    amb.avancar(seconds=1)
    assert not amb.nucleo.janela_contornada("minimizada")
    amb.avancar(seconds=1)
    assert amb.ocorrencias() == []


def test_tela_do_windows_bloqueada_nao_e_burla(amb):
    _empurrar_tela_para_tras(amb)
    amb.plataforma.bloqueada = True  # a tela do Windows (Win+L) fica na frente
    amb.avancar(seconds=1)
    assert not amb.nucleo.janela_contornada("o Windows escondeu a janela")
    amb.avancar(seconds=1)
    assert amb.ocorrencias() == []


def test_desligamento_normal_nao_e_burla(amb):
    entrar(amb)
    amb.nucleo.outro_aluno()
    amb.nucleo.desligamento()  # o Windows desligando esconde as janelas
    _empurrar_tela_para_tras(amb)
    assert not amb.nucleo.janela_contornada("janela escondida no desligamento")
    amb.nucleo.ciclo()
    assert "uso_sem_sessao" not in amb.ocorrencias() and "janela_contornada" not in amb.ocorrencias()


def test_bateria_ou_falta_de_energia_nao_e_burla(amb):
    entrar(amb)
    amb.passar_minutos(1)
    amb.nucleo = amb.novo_nucleo()  # desligou de repente; o cliente volta depois
    amb.nucleo.iniciar()
    assert amb.ocorrencias() == ["cliente_encerrado_a_forca"]  # ocorrência comum
    assert regras.ocorrencias_de_burla(amb.con) == []
    assert regras.burlas_nao_verificadas(amb.con) == 0
    assert amb.nucleo.aviso_atual() == ""


def test_cliente_encerrado_a_forca_fora_da_lista_de_burla():
    assert "cliente_encerrado_a_forca" not in regras.TIPOS_BURLA_DO_LOGIN
    assert set(regras.TIPOS_BURLA_DO_LOGIN) == {"uso_sem_sessao", "janela_contornada"}


def test_chaves_gravadas_na_cadeia_nao_mudaram():
    """A troca de nome é só na exibição: os tipos gravados (que entram no hash) são os mesmos."""
    assert {"uso_sem_sessao", "janela_contornada", "cliente_encerrado_a_forca"} <= regras.TIPOS_OCORRENCIA_DO_CLIENTE


# ================================================ 4. --dev nunca liga a trava

def test_dev_abre_janela_comum_que_fecha():
    janela, fechou = JanelaDeMentira(), []
    janela.geometry = lambda tamanho: janela.chamadas.append(("geometry", tamanho))
    configurar_janela(janela, dev=True, ao_fechar_dev=lambda: fechou.append(True))
    assert janela.atributos == {"-fullscreen": False, "-topmost": False}
    assert ("geometry", TAMANHO_JANELA_DEV) in janela.chamadas
    janela.protocolos["WM_DELETE_WINDOW"]()
    assert fechou == [True]  # o X fecha de verdade


def test_sem_dev_a_trava_liga():
    janela = JanelaDeMentira()
    configurar_janela(janela, dev=False, ao_fechar_dev=lambda: None)
    assert janela.atributos == {"-fullscreen": True, "-topmost": True}


@pytest.mark.parametrize("modo", [N.LOGIN, N.TELA_APAGADA, N.SESSAO, N.MANUTENCAO])
def test_dev_nunca_reaparece_a_cada_250_ms(modo):
    assert not deve_reforcar(modo, dev=True)
    assert deve_reforcar(modo, dev=False) == (modo in (N.LOGIN, N.TELA_APAGADA))


def test_tela_tk_passa_o_dev_para_a_trava():
    fonte = (RAIZ / "cliente" / "tela.py").read_text(encoding="utf-8")
    assert "configurar_janela(self.root, dev, self._fechar_dev)" in fonte
    assert fonte.count("deve_reforcar(self.nucleo.modo, self.dev)") == 2
    assert '"-fullscreen"' not in fonte and '"-topmost", True)\n            janela.protocol' in fonte


@pytest.mark.parametrize("argumentos,vigia", [(["--dev"], False), ([], True)])
def test_dev_desliga_a_vigia_de_burla(amb, tmp_path, argumentos, vigia):
    from cliente.configuracao import gerar
    from cliente.principal import main as main_cliente
    config = tmp_path / "cliente.json"
    gerar(config, amb.url, "NB-ESC-01", amb.token, pasta_dados=tmp_path / "dados-dev")
    tela = InterfaceFalsa()
    assert main_cliente(["--config", str(config), *argumentos], interface=tela) == 0
    nucleo, dev = tela.rodou_com
    assert (dev, nucleo.vigiar_burla) == (bool(argumentos), vigia)


def test_sem_vigia_janela_fora_da_frente_nao_e_burla(amb):
    amb.nucleo.vigiar_burla = False  # como no --dev
    _empurrar_tela_para_tras(amb)
    amb.avancar(seconds=1)
    assert not amb.nucleo.janela_contornada("janela comum do --dev")
    assert amb.ocorrencias() == []


# ================================================== 5. só rede interna

@pytest.mark.parametrize("endereco", ["127.0.0.1", "192.168.1.50", "10.0.0.7", "172.20.3.4", "::1",
                                      "::ffff:192.168.0.9", "fe80::1"])
def test_enderecos_internos(endereco):
    assert e_endereco_interno(endereco)


@pytest.mark.parametrize("endereco", ["8.8.8.8", "200.160.2.3", "172.32.0.1", "2001:4860::8888", "", None, "x"])
def test_enderecos_da_internet_sao_recusados(endereco):
    assert not e_endereco_interno(endereco)


def test_servidor_recusa_pedido_que_vem_da_internet(caminho_banco, con, cfg, relogio):
    cliente = criar_app(caminho_banco, cfg, relogio=relogio).test_client()
    de_fora = cliente.get("/painel/login", environ_base={"REMOTE_ADDR": "200.160.2.3"})
    assert de_fora.status_code == 403 and de_fora.json["erro"] == "fora_da_rede_interna"
    assert cliente.post("/api/notebook/login", json={}, environ_base={"REMOTE_ADDR": "8.8.8.8"}).status_code == 403
    assert cliente.get("/painel/login", environ_base={"REMOTE_ADDR": "192.168.1.50"}).status_code == 200


def test_mostrar_endereco_para_os_notebooks(capsys):
    assert main(["mostrar-endereco", "--ip", "192.168.1.23", "--porta", "8080"]) == 0
    saida = capsys.readouterr().out
    assert "http://192.168.1.23:8080" in saida and "Porta: 8080" in saida
    assert "--servidor http://192.168.1.23:8080" in saida and "/painel/" in saida


def test_mostrar_endereco_recusa_ip_publico(capsys):
    assert main(["mostrar-endereco", "--ip", "200.160.2.3"]) == 1
    assert "internet" in capsys.readouterr().err


def test_criar_adm_se_nao_existir_nao_falha_na_reinstalacao(tmp_path, monkeypatch, capsys):
    banco = tmp_path / "b.sqlite3"
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": SENHA_ADM)
    assert main(["--banco", str(banco), "criar-adm", "--se-nao-existir"]) == 0
    assert main(["--banco", str(banco), "criar-adm", "--se-nao-existir"]) == 0
    assert "já existe" in capsys.readouterr().out
    assert main(["--banco", str(banco), "criar-adm"]) == 1  # sem a opção, continua avisando


def test_sequencia_do_instalador_funciona_de_verdade(tmp_path, monkeypatch, capsys):
    """Os comandos do servidor que o instalador roda, numa pasta temporária."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("servidor.cli.getpass.getpass", lambda _t="": SENHA_ADM)
    assert main(["instalar", "--iteracoes-pin", "20000"]) == 0
    assert main(["iniciar-banco"]) == 0
    assert main(["criar-adm", "--se-nao-existir"]) == 0
    assert (tmp_path / "config" / "servidor.json").exists() and (tmp_path / "dados" / "bastiao.sqlite3").exists()
    assert main(["instalar"]) == 1  # reinstalar nunca troca o pepper


# ======================================================== 5. instalador

def _simular(**variaveis):
    ambiente = {**os.environ, "BASTIAO_SIMULAR": "1", **variaveis}
    return subprocess.run(["bash", str(INSTALADOR)], capture_output=True, text=True, env=ambiente, timeout=60)


def test_instalador_sem_erro_de_sintaxe():
    assert subprocess.run(["bash", "-n", str(INSTALADOR)]).returncode == 0
    assert os.access(INSTALADOR, os.X_OK)


def test_instalador_deixa_tudo_configurado():
    r = _simular(BASTIAO_REDE="192.168.1.0/24")
    assert r.returncode == 0, r.stderr
    saida = r.stdout
    for esperado in (
        "apt-get install -y python",                       # dependências
        "adduser --system --group --home /opt/bastiao bastiao",
        "-m servidor instalar",                            # configuração (pepper)
        "-m servidor iniciar-banco",                       # banco
        "-m servidor criar-adm --se-nao-existir",          # senha do adm
        "ExecStart=/opt/bastiao/.venv/bin/python -m servidor rodar --host 0.0.0.0 --porta 8080",  # waitress
        "WantedBy=multi-user.target",
        "systemctl enable --now bastiao",                  # inicia junto com o sistema
        "ufw default deny incoming",
        "ufw allow from 192.168.1.0/24 to any port 8080 proto tcp",  # só a rede interna
        "ufw --force enable",
        "-m servidor mostrar-endereco --porta 8080",       # mostra endereço e porta
    ):
        assert esperado in saida, esperado
    # reinstalar não apaga nada: config/, dados/ e ancoras/ ficam fora da cópia
    assert "--exclude=./config --exclude=./dados --exclude=./ancoras" in saida
    assert "0.0.0.0/0" not in saida and "allow 8080" not in saida  # nunca "aberto para todos"


def test_instalador_aceita_outra_porta():
    saida = _simular(BASTIAO_REDE="10.1.0.0/16", BASTIAO_PORTA="9090").stdout
    assert "ufw allow from 10.1.0.0/16 to any port 9090 proto tcp" in saida
    assert "--porta 9090" in saida


@pytest.mark.parametrize("rede", ["200.160.0.0/16", "0.0.0.0/0", "8.8.8.0/24"])
def test_instalador_recusa_abrir_para_a_internet(rede):
    r = _simular(BASTIAO_REDE=rede)
    assert r.returncode != 0
    assert "não é uma rede interna" in r.stderr
    assert "ufw allow" not in r.stdout


def test_rede_interna_do_firewall():
    assert e_rede_interna("192.168.1.0/24") and e_rede_interna("10.0.0.0/8")
    assert not e_rede_interna("0.0.0.0/0") and not e_rede_interna("200.160.0.0/16")


# ======================================================= 1, 5 e 7. documentos

def test_documentos_falam_burla_do_login_e_nao_mais_uso_indevido():
    for caminho in ("CLAUDE.md", "docs/ESPECIFICACAO.md", "docs/INSTALACAO.md"):
        texto = (RAIZ / caminho).read_text(encoding="utf-8")
        assert "BURLA DO LOGIN" in texto, caminho
        assert "USO INDEVIDO" not in texto.replace("antes \"USO INDEVIDO\"", ""), caminho


def test_instalacao_descreve_o_modelo_da_operadora():
    texto = (RAIZ / "docs" / "INSTALACAO.md").read_text(encoding="utf-8")
    assert "instalar-servidor.sh" in texto
    assert "máquina da operadora" in texto
    assert "só rede interna" in texto.lower()


def test_claude_md_registra_o_escopo_do_modulo_4():
    texto = (RAIZ / "CLAUDE.md").read_text(encoding="utf-8")
    modulo4 = texto.split("4. **Coletor de eventos do Windows**")[1].split("5. **Tela de distribuição")[0]
    assert "Ctrl+Alt+Del" in modulo4
    assert "logon ativo sem sessão do Bastião" in modulo4 and "BURLA DO LOGIN" in modulo4
    assert "41" in modulo4 and "6008" in modulo4
