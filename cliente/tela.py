"""Interface Tkinter. Só desenha e repassa: quem decide é o núcleo.

Toda ação que pode usar a rede roda numa thread separada; o resultado volta
por uma fila lida a cada 250 ms pela própria thread do Tk. Assim a janela
nunca congela, nem com o servidor lento.
"""

import logging
import queue
import threading
import tkinter as tk

from . import nucleo as N
from .plataforma import plataforma_atual
from .trava import aplicar_trava, configurar_janela, deve_cobrir, deve_reforcar, reforcar_trava

log = logging.getLogger("bastiao.tela")

FUNDO = "#14365c"
TEXTO = "#ffffff"
DESTAQUE = "#f2b134"
ERRO = "#ffb3b3"
FONTE = ("Segoe UI", 16)
FONTE_TITULO = ("Segoe UI", 28, "bold")
FONTE_BOTAO = ("Segoe UI", 16, "bold")
FONTE_AVISO = ("Segoe UI", 20, "bold")
FUNDO_AVISO = "#b3261e"
# Aviso fixo da tela de login (14/12/2026, autorizado pelo TI): o aluno sabe,
# antes de entrar, que o uso e os sites ficam registrados com o login dele.
AVISO_DE_REGISTRO = ("Aviso: o uso deste notebook fica registrado com o seu login — turma, e-mail, "
                     "horários e os sites abertos no navegador.")


class ListaDeTurmas:
    """Lista fechada, sempre à vista: só dá para escolher, não digitar.

    Não é uma lista suspensa de propósito: a que abre por cima é outra janela, e
    a trava, que volta para a frente a cada 250 ms, a esconderia.
    """

    def __init__(self, pai, turmas):
        tk.Label(pai, text="Turma", font=FONTE, fg=TEXTO, bg=FUNDO).pack(anchor="w", pady=(12, 2))
        quadro = tk.Frame(pai, bg=FUNDO)
        quadro.pack(anchor="w")
        # exportselection=False: escolher texto em outro campo não desmarca a turma.
        self._lista = tk.Listbox(quadro, font=FONTE, width=20, height=5, exportselection=False)
        barra = tk.Scrollbar(quadro, command=self._lista.yview)
        self._lista.config(yscrollcommand=barra.set)
        self._lista.pack(side="left")
        barra.pack(side="left", fill="y")
        self._turmas: list[str] = []
        self.atualizar(turmas)

    def atualizar(self, turmas) -> None:
        escolhida = self.get()
        self._turmas = list(turmas)
        self._lista.delete(0, "end")
        for turma in self._turmas:
            self._lista.insert("end", turma)
        if escolhida in self._turmas:
            self._lista.selection_set(self._turmas.index(escolhida))

    def get(self) -> str:
        marcada = self._lista.curselection()
        return self._turmas[int(marcada[0])] if marcada and int(marcada[0]) < len(self._turmas) else ""

    def limpar(self) -> None:
        self._lista.selection_clear(0, "end")

    def escolher(self, turma: str) -> None:
        self.limpar()
        if turma in self._turmas:
            indice = self._turmas.index(turma)
            self._lista.selection_set(indice)
            self._lista.see(indice)

    def focus_set(self) -> None:
        self._lista.focus_set()


