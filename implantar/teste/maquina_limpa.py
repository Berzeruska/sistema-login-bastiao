"""Instala o Bastião de verdade numa máquina DESCARTÁVEL e prova que funciona.

    sudo BASTIAO_MAQUINA_DESCARTAVEL=sim python3 implantar/teste/maquina_limpa.py

Roda como root, instala serviços e apaga os dados que ele mesmo criou: nunca numa
máquina que tenha um Bastião. Domínio, dados e senhas são fictícios.
"""

import json
import os
import pwd
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
# Nada aqui é o padrão: prova que domínio, porta e caminhos vêm mesmo da configuração.
DOMINIO, PORTA, USUARIO = "bastiao.escola.example", 18471, "registro"
CONF = Path("/etc/registro-notebooks/implantacao.conf")
JSON = Path("/etc/registro-notebooks/segredos/servidor.json")
PROGRAMA, DADOS = Path("/srv/registro/programa"), Path("/srv/registro/dados")
ANCORA = Path("/srv/registro/provas/ancoras.jsonl")
COPIAS, COPIAS_ANCORA = Path("/copias-banco"), Path("/copias-ancora")  # (/mnt já é outro disco em alguns servidores)
REMOTO = "copias"
VALORES = {"DOMINIO": DOMINIO, "CERTIFICADO": "interno", "PORTA": PORTA, "USUARIO": USUARIO,
           "PASTA_PROGRAMA": PROGRAMA, "PASTA_DADOS": DADOS, "ARQUIVO_SERVIDOR_JSON": JSON, "ARQUIVO_ANCORA": ANCORA}
LOCAL = {"BACKUP_BANCO": COPIAS, "BACKUP_ANCORA": COPIAS_ANCORA, "BACKUP_HORA": "03:15"}
BASTIAO = str(PROGRAMA / "bastiao")
SEMEAR = '''
import json, sys
from servidor import configuracao, regras
from servidor.banco import agora_utc, conectar
con = conectar(sys.argv[1]); cfg = configuracao.carregar_configuracao(sys.argv[2]); agora = agora_utc()
adm, prof = "senha-do-adm-ficticia", "senha-do-professor"
regras.criar_adm(con, agora, adm)
prof_id = regras.criar_professor(con, agora, adm, "prof.maria", "Maria", prof)
regras.importar_alunos(con, agora, adm, sys.argv[3], dominios=("escola.example",))
token = regras.registrar_maquina(con, agora, adm, "NB-ESC-01", "01")
regras.liberar_cadastro(con, agora, prof_id, "2B")
regras.cadastrar_pin(con, agora, cfg, "bruno.lima@escola.example", "2B", "1234", "1234")
print(token)
'''


def rodar(*comando, certo=True, **opcoes):
    r = subprocess.run([str(c) for c in comando], capture_output=True, text=True, stdin=subprocess.DEVNULL, **opcoes)
    if certo and r.returncode != 0:
        raise SystemExit(f"FALHOU: {' '.join(map(str, comando))}\n{r.stdout}\n{r.stderr}")
    return r


def conferir(certo, texto):
    print(("  ok   " if certo else "  FALHA ") + texto, flush=True)
    if not certo:
        print(rodar("journalctl", "-n", "40", "--no-pager", certo=False).stdout, flush=True)
        raise SystemExit(1)


def titulo(texto):
    print(texto, flush=True)


def gravar_conf(**mais):
    CONF.parent.mkdir(parents=True, exist_ok=True)
    CONF.write_text("".join(f"{k}={v}\n" for k, v in {**VALORES, **mais}.items()), encoding="utf-8")


def instalar(*opcoes, certo=True):
    return rodar(sys.executable, "-m", "implantar", "instalar", "--conf", CONF, *opcoes, certo=certo, cwd=RAIZ)


def curl(caminho, *opcoes, esquema="https", corpo=False):
    saida = [] if corpo else ["-o", "/dev/null", "-w", "%{http_code} %{redirect_url}"]
    ca = "/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt"
    return rodar("curl", "-sS", "--max-time", "10", "--cacert", ca, *saida, *opcoes,
                 f"{esquema}://{DOMINIO}{caminho}", certo=False).stdout.strip()


