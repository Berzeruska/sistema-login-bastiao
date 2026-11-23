"""Banco de demonstração para ver o painel funcionando (comando semear-demo).

Tudo é criado pelas mesmas funções do sistema (regras.py), então a cadeia de
hash do banco de demonstração é válida, como num banco real.

Segurança: recusa o banco real (o caminho padrão) e qualquer banco que já
tenha dados. O banco criado fica marcado como demonstração, e o painel mostra
uma faixa avisando.
"""

import random
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import regras
from .banco import FUSO_TELA, conectar, de_texto, gravar_valor, obter_valor, transacao
from .configuracao import CAMINHO_PADRAO as CONFIG_PADRAO, carregar_configuracao, gerar_configuracao
from .regras import ADM_AUTENTICADO, ErroRegra, Momento, momento_do_evento

SENHA_ADM = "demo-adm-bastiao"
SENHA_PROFESSOR = "demo-prof-123"
SENHA_OPERADOR = "demo-oper-123"
DOMINIO = "escola.example"  # ".example" é reservado: nunca é um e-mail de verdade

PROFESSORES = [  # (usuário, nome, já fez o primeiro acesso?)
    ("prof.ana", "Ana Lúcia Exemplo", True),
    ("prof.bruno", "Bruno Fictício Souza", True),
    ("prof.carla", "Carla Modelo Dias", True),
    ("prof.davi", "Davi Recém-Chegado", False),
]
TURMAS = ["1º DS", "2º DS", "3º DS"]  # só as turmas de Desenvolvimento de Sistemas usam os notebooks
NOMES = ["Ana", "Bruno", "Carla", "Diego", "Elisa", "Fábio", "Gabriela", "Heitor", "Iara", "João", "Kátia",
         "Lucas", "Marina", "Nicolas", "Olívia", "Pedro", "Rafaela", "Samuel", "Taís", "Vítor"]
SOBRENOMES = ["Amostra", "Ficção", "Modelo", "Exemplar", "Simulado", "Teste", "Demonstração", "Protótipo"]


def _local(dia, hora: str) -> datetime:
    h, m = map(int, hora.split(":"))
    return datetime(dia.year, dia.month, dia.day, h, m, tzinfo=FUSO_TELA).astimezone(timezone.utc)


def _email(nome: str) -> str:
    return ".".join(regras.chave_nome(nome).split()) + "@" + DOMINIO


def _token() -> str:
    return secrets.token_urlsafe(32)