class TelaDeConfiguracao:
    """Primeira abertura: só o número da máquina (o resto vem do programa e do site).

    Cobre o notebook como a tela de login (fora do --dev): senão, apagar o
    arquivo de configuração seria um jeito de passar pela trava. Para ligar o
    Wi-Fi, use Ctrl+Alt+Del: a tela do Windows tem o ícone de rede.
    """

    def __init__(self, motivo: str, tentar, dev: bool = False):
        self.tentar, self.dev, self.configurou = tentar, dev, False
        self.plataforma = None if dev else plataforma_atual()  # só para a trava seguir a área de trabalho
        self._resultados: "queue.Queue[str]" = queue.Queue()
        self._ocupado = False
        self.root = tk.Tk()
        self.root.title("Bastião — configuração")
        self.root.configure(bg=FUNDO)
        configurar_janela(self.root, dev, self.root.destroy)
        quadro = tk.Frame(self.root, bg=FUNDO)
        quadro.pack(padx=80, pady=60, anchor="nw")
        tk.Label(quadro, text="Configurar este notebook", font=FONTE_TITULO, fg=TEXTO, bg=FUNDO).pack(anchor="w")
        tk.Label(quadro, text=motivo + "\nChame o responsável. Esta tela aparece uma vez só.", font=FONTE,
                 fg=TEXTO, bg=FUNDO, justify="left").pack(anchor="w", pady=(8, 8))
        self.numero = self._campo(quadro, "Número da máquina (escrito atrás do notebook)", 10)
        self.numero.bind("<Return>", lambda _e: self._salvar())
        tk.Button(quadro, text="Salvar", command=self._salvar, font=FONTE_BOTAO, bg=DESTAQUE, fg="#000000",
                  relief="flat", padx=18, pady=8).pack(anchor="w", pady=16)
        self.msg = tk.Label(quadro, text="", font=FONTE, fg=ERRO, bg=FUNDO, wraplength=900, justify="left")
        self.msg.pack(anchor="w")
        self.numero.focus_set()
        self.root.after(250, self._laco)

    def _campo(self, pai, rotulo, largura):
        tk.Label(pai, text=rotulo, font=FONTE, fg=TEXTO, bg=FUNDO).pack(anchor="w", pady=(12, 2))
        campo = tk.Entry(pai, font=FONTE, width=largura)
        campo.pack(anchor="w", ipady=4)
        return campo

    def _salvar(self):
        if self._ocupado:
            return
        self._ocupado = True
        self.msg.config(text="Conferindo com o site…")
        dados = (self.numero.get(),)

        def tarefa():
            try:
                self._resultados.put(self.tentar(*dados))
            except Exception as erro:  # noqa: BLE001
                self._resultados.put(f"Erro inesperado: {erro}")

        threading.Thread(target=tarefa, daemon=True).start()

    def _laco(self):
        try:
            mensagem = self._resultados.get_nowait()
        except queue.Empty:
            pass
        else:
            self._ocupado = False
            if not mensagem:
                self.configurou = True
                self.root.destroy()
                return
            self.msg.config(text=mensagem)
        if not self.dev:
            reforcar_trava(self.root, self.plataforma)
        self.root.after(250, self._laco)

    def rodar(self) -> bool:
        self.root.mainloop()
        return self.configurou