def esperar(condicao, texto, segundos=30):
    fim = time.monotonic() + segundos
    while time.monotonic() < fim:
        if condicao():
            return conferir(True, texto)
        time.sleep(0.3)
    conferir(False, texto)


def entrar(token, pin="1234"):
    corpo = json.dumps({"email": "bruno.lima@escola.example", "turma": "2B", "pin": pin})
    return json.loads(curl("/api/notebook/login", "-H", f"Authorization: Bearer {token}", "-H",
                           "Content-Type: application/json", "-d", corpo, corpo=True) or "{}")


def como_servico(*comando, certo=True):
    return rodar("runuser", "-u", USUARIO, "--", *comando, certo=certo)


def rodada_do_backup():
    return rodar("systemctl", "show", "bastiao-backup.service", "-P", "InvocationID").stdout.strip()


def backup(certo=True):
    # Zera o limite do systemd (5 partidas em 10 s): um backup por dia nunca chega nele; este teste, sim.
    rodar("systemctl", "reset-failed", "bastiao-backup.service", certo=False)
    anterior = rodada_do_backup()
    r = rodar("systemctl", "start", "bastiao-backup.service", certo=False)
    marca = rodada_do_backup()
    if marca == anterior:
        conferir(False, f"o backup nem começou: {r.stderr.strip()}")
    rodar("journalctl", "--sync", certo=False)
    registro = rodar("journalctl", f"_SYSTEMD_INVOCATION_ID={marca}", "--no-pager", "-o", "cat").stdout
    if certo:
        conferir(r.returncode == 0, "backup: " + registro.strip().replace("\n", " | "))
    return r.returncode, registro


def modo(caminho):
    return oct(Path(caminho).stat().st_mode & 0o777)


# ---------------------------------------------------------------- etapas

def recusas_antes_de_instalar():
    titulo("Recusas antes de mexer em qualquer coisa")
    gravar_conf()
    Path("/etc/caddy").mkdir(exist_ok=True)
    Path("/etc/caddy/Caddyfile").write_text("# de outro site\n:80 {\n}\n")
    r = instalar(certo=False)
    conferir(r.returncode == 1 and "não é do Bastião" in r.stderr, "não toca num Caddyfile alheio sem a opção")
    conferir(not PROGRAMA.exists() and not JSON.exists(), "e nada foi instalado")
    CONF.chmod(0o666)
    r = instalar("--substituir-caddyfile", certo=False)
    conferir(r.returncode == 1 and "precisa ser do root" in r.stderr, "recusa um conf que outros podem alterar")
    CONF.chmod(0o644)
    gravar_conf(ARQUIVO_ANCORA="/var/lib/ancoras.jsonl")
    antes = Path("/var/lib").stat()
    r = instalar("--substituir-caddyfile", certo=False)
    conferir(r.returncode == 1 and Path("/var/lib").stat().st_uid == antes.st_uid
             and Path("/var/lib").stat().st_mode == antes.st_mode, "não assume uma pasta do sistema (/var/lib)")


def instalacao():
    titulo("Instalação")
    gravar_conf()
    saida = instalar("--substituir-caddyfile").stdout
    conferir("SEM BACKUP" in saida, "sem destino de backup, avisa")
    guardados = list(Path("/etc/caddy").glob("Caddyfile.antes-do-bastiao-*"))
    conferir(len(guardados) == 1 and "de outro site" in guardados[0].read_text(), "guardou o Caddyfile anterior")
    esperar(lambda: curl("/painel/login").startswith("200"), "https abre o painel, com certificado conferido")
    conferir(curl("/painel/login", esquema="http").startswith("308 https://"), "http vira https")
    r = rodar("curl", "-s", f"http://127.0.0.1:{PORTA}/painel/login", certo=False).stdout
    conferir("https_obrigatorio" in r, "direto na porta interna: recusado")
    escuta = rodar("ss", "-ltnH").stdout
    conferir([l.split()[3] for l in escuta.splitlines() if f":{PORTA}" in l] == [f"127.0.0.1:{PORTA}"],
             "a porta interna só existe em 127.0.0.1")
    cabecalhos = curl("/painel/login", "-D", "-", "-o", "/dev/null", corpo=True).lower()
    conferir("strict-transport-security" in cabecalhos, "HSTS ligado")
    conferir(curl("/painel/login", "-H", "X-Forwarded-Proto: http", "-H", "X-Forwarded-For: 8.8.8.8").startswith("200"),
             "cabeçalho X-Forwarded inventado pelo cliente é ignorado")


