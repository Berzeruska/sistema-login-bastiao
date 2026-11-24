"""Implantação no VPS: tudo parametrizado, nada fixo no código.

Aqui, a configuração, os arquivos gerados e o backup. A instalação de verdade é
provada em implantar/teste/maquina_limpa.py, numa máquina descartável."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from implantar import backup as B
from implantar import conf as C
from implantar import modelos
from implantar.__main__ import main
from servidor import cadeia
from servidor.banco import conectar

RAIZ = Path(__file__).resolve().parent.parent
BASE = {"DOMINIO": "bastiao.escola.dev.br"}
OUTROS = {"DOMINIO": "registro.nucleo.dev.br", "EMAIL_CERTIFICADO": "ti@nucleo.dev.br", "PORTA": "18471",
          "USUARIO": "registro", "PASTA_PROGRAMA": "/srv/r/programa", "PASTA_DADOS": "/srv/r/dados",
          "ARQUIVO_SERVIDOR_JSON": "/etc/r/segredos/servidor.json", "ARQUIVO_ANCORA": "/srv/r/provas/a.jsonl",
          "ARQUIVO_CADDY": "/etc/caddy/outro", "BACKUP_BANCO": "/mnt/x/banco",
          "BACKUP_ANCORA": "copias@outro.dev.br:/guarda/ancora", "BACKUP_HORA": "03:15"}


def _conf(**mais):
    return C.ler_texto("".join(f"{k}={v}\n" for k, v in {**BASE, **mais}.items()))


# ============================================================ configuração

def test_exemplo_traz_todas_as_chaves_com_o_valor_padrao():
    texto = (RAIZ / "implantar" / "implantacao.conf.exemplo").read_text(encoding="utf-8")
    valores = dict(re.findall(r"^([A-Z_]+)=(.*)$", texto, re.M))
    assert valores == C.PADRAO
    with pytest.raises(C.ErroConf, match="preencha o DOMINIO"):  # não há domínio embutido
        C.ler_texto(texto)


@pytest.mark.parametrize("linha", [
    "DOMINIO=https://x.dev.br", "DOMINIO=x.dev.br/painel", "DOMINIO=x.dev.br:8443", "DOMINIO=200.1.2.3",
    "DOMINIO=x.dev.br {", "DOMINIO=a b.dev.br", "DOMINIO=*.dev.br", "DOMINIO=bastiao.exemplo", "DOMINIO=x.example",
    "PORTA=80", "PORTA=2019", "PORTA=8080 ", "PORTA=99999", "PORTA=abc", "USUARIO=root", "USUARIO=a b", "USUARIO=-x",
    "PASTA_PROGRAMA=opt/x", "PASTA_PROGRAMA=/opt", "PASTA_PROGRAMA=/opt/../etc", "PASTA_PROGRAMA=/opt/a b",
    "PASTA_PROGRAMA=/home/x", "PASTA_PROGRAMA=/usr/x", "PASTA_PROGRAMA=/etc/x", "PASTA_DADOS=/tmp/x",
    "PASTA_DADOS=/opt/bastiao/dados", "PASTA_PROGRAMA=/var/lib/bastiao/programa", "PASTA_DADOS=/opt/x$(id)",
    "ARQUIVO_SERVIDOR_JSON=/var/lib/bastiao/servidor.json", "ARQUIVO_SERVIDOR_JSON=/opt/bastiao/servidor.json",
    "ARQUIVO_ANCORA=/opt/bastiao/a.jsonl", "ARQUIVO_ANCORA=/etc/x/a.jsonl", "CERTIFICADO=nenhum",
    "EMAIL_CERTIFICADO=x", "EMAIL_CERTIFICADO=a@b.c}", "BACKUP_HORA=25:00", "BACKUP_HORA=2:30", "BACKUP_MESMO_DISCO=x",
    "BACKUP_BANCO=/mnt/so-um", "CHAVE=1", "sem igual", "PORTA=8080\nPORTA=8081",
])
def test_valor_invalido_e_recusado(linha):
    if linha == "PORTA=8080 ":  # espaço em volta não é erro
        assert C.ler_texto(f"DOMINIO=x.dev.br\n{linha}").porta == 8080
        return
    texto = linha if linha.startswith("DOMINIO=") else f"DOMINIO=x.dev.br\n{linha}"
    with pytest.raises(C.ErroConf):
        C.ler_texto(texto)


@pytest.mark.parametrize("banco,ancora", [
    ("/mnt/x", "/mnt/x"), ("/mnt/x", "/mnt/x/ancora"), ("/mnt/x/banco", "/mnt/x"), ("u@h.br:/x", "u@h.br:/x/y"),
    ("/var/lib/bastiao/copias", "/mnt/y"), ("/opt/bastiao/copias", "/mnt/y"), ("/etc/bastiao", "/mnt/y"),
    ("/home/x", "/mnt/y"), ("-oProxyCommand=x@h.br:/x", "/mnt/y"), ("u@-h:/x", "/mnt/y"), ("u@h.br:x", "/mnt/y"),
    ("u@h.br:/x;id", "/mnt/y"), ("u@h.br:/x y", "/mnt/y")])
def test_destino_de_backup_invalido(banco, ancora):
    with pytest.raises(C.ErroConf):
        _conf(BACKUP_BANCO=banco, BACKUP_ANCORA=ancora)


def test_certificado_interno_so_para_teste_aceita_dominio_de_exemplo():
    assert "tls internal" in modelos.caddyfile(_conf(DOMINIO="x.example", CERTIFICADO="interno"))
    assert "tls internal" not in modelos.caddyfile(_conf())


# ======================================================== arquivos gerados

def test_tudo_vem_da_configuracao():
    arquivos = modelos.gerar(_conf(**OUTROS), "/etc/r/implantacao.conf")
    tudo = "\n".join(arquivos) + "\n".join(t for t, _ in arquivos.values())
    for valor in (v for k, v in OUTROS.items() if k not in ("BACKUP_ANCORA", "ARQUIVO_ANCORA")):
        assert valor in tudo, valor
    assert " /srv/r/provas -/mnt/x/banco\n" in tudo  # a pasta da âncora; o arquivo e o destino remoto são lidos na hora
    padroes = [v for k, v in C.PADRAO.items() if v.startswith("/")] + ["8080", "02:30", "User=bastiao\n"]
    for padrao in padroes:
        assert padrao not in tudo, padrao
    assert not re.search(r"@[A-Z_]+@", tudo)  # nenhum campo por preencher


def test_nenhum_dominio_fixo_nos_modelos():
    for modelo in modelos.PASTA.iterdir():
        texto = modelo.read_text(encoding="utf-8")
        assert not re.search(r"\.(br|com|org|net)\b|/mnt/|/opt/|/var/|/etc/", texto), modelo.name


def test_caddyfile():
    texto = modelos.caddyfile(_conf(**OUTROS))
    assert "reverse_proxy 127.0.0.1:18471" in texto and "registro.nucleo.dev.br {" in texto
    assert "email ti@nucleo.dev.br" in texto and "email" not in modelos.caddyfile(_conf())
    assert "trusted_proxies" not in texto  # X-Forwarded-* do cliente não vale
    assert texto.count("{") == texto.count("}")


def test_servico_isolado_e_um_processo_so():
    texto = modelos.gerar(_conf(), "/etc/b/c.conf")["/etc/systemd/system/bastiao.service"][0]
    for trecho in ("User=bastiao", "ProtectSystem=strict", "ReadWritePaths=/var/lib/bastiao\n", "NoNewPrivileges=yes",
                   "CapabilityBoundingSet=\n", "ProtectHome=yes", "IPAddressDeny=any", "IPAddressAllow=localhost",
                   "Restart=on-failure", "UMask=0077", "-m servidor rodar --porta 8080\n"):
        assert trecho in texto, trecho
    assert "--host" not in texto and texto.count("ExecStart=") == 1


def test_sem_destino_nao_ha_timer_de_backup():
    assert not [c for c in modelos.gerar(_conf(), "/etc/b/c.conf") if "backup" in c]


def test_backup_agendado_na_hora_de_brasilia():
    arquivos = modelos.gerar(_conf(**OUTROS), "/etc/r/implantacao.conf")
    assert "03:15:00 America/Sao_Paulo" in arquivos["/etc/systemd/system/bastiao-backup.timer"][0]
    servico = arquivos["/etc/systemd/system/bastiao-backup.service"][0]
    assert " -/mnt/x/banco\n" in servico
    # um disco que não monta não pode impedir o backup de começar (achado no ensaio do Actions)
    assert "RequiresMountsFor" not in servico and "remote-fs.target" in servico
    assert "outro.dev.br" not in servico  # o destino remoto é lido do conf na hora


def test_gerar_nao_instala_nada(tmp_path, capsys):
    conf = tmp_path / "c.conf"
    conf.write_text("DOMINIO=x.dev.br\n")
    assert main(["gerar", "--conf", str(conf), "--saida", str(tmp_path / "ver")]) == 0
    assert (tmp_path / "ver/etc/caddy/Caddyfile").exists() and "Nada foi instalado" in capsys.readouterr().out
    assert main(["conferir", "--conf", str(conf)]) == 0 and "sem destino de backup" in capsys.readouterr().out
    conf.write_text("DOMINIO=\n")
    assert main(["conferir", "--conf", str(conf)]) == 1


def test_instalar_exige_root(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("implantar.__main__.os.geteuid", lambda: 1000)
    conf = tmp_path / "c.conf"
    conf.write_text("DOMINIO=x.dev.br\n")
    assert main(["instalar", "--conf", str(conf)]) == 1 and "sudo" in capsys.readouterr().err


def test_teste_da_maquina_limpa_se_recusa_a_rodar_aqui():
    r = subprocess.run([sys.executable, str(RAIZ / "implantar/teste/maquina_limpa.py")], capture_output=True, text=True)
    assert r.returncode == 1 and "descartável" in r.stderr


def test_producao_nao_instala_o_pytest():
    assert "pytest" not in (RAIZ / "requirements-servidor.txt").read_text()
    assert (RAIZ / "requirements.txt").read_text().startswith("-r requirements-servidor.txt\n")


# ================================================================== backup

@pytest.fixture
def cena(com_pin, caminho_banco, tmp_path):
    """Um Bastião com dados e dois destinos (no mesmo disco, que aqui é aceito)."""
    class Cena:
        con = com_pin.con
        destinos = [tmp_path / "banco", tmp_path / "ancora"]
        ancora = tmp_path / "provas" / "a.jsonl"
        avisos = []

        def conf(self, **mais):
            dados = tmp_path / "dados"
            dados.mkdir(exist_ok=True)
            valores = {**vars(_conf(BACKUP_BANCO="/mnt/a", BACKUP_ANCORA="/mnt/b")), "pasta_dados": str(dados),
                       "arquivo_ancora": str(self.ancora), "backup_banco": C.Destino(str(self.destinos[0])),
                       "backup_ancora": C.Destino(str(self.destinos[1])), "backup_mesmo_disco": True, **mais}
            return C.Conf(**valores)

        def fazer(self, agora=None, **mais):
            self.avisos.clear()
            return B.fazer(self.conf(**mais), agora or com_pin.relogio(), avisar=self.avisos.append)
    c = Cena()
    c.conf()
    for d in c.destinos:
        d.mkdir()
    (tmp_path / "dados" / "bastiao.sqlite3").unlink(missing_ok=True)
    from servidor.banco import copiar_banco
    copiar_banco(com_pin.con, tmp_path / "dados" / "bastiao.sqlite3", com_pin.relogio())
    c.banco = tmp_path / "dados" / "bastiao.sqlite3"
    c.relogio = com_pin.relogio
    return c


def test_backup_copia_banco_e_ancora_para_destinos_separados(cena):
    assert cena.fazer() == 0
    (copia,), (ancora,) = (list(d.iterdir()) for d in cena.destinos)
    assert copia.name == "bastiao-2026-11-18-080000.sqlite3" and ancora.name == "ancoras-2026-11-18-080000.jsonl"
    assert copia.stat().st_mode & 0o777 == 0o600 and ancora.read_bytes() == cena.ancora.read_bytes()
    con = conectar(copia)
    assert cadeia.verificar_tudo(con, ancora) == [] and con.execute("SELECT COUNT(*) FROM alunos").fetchone()[0] > 0
    con.close()
    assert [p.name for p in cena.banco.parent.iterdir() if p.name.startswith(".backup")] == []


def test_backup_nunca_sobrescreve(cena):
    assert cena.fazer() == 0
    antes = {p: p.read_bytes() for d in cena.destinos for p in d.iterdir()}
    assert cena.fazer() == 1 and "nada foi sobrescrito" in "".join(cena.avisos)  # mesmo segundo
    cena.relogio.avancar(days=1)
    assert cena.fazer() == 0
    assert all(p.read_bytes() == conteudo for p, conteudo in antes.items())
    assert len(list(cena.destinos[0].iterdir())) == 2


def test_disco_nao_montado_e_recusado_e_nada_e_criado(cena):
    assert cena.fazer(backup_mesmo_disco=False) == 1
    assert "mesmo disco" in "".join(cena.avisos) and not list(cena.destinos[0].iterdir())
    cena.relogio.avancar(seconds=1)
    cena.destinos[0].rmdir()
    assert cena.fazer() == 1 and not cena.destinos[0].exists()  # não cria a pasta que falta
    assert len(list(cena.destinos[1].iterdir())) == 1           # e o outro destino recebe a dele


def test_cadeia_quebrada_ainda_copia_mas_avisa_e_nao_ancora(cena):
    assert cena.fazer() == 0
    ancora = cena.ancora.read_bytes()
    con = conectar(cena.banco)
    con.execute("UPDATE auditoria SET alvo = 'x' WHERE id = 1")
    con.close()
    cena.relogio.avancar(days=1)
    assert cena.fazer() == 2 and "CADEIA" in "".join(cena.avisos)
    assert cena.ancora.read_bytes() == ancora and len(list(cena.destinos[0].iterdir())) == 2


def test_copia_que_sai_diferente_e_denunciada(cena, monkeypatch):
    original = B.shutil.copyfileobj
    monkeypatch.setattr(B.shutil, "copyfileobj", lambda e, s: (original(e, s), s.write(b"x")))
    assert cena.fazer() == 1 and "diferente do original" in "".join(cena.avisos)


def test_queda_no_meio_nao_deixa_pedaco(cena, monkeypatch):
    def cair(entrada, saida):
        saida.write(b"pedaco")
        raise OSError("disco cheio")
    monkeypatch.setattr(B.shutil, "copyfileobj", cair)
    assert cena.fazer() == 1 and "disco cheio" in "".join(cena.avisos)
    assert not list(cena.destinos[0].iterdir())


def test_sem_banco_nao_cria_um_vazio(cena):
    cena.banco.unlink()
    with pytest.raises(B.ErroBackup, match="não existe"):
        cena.fazer()
    assert not cena.banco.exists()


def test_rsync_com_servidor_conhecido_e_sem_sobrescrever():
    conf = _conf(BACKUP_BANCO="u@h.dev.br:/x/banco", BACKUP_ANCORA="u@h.dev.br:/x/ancora", BACKUP_CHAVE_SSH="/etc/b/id")
    enviar, conferir = B.comandos_rsync(Path("/d/a.sqlite3"), conf.backup_banco, conf)
    ssh = enviar[enviar.index("-e") + 1]
    assert "StrictHostKeyChecking=yes" in ssh and "BatchMode=yes" in ssh and "-i /etc/b/id" in ssh
    assert "--ignore-existing" in enviar and "--delete" not in enviar + conferir
    assert "--checksum" in conferir and "--dry-run" in conferir
    assert enviar[-2:] == ["/d/a.sqlite3", "u@h.dev.br:/x/banco/"]


def test_o_servidor_json_nunca_entra_no_backup():
    assert "arquivo_servidor_json" not in (RAIZ / "implantar" / "backup.py").read_text(encoding="utf-8")


# ==================================================================== guia

def test_guia_lista_todas_as_chaves_com_o_padrao_certo():
    guia = (RAIZ / "docs" / "INSTALACAO.md").read_text(encoding="utf-8")
    tabela = guia.split("| Chave do `implantacao.conf`")[1].split("\n\n")[0]
    for chave, padrao in C.PADRAO.items():
        (linha,) = [l for l in tabela.splitlines() if f"`{chave}`" in l.split("|")[1:2][0]]
        assert (f"`{padrao}`" if padrao else "(vazio") in linha.split("|")[3], chave


def test_comandos_do_guia_existem():
    guia = (RAIZ / "docs" / "INSTALACAO.md").read_text(encoding="utf-8")
    programa = (RAIZ / "implantar" / "__main__.py").read_text(encoding="utf-8")
    citados = re.findall(r"python3 -m implantar (\w+)([^\n]*)", guia)
    assert {c for c, _ in citados} == {"conferir", "gerar", "instalar"}
    for _, resto in citados:
        for opcao in re.findall(r"--[a-z-]+", resto):
            assert f'"{opcao}"' in programa, opcao