class App:
    def __init__(self, nucleo: N.Nucleo, dev: bool = False):
        self.nucleo = nucleo
        self.dev = dev
        self.plataforma = nucleo.plataforma
        self.root = tk.Tk()
        self.root.title("Bastião — identificação")
        self.root.configure(bg=FUNDO)
        # Trava (tela cheia, por cima, sem fechar) só fora do --dev; ver trava.py.
        configurar_janela(self.root, dev, self._fechar_dev)
        if not dev:
            self.root.bind("<Unmap>", self._ao_esconder)
        self._resultados: "queue.Queue" = queue.Queue()
        self._ocupado = False
        self._passos = 0

        self._fechar_depois = False
        self._avisos = []  # um rótulo de BURLA DO LOGIN em cada tela que cobre o notebook
        self.quadros = {
            "login": self._montar_login(),
            "primeiro": self._montar_primeiro_acesso(),
            "apagada": self._montar_tela_apagada(),
        }
        self._montar_botao_sair()
        self._aplicar_modo(nucleo.modo, "")
        self.root.after(250, self._laco)

    # ------------------------------------------------------------- montagem

    def _rotulo(self, pai, texto, fonte=FONTE, cor=TEXTO):
        return tk.Label(pai, text=texto, font=fonte, fg=cor, bg=FUNDO)

    def _campo(self, pai, rotulo, oculto=False, largura=30):
        self._rotulo(pai, rotulo).pack(anchor="w", pady=(12, 2))
        campo = tk.Entry(pai, font=FONTE, width=largura, show="•" if oculto else "")
        campo.pack(anchor="w", ipady=4)
        return campo

    def _atualizar_turmas(self):
        for lista in (self.login_turma, self.pa_turma):
            lista.atualizar(self.nucleo.turmas)

    def _botao(self, pai, texto, comando, cor=DESTAQUE, **pack):
        botao = tk.Button(pai, text=texto, command=comando, font=FONTE_BOTAO, bg=cor, fg="#000000",
                          activebackground=cor, relief="flat", padx=18, pady=8)
        botao.pack(**({"pady": 8, "anchor": "w"} | pack))
        return botao

    def _quadro(self, titulo, com_aviso=False):
        quadro = tk.Frame(self.root, bg=FUNDO)
        if com_aviso:
            aviso = tk.Label(quadro, text="", font=FONTE_AVISO, fg="#ffffff", bg=FUNDO_AVISO,
                             wraplength=900, justify="left", padx=16, pady=10)
            self._avisos.append(aviso)
        self._rotulo(quadro, titulo, FONTE_TITULO).pack(anchor="w", pady=(0, 16))
        return quadro

    def _montar_login(self):
        q = self._quadro("Identifique-se para usar o notebook", com_aviso=True)
        aviso = self._rotulo(q, AVISO_DE_REGISTRO, cor=DESTAQUE)
        aviso.config(wraplength=900, justify="left")
        aviso.pack(anchor="w")
        self.login_turma = ListaDeTurmas(q, self.nucleo.turmas)
        self.login_email = self._campo(q, "E-mail escolar")
        self.login_pin = self._campo(q, "PIN (4 dígitos)", oculto=True, largura=8)
        self.login_pin.bind("<Return>", lambda _e: self._entrar())
        linha = tk.Frame(q, bg=FUNDO)
        linha.pack(anchor="w", pady=12)
        self._botao(linha, "Entrar", self._entrar, side="left", padx=(0, 12))
        self._botao(linha, "Primeiro acesso", lambda: self._mostrar("primeiro"), cor="#cfd8e3", side="left")
        self.login_msg = self._rotulo(q, "", cor=ERRO)
        self.login_msg.pack(anchor="w")
        return q

    def _montar_primeiro_acesso(self):
        q = self._quadro("Primeiro acesso: criar o seu PIN")
        self._rotulo(q, "Só funciona com a turma liberada, ou depois de excluírem o seu PIN no painel "
                        "(do aluno ou da turma inteira).").pack(anchor="w")
        self.pa_turma = ListaDeTurmas(q, self.nucleo.turmas)
        self.pa_email = self._campo(q, "E-mail escolar")
        self.pa_pin = self._campo(q, "Escolha um PIN de 4 dígitos", oculto=True, largura=8)
        self.pa_conf = self._campo(q, "Digite o PIN de novo", oculto=True, largura=8)
        # A mensagem vem ANTES dos botões: esta tela é a mais alta, e numa tela de
        # 768 px o que fica no fim é cortado (a mensagem sumia).
        self.pa_msg = self._rotulo(q, "", cor=ERRO)
        self.pa_msg.pack(anchor="w", pady=(8, 0))
        linha = tk.Frame(q, bg=FUNDO)
        linha.pack(anchor="w", pady=8)
        self._botao(linha, "Criar PIN e entrar", self._primeiro_acesso, side="left", padx=(0, 12))
        self._botao(linha, "Voltar", lambda: self._mostrar("login"), cor="#cfd8e3", side="left")
        return q

    def _montar_tela_apagada(self):
        q = self._quadro("Notebook bloqueado", com_aviso=True)
        self.ap_aluno = self._rotulo(q, "")
        self.ap_aluno.pack(anchor="w")
        self.ap_pin = self._campo(q, "Digite o seu PIN para continuar", oculto=True, largura=8)
        self.ap_pin.bind("<Return>", lambda _e: self._voltar())
        self._botao(q, "Continuar", self._voltar)
        self.ap_msg = self._rotulo(q, "", cor=ERRO)
        self.ap_msg.pack(anchor="w")
        # Bem visível: outro aluno da mesma turma pode assumir o notebook.
        tk.Button(q, text="Outro aluno", command=self._outro_aluno, font=("Segoe UI", 22, "bold"),
                  bg="#ffffff", fg=FUNDO, relief="flat", padx=30, pady=14).pack(anchor="w", pady=(40, 0))
        self._rotulo(q, "Encerra a sessão atual e abre um login novo.").pack(anchor="w")
        return q

    def _montar_botao_sair(self):
        """Durante a sessão a trava some; fica só este botãozinho, no canto de
        baixo, por cima de tudo: o aluno sai sem esperar a tela travar. Também
        mostra o aviso de "falta 1 minuto" (sessão de 50 min)."""
        janela = tk.Toplevel(self.root)
        janela.withdraw()
        janela.title("Bastião")
        janela.configure(bg=FUNDO)
        janela.protocol("WM_DELETE_WINDOW", lambda: None)  # some só quando a sessão acaba
        if not self.dev:
            janela.overrideredirect(True)  # sem barra: não fecha nem minimiza
            janela.attributes("-topmost", True)
        self.sair_aviso = tk.Label(janela, text="", font=("Segoe UI", 11, "bold"), fg="#000000", bg=DESTAQUE,
                                   wraplength=260, justify="left", padx=8, pady=4)
        self.sair_nome = tk.Label(janela, text="", font=("Segoe UI", 10), fg=TEXTO, bg=FUNDO)
        self.sair_nome.pack(anchor="w", padx=8, pady=(6, 0))
        tk.Button(janela, text="Sair", command=self._outro_aluno, font=("Segoe UI", 12, "bold"), bg=DESTAQUE,
                  fg="#000000", activebackground=DESTAQUE, relief="flat", padx=16, pady=2
                  ).pack(anchor="e", padx=8, pady=6)
        self.janela_sair = janela

    def _posicionar_botao_sair(self):
        janela = self.janela_sair
        janela.update_idletasks()
        largura, altura = janela.winfo_reqwidth(), janela.winfo_reqheight()
        x = janela.winfo_screenwidth() - largura - 12
        y = janela.winfo_screenheight() - altura - 60  # acima da barra de tarefas
        janela.geometry(f"+{x}+{y}")

    def _mostrar_botao_sair(self, mostrar: bool):
        if mostrar:
            sessao = self.nucleo.sessao_atual() or {}
            self.sair_nome.config(text=sessao.get("nome", ""))
            self.janela_sair.deiconify()
            self._posicionar_botao_sair()
            self.janela_sair.lift()
        else:
            self._aviso_de_fim("")
            self.janela_sair.withdraw()

    def _aviso_de_fim(self, texto):
        self.sair_aviso.config(text=texto)
        if texto:
            self.sair_aviso.pack(before=self.sair_nome, fill="x")
        else:
            self.sair_aviso.pack_forget()
        if self.janela_sair.state() != "withdrawn":
            self._posicionar_botao_sair()

    # ------------------------------------------------------------- navegação

    def _mostrar(self, nome):
        for quadro in self.quadros.values():
            quadro.pack_forget()
        self.quadros[nome].pack(padx=80, pady=(36, 0), anchor="nw")  # cabe em 1366x768
        for campo in (self.login_pin, self.pa_pin, self.pa_conf, self.ap_pin):
            campo.delete(0, "end")
        primeiro = {"login": self.login_turma, "primeiro": self.pa_turma, "apagada": self.ap_pin}[nome]
        primeiro.focus_set()

    def _mostrar_aviso(self, texto):
        for rotulo in self._avisos:
            rotulo.config(text=texto)
            if texto:
                rotulo.pack(before=rotulo.master.winfo_children()[1], anchor="w", fill="x", pady=(0, 16))
            else:
                rotulo.pack_forget()

    def _ao_esconder(self, evento):
        """Alguém minimizou/escondeu a tela que devia cobrir o notebook."""
        if evento.widget is not self.root or not deve_cobrir(self.nucleo.modo):
            return  # (os quadros internos também disparam Unmap ao trocar de tela)
        # Só volta para a frente. Ser escondida, sozinho, não é burla: se a máquina
        # for usada assim por mais que alguns segundos, a sentinela percebe.
        self.root.after(0, self._voltar_para_frente)

    def _voltar_para_frente(self):
        if deve_reforcar(self.nucleo.modo, self.dev):
            self.root.deiconify()
            reforcar_trava(self.root, self.plataforma)

    def _aplicar_modo(self, modo, mensagem):
        if modo == N.AVISO:
            self._mostrar_aviso(mensagem)
            return
        if modo == N.TURMAS:
            self._atualizar_turmas()
            return
        if modo == N.AVISO_TEMPO:
            self._aviso_de_fim(mensagem)
            return
        if modo == N.SESSAO:
            self.root.withdraw()
            self._mostrar_botao_sair(True)
            return
        self._mostrar_botao_sair(False)
        self.root.deiconify()
        if not self.dev:
            aplicar_trava(self.root)
        self._mostrar_aviso(self.nucleo.aviso_atual())
        if modo == N.TELA_APAGADA:
            sessao = self.nucleo.sessao_atual() or {}
            self.ap_aluno.config(text=f"{sessao.get('nome', '')} — {sessao.get('turma', '')}")
            self.ap_msg.config(text=mensagem)
            self._mostrar("apagada")
        else:
            self.login_turma.limpar()
            self.login_email.delete(0, "end")
            self.pa_turma.limpar()
            self.pa_email.delete(0, "end")
            self.login_msg.config(text=mensagem)
            self._mostrar("login")

    # ---------------------------------------------------------------- ações

    def _em_segundo_plano(self, funcao, *args, depois):
        if self._ocupado:
            return
        self._ocupado = True
        self.root.config(cursor="watch")

        def tarefa():
            try:
                resultado = funcao(*args)
            except Exception as erro:  # noqa: BLE001
                resultado = N.Resultado(False, f"Erro inesperado: {erro}")
            self._resultados.put((depois, resultado))

        threading.Thread(target=tarefa, daemon=True).start()

    def _entrar(self):
        self.login_msg.config(text="Conferindo…")
        self._em_segundo_plano(self.nucleo.entrar, self.login_turma.get(), self.login_email.get(),
                               self.login_pin.get(), depois=self._depois_entrar)

    def _depois_entrar(self, r: N.Resultado):
        if r.criar_pin:
            # PIN excluído no painel (ou nunca criado): vai direto a "Crie seu PIN", já preenchido.
            turma, email = self.login_turma.get(), self.login_email.get()
            self._mostrar("primeiro")
            self.pa_turma.escolher(turma)
            self.pa_email.delete(0, "end")
            self.pa_email.insert(0, email)
            self.pa_msg.config(text=r.mensagem)
            self.pa_pin.focus_set()
            return
        if not r.ok:
            self.login_pin.delete(0, "end")
            self.login_msg.config(text=r.mensagem)

    def _primeiro_acesso(self):
        self.pa_msg.config(text="Criando…")
        self._em_segundo_plano(self.nucleo.primeiro_acesso, self.pa_turma.get(), self.pa_email.get(),
                               self.pa_pin.get(), self.pa_conf.get(), depois=self._depois_primeiro)

    def _depois_primeiro(self, r: N.Resultado):
        if not r.ok:
            self.pa_msg.config(text=r.mensagem)

    def _voltar(self):
        self.ap_msg.config(text="Conferindo…")
        self._em_segundo_plano(self.nucleo.voltar_da_tela_apagada, self.ap_pin.get(), depois=self._depois_voltar)

    def _depois_voltar(self, r: N.Resultado):
        if not r.ok:
            self.ap_pin.delete(0, "end")
            self.ap_msg.config(text=r.mensagem)

    def _outro_aluno(self):
        self._em_segundo_plano(self.nucleo.outro_aluno, depois=None)

    def _fechar_dev(self):
        self.nucleo.desligamento()
        self.root.destroy()

    # ---------------------------------------------------------------- laço

    def _laco(self):
        try:
            self._um_passo()
        except Exception:  # noqa: BLE001 — um erro aqui não pode parar a trava
            log.exception("erro no laço da tela")
        finally:
            self.root.after(250, self._laco)

    def _um_passo(self):
        if (self.nucleo.precisa_reconfigurar() or self.nucleo.sair_porque_o_adm_desligou()
                or self.nucleo.saida_autorizada):
            # rodar() fecha a janela. Token recusado: quem abriu apaga a configuração e a
            # vigia reabre pedindo o número. Bloqueio desligado ou senha mestra: saída
            # autorizada, nada reabre (até o próximo logon).
            self._fechar_depois = True
            self.root.quit()
            return
        while True:
            try:
                depois, resultado = self._resultados.get_nowait()
            except queue.Empty:
                break
            self._ocupado = False
            self.root.config(cursor="")
            if depois is not None and resultado is not None:
                depois(resultado)
        while True:
            try:
                modo, mensagem = self.nucleo.eventos.get_nowait()
            except queue.Empty:
                break
            self._aplicar_modo(modo, mensagem)
        if deve_reforcar(self.nucleo.modo, self.dev):
            if self.root.state() in ("withdrawn", "iconic"):  # devia cobrir e está escondida: mostra
                self.root.deiconify()
            reforcar_trava(self.root, self.plataforma)
        self._passos += 1
        if self.nucleo.modo == N.SESSAO and not self.dev and self._passos % 8 == 0:
            self.janela_sair.lift()  # a cada 2 s: o botão "Sair" não fica escondido

    def rodar(self):
        self.root.mainloop()
        if self._fechar_depois:
            self.root.destroy()