def permissoes():
    titulo("Permissões")
    conferir((modo(JSON), JSON.owner(), JSON.group()) == ("0o640", "root", USUARIO), "servidor.json: root, o serviço só lê")
    conferir((modo(DADOS), DADOS.owner()) == ("0o700", USUARIO), "dados: só o serviço")
    conferir(modo(DADOS / "bastiao.sqlite3") == "0o600", "banco: 0600")
    conferir(como_servico("sh", "-c", f"echo x >> {PROGRAMA}/servidor/api.py", certo=False).returncode != 0,
             "o serviço não altera o próprio código")
    conferir(como_servico("sh", "-c", f"echo x >> {JSON}", certo=False).returncode != 0, "nem o servidor.json")
    conferir(rodar("runuser", "-u", "nobody", "--", "cat", JSON, certo=False).returncode != 0,
             "outro usuário não lê o servidor.json")
    pid = rodar("systemctl", "show", "bastiao", "-P", "MainPID").stdout.strip()
    estado = dict(l.split(":", 1) for l in Path(f"/proc/{pid}/status").read_text().splitlines())
    conferir(estado["Uid"].split()[0] == str(pwd.getpwnam(USUARIO).pw_uid), "roda como o usuário do serviço")
    conferir(int(estado["CapEff"], 16) == 0 and estado["NoNewPrivs"].strip() == "1", "sem privilégio nenhum")
    r = rodar("systemd-analyze", "security", "bastiao.service", "--no-pager", certo=False).stdout.strip().splitlines()
    print("       " + (r[-1] if r else ""), flush=True)


def uso():
    titulo("Uso, com dados fictícios")
    r = rodar("runuser", "-u", USUARIO, "--", "env", f"PYTHONPATH={PROGRAMA}", PROGRAMA / ".venv/bin/python", "-P", "-c",
              SEMEAR, DADOS / "bastiao.sqlite3", JSON, "/srv/alunos.csv")
    token = r.stdout.strip()
    conferir(entrar(token, "9999").get("erro") is not None, "PIN errado: recusado")
    conferir("sessao_id" in entrar(token), "PIN certo: entra, por https, pelo Caddy")
    conferir("íntegra" in rodar(BASTIAO, "verificar-cadeia").stdout, "o comando bastiao funciona; cadeia íntegra")
    return token


def servico():
    titulo("O serviço se recupera")
    antigo = rodar("systemctl", "show", "bastiao", "-P", "MainPID").stdout.strip()
    rodar("kill", "-9", antigo)
    esperar(lambda: curl("/painel/login").startswith("200")
            and rodar("systemctl", "show", "bastiao", "-P", "MainPID").stdout.strip() not in ("0", antigo),
            "morto à força, volta sozinho")
    for unidade in ("bastiao", "caddy"):
        conferir(rodar("systemctl", "is-enabled", unidade).stdout.strip() == "enabled", f"{unidade} liga com a máquina")


def atualizacao(token):
    titulo("Instalar de novo = atualizar")
    antes = JSON.read_bytes()
    (PROGRAMA / "servidor" / "sobra_da_versao_antiga.py").write_text("")
    gravar_conf(**LOCAL)
    for pasta in (COPIAS, COPIAS_ANCORA):
        pasta.mkdir(exist_ok=True)
    instalar()
    conferir(JSON.read_bytes() == antes, "o servidor.json (pepper) não muda")
    conferir(not (PROGRAMA / "servidor" / "sobra_da_versao_antiga.py").exists(), "o código antigo sai")
    esperar(lambda: "sessao_id" in entrar(token), "o PIN de antes continua valendo")


