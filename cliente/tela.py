"""Interface Tkinter. Só desenha e repassa: quem decide é o núcleo.

Toda ação que pode usar a rede roda numa thread separada; o resultado volta
por uma fila lida a cada 250 ms pela própria thread do Tk. Assim a janela
nunca congela, nem com o servidor lento.
"""

import queue
import threading
import tkinter as tk
from tkinter import ttk

from . import nucleo as N
from .trava import aplicar_trava, configurar_janela, deve_cobrir, deve_reforcar, reforcar_trava

FUNDO = "#14365c"
TEXTO = "#ffffff"
DESTAQUE = "#f2b134"
ERRO = "#ffb3b3"
FONTE = ("Segoe UI", 16)
FONTE_TITULO = ("Segoe UI", 28, "bold")
FONTE_BOTAO = ("Segoe UI", 16, "bold")
FONTE_AVISO = ("Segoe UI", 20, "bold")
FUNDO_AVISO = "#b3261e"


class TelaDeConfiguracao:
    """Primeira abertura: endereço do site, número da máquina e token.

    Cobre o notebook como a tela de login (fora do --dev): senão, apagar o
    arquivo de configuração seria um jeito de passar pela trava. Para ligar o
    Wi-Fi, use Ctrl+Alt+Del: a tela do Windows tem o ícone de rede.
    """

    def __init__(self, motivo: str, tentar, dev: bool = False):
        self.tentar, self.dev, self.configurou = tentar, dev, False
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
        self.servidor = self._campo(quadro, "Endereço do site (https://...)", 40)
        self.numero = self._campo(quadro, "Número da máquina (escrito atrás do notebook)", 10)
        self.token = self._campo(quadro, "Token da máquina (do painel)", 50)
        self.token.bind("<Return>", lambda _e: self._salvar())
        tk.Button(quadro, text="Salvar", command=self._salvar, font=FONTE_BOTAO, bg=DESTAQUE, fg="#000000",
                  relief="flat", padx=18, pady=8).pack(anchor="w", pady=16)
        self.msg = tk.Label(quadro, text="", font=FONTE, fg=ERRO, bg=FUNDO, wraplength=900, justify="left")
        self.msg.pack(anchor="w")
        self.servidor.focus_set()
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
        dados = (self.servidor.get(), self.numero.get(), self.token.get())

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
            reforcar_trava(self.root)
        self.root.after(250, self._laco)

    def rodar(self) -> bool:
        self.root.mainloop()
        return self.configurou