class _Semeador:
    def __init__(self, con, cfg, agora):
        self.con, self.cfg, self.agora = con, cfg, agora
        self.aleatorio = random.Random(2026)
        self.maquinas = {}
        self.alunos = []   # (email, turma)
        self.pins = {}     # (email, turma) -> pin

    def maquina(self, nome):
        return self.con.execute("SELECT * FROM maquinas WHERE nome = ?", (nome,)).fetchone()

    # ------------------------------------------------------------- base

    def criar_cadastros(self):
        con, agora = self.con, self.agora - timedelta(days=10)
        regras.criar_adm(con, agora, SENHA_ADM)
        for usuario, nome, trocou in PROFESSORES:
            inicial = SENHA_PROFESSOR if not trocou else "inicial-" + usuario
            prof_id = regras.criar_professor(con, agora, ADM_AUTENTICADO, usuario, nome, inicial)
            if trocou:
                regras.trocar_senha_professor(con, agora, prof_id, inicial, SENHA_PROFESSOR)
        operador = regras.criar_professor(con, agora, ADM_AUTENTICADO, "operador", "Olga Operadora Exemplo",
                                          "inicial-operador", "operador")
        regras.trocar_senha_professor(con, agora, operador, "inicial-operador", SENHA_OPERADOR)
        usados = set()
        linhas = ["nome,email,turma"]
        for turma in TURMAS:
            for _ in range(16):
                while True:
                    nome = f"{self.aleatorio.choice(NOMES)} {self.aleatorio.choice(SOBRENOMES)}"
                    if nome not in usados:
                        break
                usados.add(nome)
                email = _email(nome)
                linhas.append(f"{nome},{email},{turma}")
                self.alunos.append((email, turma))
        # Um nome repetido com outro e-mail, para o aviso de possíveis duplicados.
        repetido = linhas[1].split(",")[0]
        email = _email(repetido).replace("@", ".2@")
        linhas.append(f"{repetido},{email},3º DS")
        self.alunos.append((email, "3º DS"))
        regras.importar_alunos(con, agora, ADM_AUTENTICADO, texto="\n".join(linhas), nome_arquivo="demo.csv",
                               dominios=(DOMINIO,))

        prof_ana = con.execute("SELECT id FROM professores WHERE usuario = 'prof.ana'").fetchone()["id"]
        for turma in TURMAS:
            regras.liberar_cadastro(con, agora, prof_ana, turma)
        for email, turma in self.alunos:
            pin = f"{self.aleatorio.randrange(10000):04d}"
            regras.cadastrar_pin(con, agora, self.cfg, email, turma, pin, pin)
            self.pins[(email, turma)] = pin

        try:
            from cliente.integridade import hash_da_versao
            hash_oficial = hash_da_versao()
        except Exception:  # noqa: BLE001
            hash_oficial = "0" * 64
        regras.registrar_versao_cliente(con, agora, ADM_AUTENTICADO, hash_oficial, "versão de demonstração")
        for numero in range(1, 11):
            nome = f"NB-ESC-{numero:02d}"
            regras.registrar_maquina(con, agora, ADM_AUTENTICADO, nome, f"{numero:02d}")
            hash_apresentado = {9: "f" * 64, 10: None}.get(numero, hash_oficial)
            regras.conferir_versao(con, self.agora, self.maquina(nome), hash_apresentado)
            self.maquinas[nome] = self.maquina(nome)

    # ---------------------------------------------------------- sessões

    def sessao_normal(self, maquina, aluno, inicio, fim, normal=True):
        email, turma = aluno
        sessao_id = regras.login_aluno(self.con, inicio, self.cfg, self.maquinas[maquina], email, turma,
                                       self.pins[aluno], _token())
        momento = inicio + timedelta(minutes=2)
        while momento < fim:
            regras.registrar_sinal(self.con, momento, self.maquinas[maquina], sessao_id)
            momento += timedelta(minutes=2)
        if normal:
            regras.encerrar_sessao(self.con, fim, self.maquinas[maquina], sessao_id)
        else:  # desligado à força: o servidor fecha 3 min depois do último sinal
            regras.encerrar_sessoes_sem_sinal(self.con, momento + timedelta(minutes=3))
        return sessao_id

    def aulas(self, dia, ultimo_dia: bool):
        maquinas = list(self.maquinas)[:8]
        faixas = [("07:00", "07:50"), ("08:40", "09:30"), ("10:30", "11:20"), ("19:00", "19:45")]
        for indice, (comeco, fim) in enumerate(faixas):
            inicio, termino = _local(dia, comeco), _local(dia, fim)
            if termino > self.agora:
                continue
            turma = TURMAS[(dia.toordinal() + indice) % len(TURMAS)]
            presentes = [a for a in self.alunos if a[1] == turma][:len(maquinas)]
            for maquina, aluno in zip(maquinas, presentes):
                atraso = timedelta(minutes=self.aleatorio.randrange(0, 6))
                saida = termino - timedelta(minutes=self.aleatorio.randrange(0, 4))
                forcado = self.aleatorio.random() < 0.06
                self.sessao_normal(maquina, aluno, inicio + atraso, saida, normal=not forcado)

    # --------------------------------------------------- casos especiais

    def casos_especiais(self, dia):
        con, m = self.con, self.maquinas
        t = _local(dia, "13:30")

        # 1) Mesmo aluno em duas máquinas: indício de PIN compartilhado.
        aluno = self.alunos[3]
        regras.login_aluno(con, t, self.cfg, m["NB-ESC-01"], *aluno, self.pins[aluno], _token())
        regras.registrar_sinal(con, t + timedelta(minutes=2), m["NB-ESC-01"],
                               self._aberta("NB-ESC-01"))
        sessao = regras.login_aluno(con, t + timedelta(minutes=4), self.cfg, m["NB-ESC-05"], *aluno,
                                    self.pins[aluno], _token())
        regras.encerrar_sessao(con, t + timedelta(minutes=40), m["NB-ESC-05"], sessao)

        # 2) E-mail não cadastrado, e e-mail de outra turma: "acesso não autorizado" (recusa limpa).
        t2 = t + timedelta(minutes=45)
        for maquina, email, turma in (("NB-ESC-02", _email("Fulano Inventado"), "1º DS"),
                                      ("NB-ESC-03", self.alunos[0][0], "2º DS")):
            try:
                regras.login_aluno(con, t2, self.cfg, m[maquina], email, turma, "1234", _token())
            except ErroRegra:
                pass

        # 3) Relógio do notebook 12 min adiantado (compensado e marcado para revisão).
        aluno = self.alunos[20]
        chegada = t2 + timedelta(minutes=8)
        relogio_nb = chegada + timedelta(minutes=12)
        sessao = regras.login_aluno(con, chegada, self.cfg, m["NB-ESC-04"], *aluno, self.pins[aluno], _token(),
                                    momento_do_evento(chegada, relogio_nb.isoformat(), relogio_nb.isoformat()))
        regras.encerrar_sessao(con, chegada + timedelta(minutes=30), m["NB-ESC-04"], sessao)

        # 5) Rede caiu: o servidor fechou por falta de sinal e o notebook retomou.
        aluno = self.alunos[30]
        token = _token()
        t5 = t + timedelta(hours=2)
        sessao = regras.login_aluno(con, t5, self.cfg, m["NB-ESC-06"], *aluno, self.pins[aluno], token)
        regras.registrar_sinal(con, t5 + timedelta(minutes=2), m["NB-ESC-06"], sessao)
        regras.encerrar_sessoes_sem_sinal(con, t5 + timedelta(minutes=8))
        volta = t5 + timedelta(minutes=15)
        retomada = regras.retomar_sessao(con, volta, self.cfg, m["NB-ESC-06"], token, _token(),
                                         momento_do_evento(volta, (t5 + timedelta(minutes=4)).isoformat(),
                                                           volta.isoformat()))["sessao_id"]
        regras.encerrar_sessao(con, volta + timedelta(minutes=20), m["NB-ESC-06"], retomada)

        # 7) PINs errados ao vivo (auditoria com a máquina) e a espera de 30 s.
        aluno = self.alunos[40]
        for i in range(5):
            try:
                regras.login_aluno(con, t + timedelta(minutes=50, seconds=i), self.cfg, m["NB-ESC-08"], *aluno, "0000")
            except ErroRegra:
                pass

    def _aberta(self, maquina):
        return self.con.execute("SELECT id FROM sessoes WHERE maquina_id = ? AND saida IS NULL",
                                (self.maquinas[maquina]["id"],)).fetchone()["id"]

    def ocorrencias(self, dia):
        con, m = self.con, self.maquinas
        t = _local(dia, "16:00")
        sessao_recente = con.execute("SELECT id FROM sessoes WHERE maquina_id = ? ORDER BY id DESC LIMIT 1",
                                     (m["NB-ESC-02"]["id"],)).fetchone()["id"]
        regras.registrar_ocorrencia_do_cliente(con, t, m["NB-ESC-02"], "cliente_encerrado_a_forca", Momento(t),
                                               sessao_recente, {"ultimo_batimento": t.isoformat()})
        regras.registrar_ocorrencia_do_cliente(con, t + timedelta(minutes=5), m["NB-ESC-03"], "fila_adulterada",
                                               Momento(t + timedelta(minutes=5)), None,
                                               {"copia_guardada": "fila.adulterada-1a2b3c4d.bin"})
        regras.registrar_ocorrencia_do_cliente(con, t + timedelta(minutes=9), m["NB-ESC-04"], "fila_apagada",
                                               Momento(t + timedelta(minutes=9)))
        regras.registrar_ocorrencia_do_cliente(con, t + timedelta(minutes=14), m["NB-ESC-05"], "uso_sem_sessao",
                                               Momento(t + timedelta(minutes=14)), None, {"segundos_ocioso": 3})
        regras.registrar_ocorrencia_do_cliente(con, t + timedelta(minutes=17), m["NB-ESC-07"], "janela_contornada",
                                               Momento(t + timedelta(minutes=17)), None,
                                               {"como": "janela minimizada ou escondida"})
        # Fila com buraco (itens apagados) e fila trocada por outra, percebidas pelo servidor.
        regras.conferir_fila(con, t + timedelta(minutes=20), m["NB-ESC-06"], {"instancia": "fila-demo-a", "seq": 1})
        regras.conferir_fila(con, t + timedelta(minutes=21), m["NB-ESC-06"], {"instancia": "fila-demo-a", "seq": 7})
        regras.conferir_fila(con, t + timedelta(minutes=25), m["NB-ESC-06"], {"instancia": "fila-demo-b", "seq": 1})