def backup_local():
    titulo("Backup em pasta")
    proxima = rodar("systemctl", "show", "bastiao-backup.timer", "-P", "NextElapseUSecRealtime").stdout.strip()
    conferir("06:15" in proxima or "03:15" in proxima, f"agendado: {proxima}")
    # Um disco de backup que está no fstab, mas sumiu: o backup tem de COMEÇAR, e explicar.
    fstab = Path("/etc/fstab")
    original = fstab.read_bytes() if fstab.exists() else b""
    fstab.write_bytes(original + f"\n/disco-que-sumiu {COPIAS} ext4 loop,nofail 0 0\n".encode())
    rodar("systemctl", "daemon-reload")
    codigo, registro = backup(certo=False)
    conferir(codigo != 0 and "mesmo disco" in registro and not list(COPIAS.iterdir()),
             "disco de backup sumido: o backup começa, falha e não grava no disco errado")
    fstab.write_bytes(original)
    rodar("systemctl", "daemon-reload")
    for pasta in (COPIAS, COPIAS_ANCORA):
        rodar("mount", "-t", "tmpfs", "-o", f"size=64m,mode=0700,uid={pwd.getpwnam(USUARIO).pw_uid}", "tmpfs", pasta)
    backup()
    bancos, ancoras = list(COPIAS.iterdir()), list(COPIAS_ANCORA.iterdir())
    conferir(len(bancos) == 1 and bancos[0].name.startswith("bastiao-") and modo(bancos[0]) == "0o600", "cópia do banco")
    conferir(len(ancoras) == 1 and ancoras[0].name.startswith("ancoras-"), "cópia da âncora, em outro destino")
    conteudo = bancos[0].read_bytes()
    time.sleep(1.1)
    backup()
    conferir(len(list(COPIAS.iterdir())) == 2 and bancos[0].read_bytes() == conteudo, "a cópia anterior fica intacta")
    conferir(not list(COPIAS.glob(".*")) and not list(DADOS.glob(".backup-*")), "sem sobras")
    pepper = json.loads(JSON.read_text())["pepper"].encode()
    conferir(not any(pepper in a.read_bytes() for p in (COPIAS, COPIAS_ANCORA) for a in p.iterdir()),
             "o pepper não vai junto")
    rodar("umount", COPIAS_ANCORA)
    time.sleep(1.1)
    codigo, registro = backup(certo=False)
    conferir(codigo != 0 and "Copiado e conferido: bastiao-" in registro,
             "um destino fora do ar: falha avisada, e o outro recebe a cópia")
    rodar("mount", "-t", "tmpfs", "-o", f"size=64m,mode=0700,uid={pwd.getpwnam(USUARIO).pw_uid}", "tmpfs", COPIAS_ANCORA)
    time.sleep(1.1)
    backup()


def backup_remoto():
    titulo("Backup por rsync/ssh")
    rodar("useradd", "--create-home", "--shell", "/bin/sh", REMOTO)
    casa, ssh = Path(f"/home/{REMOTO}"), Path("/etc/registro-notebooks/chave")
    ssh.mkdir(exist_ok=True)
    rodar("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", ssh / "id")
    shutil.chown(ssh / "id", USUARIO)
    (casa / ".ssh").mkdir(mode=0o700)
    shutil.copy(ssh / "id.pub", casa / ".ssh/authorized_keys")
    for pasta in ("banco", "ancora"):
        (casa / pasta).mkdir()
    rodar("chown", "-R", f"{REMOTO}:{REMOTO}", casa)
    rodar("sh", "-c", "systemctl start ssh || systemctl start sshd")
    gravar_conf(BACKUP_BANCO=f"{REMOTO}@localhost:{casa}/banco", BACKUP_ANCORA=f"{REMOTO}@localhost:{casa}/ancora",
                BACKUP_CHAVE_SSH=ssh / "id")
    instalar()
    codigo, registro = backup(certo=False)
    conferir(codigo != 0 and "falhou ao enviar" in registro, f"servidor de destino desconhecido: recusado ({registro.strip()[-200:]})")
    chaves = rodar("ssh-keyscan", "-t", "ed25519", "localhost").stdout
    (DADOS / ".ssh").mkdir(mode=0o700)
    (DADOS / ".ssh/known_hosts").write_text(chaves)
    rodar("chown", "-R", USUARIO, DADOS / ".ssh")
    time.sleep(1.1)
    backup()
    bancos = list((casa / "banco").iterdir())
    conferir(len(bancos) == 1 and modo(bancos[0]) == "0o600" and len(list((casa / "ancora").iterdir())) == 1,
             "cópias no outro servidor, conferidas por soma")
    gravar_conf(**LOCAL)
    instalar()