class App:
    def __init__(self, nucleo: N.Nucleo, dev: bool = False):
        self.nucleo = nucleo
        self.dev = dev
        self.root = tk.Tk()
        self.root.title("Bastião — identificação")
        self.root.configure(bg=FUNDO)
        # Trava (tela cheia, por cima, sem fechar) só fora do --dev; ver trava.py.
        configurar_janela(self.root, dev, self._fechar_dev)
        if not dev:
            self.root.bind("<Unmap>", self._ao_esconder)
        nucleo.janela = self.root
        self._resultados: "queue.Queue" = queue.Queue()
        self._ocupado = False
        self._manutencao = None

        self._avisos = []  # um rótulo de BURLA DO LOGIN em cada tela que cobre o notebook
        self.quadros = {
            "login": self._montar_login(),
            "primeiro": self._montar_primeiro_acesso(),
            "apagada": self._montar_tela_apagada(),
            "adm": self._montar_adm(),
        }
        # Atalho discreto do adm (não aparece em lugar nenhum da tela).
        self.root.bind_all("<Control-Shift-F12>", lambda _e: self._mostrar("adm"))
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

    def _lista_de_turmas(self, pai):
        """Lista fechada: só dá para escolher, não digitar. Vem do servidor."""
        self._rotulo(pai, "Turma").pack(anchor="w", pady=(12, 2))
        lista = ttk.Combobox(pai, font=FONTE, width=20, state="readonly", values=self.nucleo.turmas)
        lista.pack(anchor="w", ipady=4)
        return lista

    def _atualizar_turmas(self):
        for lista in (self.login_turma, self.pa_turma):
            lista.config(values=self.nucleo.turmas)
            if lista.get() not in self.nucleo.turmas:
                lista.set("")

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
        self.login_turma = self._lista_de_turmas(q)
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
        self._rotulo(q, "Só funciona com o professor presente e a turma liberada.").pack(anchor="w")
        self.pa_turma = self._lista_de_turmas(q)
        self.pa_email = self._campo(q, "E-mail escolar")
        self.pa_pin = self._campo(q, "Escolha um PIN de 4 dígitos", oculto=True, largura=8)
        self.pa_conf = self._campo(q, "Digite o PIN de novo", oculto=True, largura=8)
        linha = tk.Frame(q, bg=FUNDO)
        linha.pack(anchor="w", pady=12)
        self._botao(linha, "Criar PIN e entrar", self._primeiro_acesso, side="left", padx=(0, 12))
        self._botao(linha, "Voltar", lambda: self._mostrar("login"), cor="#cfd8e3", side="left")
        self.pa_msg = self._rotulo(q, "", cor=ERRO)
        self.pa_msg.pack(anchor="w")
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

    def _montar_adm(self):
        q = self._quadro("Desbloqueio pelo adm")
        self.adm_senha = self._campo(q, "Senha do adm", oculto=True)
        self.adm_senha.bind("<Return>", lambda _e: self._desbloquear())
        linha = tk.Frame(q, bg=FUNDO)
        linha.pack(anchor="w", pady=12)
        self._botao(linha, "Desbloquear", self._desbloquear, side="left", padx=(0, 12))
        self._botao(linha, "Cancelar", lambda: self._mostrar("login"), cor="#cfd8e3", side="left")
        self.adm_msg = self._rotulo(q, "", cor=ERRO)
        self.adm_msg.pack(anchor="w")
        return q

    # ------------------------------------------------------------- navegação

    def _mostrar(self, nome):
        for quadro in self.quadros.values():
            quadro.pack_forget()
        self.quadros[nome].pack(padx=80, pady=60, anchor="nw")
        for campo in (self.login_pin, self.pa_pin, self.pa_conf, self.ap_pin, self.adm_senha):
            campo.delete(0, "end")
        primeiro = {"login": self.login_turma, "primeiro": self.pa_turma, "apagada": self.ap_pin,
                    "adm": self.adm_senha}[nome]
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
        self.root.after(0, self._voltar_para_frente)
        threading.Thread(target=self.nucleo.janela_contornada, args=("janela minimizada ou escondida",),
                         daemon=True).start()

    def _voltar_para_frente(self):
        if deve_reforcar(self.nucleo.modo, self.dev):
            self.root.deiconify()
            reforcar_trava(self.root)

    def _aplicar_modo(self, modo, mensagem):
        if modo == N.AVISO:
            self._mostrar_aviso(mensagem)
            return
        if modo == N.TURMAS:
            self._atualizar_turmas()
            return
        if self._manutencao is not None and modo != N.MANUTENCAO:
            self._manutencao.destroy()
            self._manutencao = None
        if modo == N.SESSAO:
            self.root.withdraw()
            return
        if modo == N.MANUTENCAO:
            self.root.withdraw()
            self._abrir_janela_manutencao()
            return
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
            self.login_turma.set("")
            self.login_email.delete(0, "end")
            self.pa_turma.set("")
            self.pa_email.delete(0, "end")
            self.login_msg.config(text=mensagem)
            self._mostrar("login")

    def _abrir_janela_manutencao(self):
        janela = tk.Toplevel()
        janela.title("Manutenção")
        if not self.dev:
            janela.attributes("-topmost", True)
            janela.protocol("WM_DELETE_WINDOW", lambda: None)
        tk.Label(janela, text="Modo manutenção (adm)", font=FONTE).pack(padx=16, pady=(12, 4))
        tk.Button(janela, text="Voltar ao login", font=FONTE_BOTAO,
                  command=lambda: self._em_segundo_plano(self.nucleo.sair_da_manutencao, depois=None)
                  ).pack(padx=16, pady=(4, 12))
        self._manutencao = janela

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

    def _desbloquear(self):
        self.adm_msg.config(text="Conferindo…")
        self._em_segundo_plano(self.nucleo.desbloquear_adm, self.adm_senha.get(), depois=self._depois_adm)

    def _depois_adm(self, r: N.Resultado):
        if not r.ok:
            self.adm_senha.delete(0, "end")
            self.adm_msg.config(text=r.mensagem)

    def _fechar_dev(self):
        self.nucleo.desligamento()
        self.root.destroy()

    # ---------------------------------------------------------------- laço

    def _laco(self):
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
            reforcar_trava(self.root)
        self.root.after(250, self._laco)

    def rodar(self):
        self.root.mainloop()