def semear_demo(caminho_banco, caminho_config, agora=None, banco_real=None) -> dict:
    """Cria o banco de demonstração. Devolve as credenciais para entrar no painel."""
    from .cli import BANCO_PADRAO
    caminho_banco, caminho_config = Path(caminho_banco).resolve(), Path(caminho_config).resolve()
    if caminho_banco == Path(banco_real or BANCO_PADRAO).resolve():
        raise ErroRegra("banco_real", "semear-demo não roda no banco real. Use outro arquivo, ex.: "
                                      "--banco demo/demo.sqlite3 --config demo/servidor.json")
    if caminho_config == Path(CONFIG_PADRAO).resolve():
        raise ErroRegra("config_real", "Use um arquivo de configuração só para a demonstração, "
                                       "ex.: --config demo/servidor.json")
    if caminho_banco.exists():
        con = conectar(caminho_banco)
        try:
            tabelas = ("adm", "professores", "alunos", "maquinas", "sessoes", "auditoria")
            if any(con.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in tabelas):
                raise ErroRegra("banco_com_dados", f"{caminho_banco} já tem dados. semear-demo só roda num banco "
                                                   "novo ou vazio (apague o arquivo de demonstração para refazer).")
        finally:
            con.close()

    if caminho_config.exists():
        cfg = carregar_configuracao(caminho_config)
    else:
        cfg = gerar_configuracao(caminho_config, iteracoes_pin=20_000,
                                 arquivo_ancora=caminho_banco.parent / "ancoras-demo.jsonl",
                                 dominios_email=(DOMINIO,), modo_local=True)  # HTTP, só nesta máquina
    con = conectar(caminho_banco)
    try:
        gravar_valor(con, "banco_demo", "1")
        agora = agora or datetime.now(timezone.utc).replace(microsecond=0)
        semeador = _Semeador(con, cfg, agora)
        semeador.criar_cadastros()
        hoje = agora.astimezone(FUSO_TELA).date()
        for atras in range(4, -1, -1):
            dia = hoje - timedelta(days=atras)
            semeador.aulas(dia, atras == 0)
            if atras in (1, 3):
                semeador.casos_especiais(dia)
                semeador.ocorrencias(dia)
        # O caso de BURLA DO LOGIN mais antigo já foi verificado pela prof.ana (mostra o check).
        mais_antigo = regras.ocorrencias_de_burla(con)[-1]
        prof_ana = con.execute("SELECT id FROM professores WHERE usuario = 'prof.ana'").fetchone()["id"]
        regras.verificar_burla_do_login(con, de_texto(mais_antigo["horario"]) + timedelta(minutes=20), prof_ana,
                                        mais_antigo["id"])
        return {"adm": ("adm", SENHA_ADM),
                "professores": [(u, SENHA_PROFESSOR, trocou) for u, _, trocou in PROFESSORES],
                "operador": ("operador", SENHA_OPERADOR),
                "sessoes": con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0],
                "ocorrencias": con.execute("SELECT COUNT(*) FROM ocorrencias").fetchone()[0]}
    finally:
        con.close()


def e_banco_demo(con) -> bool:
    return obter_valor(con, "banco_demo") == "1"