def restauracao(token):
    titulo("Restaurar numa máquina vazia")
    rodar("systemctl", "stop", "bastiao", "caddy")
    json_guardado = JSON.read_bytes()
    copia, ancora = sorted(COPIAS.iterdir())[-1], sorted(COPIAS_ANCORA.iterdir())[-1]
    shutil.rmtree(DADOS)
    shutil.rmtree(PROGRAMA)
    shutil.rmtree(ANCORA.parent)
    JSON.unlink()
    como_dono = pwd.getpwnam(USUARIO)
    DADOS.mkdir(mode=0o700)
    ANCORA.parent.mkdir(mode=0o700)
    shutil.copy(copia, DADOS / "bastiao.sqlite3")
    shutil.copy(ancora, ANCORA)
    for caminho in (DADOS, DADOS / "bastiao.sqlite3", ANCORA.parent, ANCORA):
        os.chown(caminho, como_dono.pw_uid, como_dono.pw_gid)
    r = instalar(certo=False)
    conferir(r.returncode == 1 and "invalidaria todos os PINs" in r.stderr and not JSON.exists(),
             "banco sem o servidor.json: recusa gerar outro")
    JSON.write_bytes(json_guardado)
    instalar()
    conferir("íntegra" in rodar(BASTIAO, "verificar-cadeia").stdout, "cadeia íntegra contra a âncora restaurada")
    esperar(lambda: "sessao_id" in entrar(token), "o PIN e o token de antes valem")


def cadeia_adulterada():
    titulo("Cadeia adulterada")
    antes, ancora = len(list(COPIAS.iterdir())), ANCORA.read_bytes()
    time.sleep(1.1)
    como_servico(PROGRAMA / ".venv/bin/python", "-c",
                 f"import sqlite3; c = sqlite3.connect('{DADOS}/bastiao.sqlite3'); "
                 "c.execute(\"UPDATE auditoria SET alvo = 'x' WHERE id = 1\"); c.commit()")
    codigo, registro = backup(certo=False)
    conferir(codigo != 0 and "ATENÇÃO, CADEIA" in registro, "o backup avisa e termina com erro")
    conferir(len(list(COPIAS.iterdir())) == antes + 1 and ANCORA.read_bytes() == ancora,
             "a cópia (a prova) é feita; a âncora não é gravada por cima")


def main():
    if os.geteuid() != 0 or os.environ.get("BASTIAO_MAQUINA_DESCARTAVEL") != "sim":
        sys.exit("Só numa máquina descartável: sudo BASTIAO_MAQUINA_DESCARTAVEL=sim python3 ...")
    for caminho in ("/opt/bastiao", "/var/lib/bastiao", "/etc/bastiao", str(CONF.parent), "/srv/registro",
                    "/etc/systemd/system/bastiao.service"):
        if Path(caminho).exists():
            sys.exit(f"{caminho} existe: esta máquina não é limpa.")
    with open("/etc/hosts", "a", encoding="utf-8") as arquivo:
        arquivo.write(f"127.0.0.1 {DOMINIO}\n")
    assert socket.gethostbyname(DOMINIO) == "127.0.0.1"
    shutil.copy(RAIZ / "dados_exemplo" / "alunos_exemplo.csv", "/srv/alunos.csv")
    Path("/srv/alunos.csv").chmod(0o644)
    recusas_antes_de_instalar()
    instalacao()
    token = uso()
    permissoes()
    servico()
    atualizacao(token)
    backup_local()
    backup_remoto()
    restauracao(token)
    cadeia_adulterada()
    print("tudo certo", flush=True)


if __name__ == "__main__":
    main()
