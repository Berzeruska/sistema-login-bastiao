"""O "cérebro" do cliente, sem nada de interface.

Regras gerais:
- A ENTRADA exige o servidor: o PIN é sempre conferido lá (login, primeiro
  acesso e volta da tela apagada). Sem servidor, o notebook fica travado e a
  tela diz "Sem conexão com o servidor — chame o responsável". Não existe
  login provisório.
- Uma sessão já verificada continua numa queda curta de rede: sinais e
  encerramento ficam na fila, na memória, e sobem em ordem quando a rede volta.
- Nada é gravado no disco (ver armazenamento.py).
- Re-lock: 2 min sem teclado nem mouse, ou tela do Windows bloqueada, e a tela
  volta pedindo SÓ o PIN do mesmo aluno, conferido no site. "Outro aluno"
  encerra a sessão e aí pede o login completo.
- Rede com timeout, e fora da thread da tela, para ela nunca congelar.
- A tela (tela.py) nunca chama estes métodos na thread dela: usa threads
  em segundo plano, e recebe as mudanças de modo pela fila `eventos`.

Modos: login -> sessao -> tela_apagada -> sessao ...; e manutencao (adm).

BURLA DO LOGIN: a conta está em burla.py. `vigiar()` roda numa thread própria,
que nunca espera a rede: sem internet a detecção continua, e o caso sobe depois.
Quando o servidor confirma a burla, o aviso aparece na tela do notebook.
"""

import logging
import math
import queue
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from .armazenamento import Armazenamento
from .burla import FAIXA_LIMITE_S, FAIXA_TOLERANCIA_S, LIMITE_S, TOLERANCIA_S, DetectorDeUso, na_faixa
from .configuracao import ConfiguracaoCliente
from .normalizacao import chave_email
from .plataforma import Plataforma
from .rede import LimiteDePedidos, Resposta, SemRede, Servidor, TokenRecusado

log = logging.getLogger("bastiao.cliente")

LOGIN, SESSAO, TELA_APAGADA, MANUTENCAO = "login", "sessao", "tela_apagada", "manutencao"
# Eventos para a tela que não são modos:
AVISO = "aviso"    # mudou o aviso de BURLA DO LOGIN
TURMAS = "turmas"  # chegou a lista de turmas

SEM_CONEXAO = "Sem conexão com o servidor — chame o responsável"
POR_INATIVIDADE = "Sessão encerrada por inatividade. Entre de novo."
ADM_SEM_CONEXAO = "Sem conexão com o servidor: o desbloqueio do adm precisa da internet."
MAQUINA_RECUSADA = "Este notebook não está autorizado no servidor — chame o responsável"

ESPERA_ENTRE_TENTATIVAS_DE_REDE = timedelta(seconds=10)
LIMITE_TELA_BLOQUEADA = timedelta(minutes=30)
# Também traz o aviso de "bloqueio desligado pelo adm": por isso, a cada minuto.
INTERVALO_TURMAS = timedelta(minutes=1)
INTERVALO_USO_SEM_SESSAO = timedelta(minutes=10)
VALIDADE_DO_DESLIGAMENTO_S = 60

_PIN = re.compile(r"[0-9]{4}")
# A senha do dia (do painel do adm), no campo do PIN: 8 letras/números, com ou sem hífen.
_SENHA_DO_DIA = re.compile(r"\s*[A-Za-z0-9]{4}[\s-]?[A-Za-z0-9]{4}\s*")


@dataclass
class Resultado:
    ok: bool
    mensagem: str = ""
    segundos_espera: int = 0


def agora_local() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


class Nucleo:
    def __init__(self, cfg: ConfiguracaoCliente, servidor: Servidor, armazenamento: Armazenamento,
                 plataforma: Plataforma, relogio=agora_local, monotonico=time.monotonic):
        self.cfg = cfg
        self.servidor = servidor
        self.arm = armazenamento
        self.plataforma = plataforma
        self.relogio = relogio
        self.monotonico = monotonico
        self.eventos: "queue.Queue[tuple[str, str]]" = queue.Queue()
        self.modo = LOGIN
        self.online: bool | None = None
        self.token_recusado = False
        self._trava = threading.RLock()
        self._proxima_tentativa_rede: datetime | None = None
        self._limite_ate: datetime | None = None  # o servidor pediu para esperar (limite de pedidos)
        self._ultimo_sinal: datetime | None = None
        self._ultimas_turmas: datetime | None = None
        self.turmas: list[str] = []  # só na memória; vem do servidor
        self.bloqueio_desligado = False  # o adm desligou no painel: o programa se fecha
        self._ultimo_uso_sem_sessao: datetime | None = None
        # False no modo --dev: janela comum, que perde a frente o tempo todo
        # sem que isso seja burla. E durante o desligamento, nada é burla.
        self.vigiar_burla = True
        self._desligando_desde: float | None = None
        self.detector = DetectorDeUso()
        self._modo_vigiado: str | None = None
        self.saida_autorizada = False  # o adm mandou fechar o Bastião

    # =============================================================== início

    def iniciar(self) -> None:
        # Sempre começa travado: uma sessão de antes (cliente fechado, queda de
        # energia) não continua. O servidor a fecha, e o aluno entra de novo.
        self.modo = LOGIN
        self.ciclo()

    # ============================================================ utilidades

    def _agora_iso(self) -> str:
        return self.relogio().isoformat(timespec="seconds")

    def _mudar_modo(self, modo: str, mensagem: str = "") -> None:
        self.modo = modo
        self.eventos.put((modo, mensagem))

    def _enfileirar(self, tipo: str, dados: dict) -> dict:
        return self.arm.adicionar(tipo, dados, self.relogio())

    def _enfileirar_ocorrencia(self, tipo: str, detalhes: dict | None, sessao_local: str | None = None) -> None:
        self._enfileirar("ocorrencia", {"tipo_ocorrencia": tipo, "detalhes": detalhes, "sessao": sessao_local})

    def _mapa(self) -> dict:
        return dict(self.arm.estado("mapa", {}))

    def _tokens(self) -> dict:
        return dict(self.arm.estado("tokens", {}))

    def _guardar_sessao_servidor(self, local: str, sessao_id: int, token: str | None = None) -> None:
        mapa, tokens = self._mapa(), self._tokens()
        mapa[local] = sessao_id
        if token:
            tokens[local] = token
        self.arm.gravar_estado(mapa=mapa, tokens=tokens)

    def sessao_atual(self) -> dict | None:
        return self.arm.estado("sessao")

    # ----------------------------------------------- aviso de BURLA DO LOGIN

    def aviso_atual(self) -> str:
        """Aviso de BURLA DO LOGIN confirmado pelo servidor ("" = nenhum).

        Fica na tela de login e na de bloqueio até o próximo login verificado.
        """
        return self.arm.estado("aviso_burla") or ""

    def _mostrar_aviso(self, texto: str) -> None:
        self.arm.gravar_estado(aviso_burla=texto)
        self.eventos.put((AVISO, texto))

    def _limpar_aviso(self) -> None:
        if self.aviso_atual():
            self.arm.gravar_estado(aviso_burla=None)
            self.eventos.put((AVISO, ""))

    def _rede_liberada(self) -> bool:
        """Depois de uma falha, só tenta de novo após 10 s: assim o aluno não
        espera um timeout a cada clique enquanto a rede está fora."""
        return self._proxima_tentativa_rede is None or self.relogio() >= self._proxima_tentativa_rede

    def _ficou_offline(self, token_recusado: bool = False) -> None:
        self.online = False
        self.token_recusado = token_recusado
        self._proxima_tentativa_rede = self.relogio() + ESPERA_ENTRE_TENTATIVAS_DE_REDE

    def _ficou_online(self) -> None:
        if self.online is not True:
            self._ultimas_turmas = None  # voltou: atualiza a lista de turmas já
        self.online = True
        self.token_recusado = False
        self._proxima_tentativa_rede = None

    def _pedir(self, metodo: str, caminho: str, corpo: dict | None = None) -> Resposta:
        """Pede ao servidor. SemRede/TokenRecusado sobem para quem chamou."""
        try:
            resposta = self.servidor.pedir(metodo, caminho, corpo)
        except TokenRecusado:
            self._limite_ate = None
            self._ficou_offline(token_recusado=True)
            raise
        except LimiteDePedidos as erro:
            # Há servidor, só não agora: para de insistir até o prazo dele.
            self._ficou_online()
            self._limite_ate = self._proxima_tentativa_rede = self.relogio() + timedelta(seconds=erro.segundos)
            raise
        except SemRede:
            self._limite_ate = None
            self._ficou_offline()
            raise
        self._limite_ate = None
        self._ficou_online()
        return resposta

    def _horas(self, hora_evento: str | None = None) -> dict:
        agora = self._agora_iso()
        return {"hora_evento": hora_evento or agora, "hora_envio": agora}

    # ----------------------------------------------------------- espera 30 s

    def _espera_restante(self, chave: str) -> int:
        ate = self.arm.estado("esperas", {}).get(chave)
        if not ate:
            return 0
        return max(0, math.ceil((datetime.fromisoformat(ate) - self.relogio()).total_seconds()))

    def _guardar_espera(self, chave: str, segundos: int) -> None:
        esperas = dict(self.arm.estado("esperas", {}))
        esperas[chave] = (self.relogio() + timedelta(seconds=segundos)).isoformat()
        self.arm.gravar_estado(esperas=esperas)

    def _limpar_espera(self, chave: str) -> None:
        esperas = dict(self.arm.estado("esperas", {}))
        if esperas.pop(chave, None) is not None:
            self.arm.gravar_estado(esperas=esperas)

    def _sem_servidor(self) -> Resultado:
        """O servidor não conferiu: o notebook continua travado."""
        if self._limite_ate is not None:
            segundos = max(1, math.ceil((self._limite_ate - self.relogio()).total_seconds()))
            return Resultado(False, f"Muitas tentativas. Aguarde {segundos} s e tente de novo.",
                             segundos_espera=segundos)
        return Resultado(False, MAQUINA_RECUSADA if self.token_recusado else SEM_CONEXAO)

    def _resultado_de_erro(self, resposta: Resposta, chave: str) -> Resultado:
        if resposta.erro == "aguarde_para_tentar":
            segundos = int(resposta.dados.get("segundos_restantes", 30))
            self._guardar_espera(chave, segundos)
            return Resultado(False, f"PIN errado várias vezes. Aguarde {segundos} s para tentar de novo.",
                             segundos_espera=segundos)
        return Resultado(False, resposta.dados.get("mensagem") or "Dados não conferem.")

    # ================================================================== fila

    def _traduzir(self, item: dict) -> tuple[str, str, dict] | None:
        """Monta o pedido de um item da fila. None = item sem destino (descartar)."""
        dados, tipo = item["dados"], item["tipo"]
        corpo = {**self._horas(item["hora_evento"]), "fila": {"instancia": self.arm.instancia, "seq": item["seq"]}}
        mapa = self._mapa()
        sessao_id = mapa.get(dados.get("sessao"))
        if tipo in ("sinal", "encerramento"):
            if sessao_id is None:
                return None
            corpo.update({c: dados[c] for c in ("tela", "motivo") if c in dados})
            return "POST", f"/api/notebook/sessoes/{sessao_id}/{tipo}", corpo
        if tipo == "ocorrencia":
            corpo.update(tipo=dados["tipo_ocorrencia"], detalhes=dados.get("detalhes"), sessao_id=sessao_id)
            return "POST", "/api/notebook/ocorrencias", corpo
        return None

    def enviar_fila(self, pin_para_retomar: str | None = None):
        """Envia a fila, em ordem. Devolve:
        "vazia" (tudo enviado), "sem_rede", "aguardando_pin" ou, se uma
        retomada com PIN for recusada, a Resposta do servidor.
        """
        with self._trava:
            while True:
                item = self.arm.primeiro()
                if item is None:
                    return "vazia"
                pedido = self._traduzir(item)
                if pedido is None:
                    log.warning("item %s (%s) sem sessão no servidor; descartado", item["seq"], item["tipo"])
                    self.arm.remover(item["seq"])
                    continue
                try:
                    resposta = self._pedir(*pedido)
                except (SemRede, TokenRecusado):
                    return "sem_rede"
                if resposta.ok:
                    if resposta.dados.get("aviso"):
                        self._mostrar_aviso(resposta.dados["aviso"])
                    self.arm.remover(item["seq"])
                    continue
                if resposta.erro == "sessao_encerrada" and item["dados"].get("motivo") == "inatividade":
                    self.arm.remover(item["seq"])  # o servidor já tinha fechado: não se reabre para fechar
                    continue
                if resposta.erro == "sessao_encerrada" and item["tipo"] in ("sinal", "encerramento"):
                    local = item["dados"]["sessao"]
                    atual = self.sessao_atual()
                    eh_atual = atual is not None and atual["local"] == local
                    if eh_atual and self.modo == TELA_APAGADA and pin_para_retomar is None:
                        return "aguardando_pin"  # tela apagou: só retoma com o PIN (item 5)
                    resultado = self._retomar(local, item["hora_evento"], pin_para_retomar if eh_atual else None)
                    if resultado == "ok":
                        continue  # reenvia o mesmo item, agora na sessão retomada
                    if resultado == "sem_rede":
                        return "sem_rede"
                    if isinstance(resultado, Resposta) and resultado.erro in ("dados_nao_conferem",
                                                                              "aguarde_para_tentar"):
                        return resultado
                    # Retomada recusada (ex.: o aluno entrou em outra máquina).
                    self.arm.remover_da_sessao(local)
                    if eh_atual:
                        self._encerrar_local("Sua sessão foi encerrada no servidor. Entre de novo.")
                    continue
                log.warning("item %s (%s) recusado: %s", item["seq"], item["tipo"], resposta.dados)
                self.arm.remover(item["seq"])

    def _retomar(self, local: str, hora_evento: str, pin: str | None = None):
        token = self._tokens().get(local)
        if not token:
            return "recusada"
        novo = secrets.token_urlsafe(32)
        corpo = {"token_sessao": token, "token_novo": novo, **self._horas(hora_evento)}
        if pin is not None:
            corpo["pin"] = pin
        try:
            resposta = self._pedir("POST", "/api/notebook/sessoes/retomar", corpo)
        except (SemRede, TokenRecusado):
            return "sem_rede"
        if resposta.ok:
            self._guardar_sessao_servidor(local, resposta.dados["sessao_id"],
                                          None if resposta.dados.get("ja_aberta") else novo)
            return "ok"
        return resposta

    # ============================================================ ações do aluno

    def _abrir_local(self, local: str, turma: str, email: str, nome: str, origem: str) -> None:
        self.arm.gravar_estado(sessao={"local": local, "turma": turma, "email": email, "nome": nome, "origem": origem,
                                       "aberta_em": self._agora_iso()})
        self._ultimo_sinal = self.relogio()
        self._mudar_modo(SESSAO)

    def _encerrar_local(self, mensagem: str = "") -> None:
        self.arm.gravar_estado(sessao=None)
        self._mudar_modo(LOGIN, mensagem)

    def entrar(self, turma: str, email: str, pin: str) -> Resultado:
        if _SENHA_DO_DIA.fullmatch(pin or ""):
            return self.entrar_com_senha_do_dia(pin)  # o adm (ou quem ele mandou) liberando
        turma, email = " ".join((turma or "").split()), chave_email(email)
        if not turma or not email:
            return Resultado(False, "Escolha a turma e digite o e-mail.")
        if not _PIN.fullmatch(pin or ""):
            return Resultado(False, "O PIN tem 4 dígitos.")
        with self._trava:
            if self.modo != LOGIN:
                return Resultado(False, "Já existe uma sessão aberta.")
            chave = email
            espera = self._espera_restante(chave)
            if espera:
                return Resultado(False, f"Aguarde {espera} s para tentar de novo.", segundos_espera=espera)
            local, token = f"L-{uuid.uuid4().hex}", secrets.token_urlsafe(32)

            # Só o servidor libera. Tenta sempre (sem a espera de 10 s entre
            # tentativas): o aluno está na frente, e as chamadas têm timeout.
            if self.enviar_fila() != "vazia":
                return self._sem_servidor()
            try:
                resposta = self._pedir("POST", "/api/notebook/login",
                                       {"turma": turma, "email": email, "pin": pin, "token_sessao": token,
                                        **self._horas()})
            except (SemRede, TokenRecusado):
                return self._sem_servidor()
            if not resposta.ok:
                return self._resultado_de_erro(resposta, chave)
            if type(resposta.dados.get("sessao_id")) is not int:
                return self._sem_servidor()  # não é a resposta de um login: não libera
            self._limpar_espera(chave)
            self._guardar_sessao_servidor(local, resposta.dados["sessao_id"], token)
            self._limpar_aviso()
            self._abrir_local(local, resposta.dados.get("turma") or turma, email,
                              resposta.dados.get("nome") or email, "online")
            return Resultado(True)

    def primeiro_acesso(self, turma: str, email: str, pin: str, confirmacao: str) -> Resultado:
        turma, email = " ".join((turma or "").split()), chave_email(email)
        if not turma or not email:
            return Resultado(False, "Escolha a turma e digite o e-mail.")
        if not _PIN.fullmatch(pin or ""):
            return Resultado(False, "O PIN tem 4 dígitos.")
        if pin != confirmacao:
            return Resultado(False, "Os dois PINs digitados são diferentes.")
        with self._trava:
            try:
                resposta = self._pedir("POST", "/api/notebook/cadastro-pin",
                                       {"turma": turma, "email": email, "pin": pin, "confirmacao": confirmacao})
            except (SemRede, TokenRecusado):
                return self._sem_servidor()
            if not resposta.ok:
                return Resultado(False, resposta.dados.get("mensagem") or "Não foi possível criar o PIN.")
            resultado = self.entrar(turma, email, pin)
            if resultado.ok:
                resultado.mensagem = "PIN criado. " + resultado.mensagem
            return resultado

    def voltar_da_tela_apagada(self, pin: str) -> Resultado:
        if not _PIN.fullmatch(pin or ""):
            return Resultado(False, "O PIN tem 4 dígitos.")
        with self._trava:
            sessao = self.sessao_atual()
            if self.modo != TELA_APAGADA or sessao is None:
                return Resultado(False, "Nada para desbloquear.")
            if self._encerrar_se_ficou_bloqueada():
                return Resultado(False, POR_INATIVIDADE)
            chave = sessao["email"]
            espera = self._espera_restante(chave)
            if espera:
                return Resultado(False, f"Aguarde {espera} s para tentar de novo.", segundos_espera=espera)

            # O PIN só é conferido no servidor. Sem ele, continua bloqueado.
            estado_fila = self.enviar_fila(pin_para_retomar=pin)
            if isinstance(estado_fila, Resposta):
                return self._resultado_de_erro(estado_fila, chave)
            if self.sessao_atual() is None:
                return Resultado(False, "Sua sessão foi encerrada no servidor. Entre de novo.")
            sessao_id = self._mapa().get(sessao["local"])
            if estado_fila != "vazia" or sessao_id is None:
                return self._sem_servidor()
            resultado = self._confirmar_ao_vivo(sessao["local"], sessao_id, pin, chave)
            return resultado if resultado is not None else self._sem_servidor()

    def _confirmar_ao_vivo(self, local, sessao_id, pin, chave) -> Resultado | None:
        """None = caiu a rede no meio; o notebook continua bloqueado."""
        try:
            resposta = self._pedir("POST", f"/api/notebook/sessoes/{sessao_id}/confirmar-pin",
                                   {"pin": pin, **self._horas()})
        except (SemRede, TokenRecusado):
            return None
        if resposta.erro == "sessao_encerrada":
            resposta = self._retomar(local, self._agora_iso(), pin)
            if resposta == "ok":
                resposta = Resposta(200, {"ok": True})
            elif resposta == "sem_rede":
                return None
            elif resposta == "recusada" or resposta.erro in ("retomada_recusada", "sessao_nao_encontrada"):
                self.arm.remover_da_sessao(local)
                self._encerrar_local("Sua sessão foi encerrada no servidor. Entre de novo.")
                return Resultado(False, "Sua sessão foi encerrada no servidor. Entre de novo.")
        if not resposta.ok:
            return self._resultado_de_erro(resposta, chave)
        if resposta.dados.get("ok") is not True:
            return None  # não é a confirmação do PIN: continua bloqueado
        self._limpar_espera(chave)
        self._mudar_modo(SESSAO)
        return Resultado(True)

    def _bloquear(self, agora: datetime) -> None:
        """Re-lock. Guarda QUANDO bloqueou: se o notebook dormiu, é quando a tela
        devia ter voltado (2 min depois do último toque), não agora."""
        ocioso = self.plataforma.segundos_ocioso()
        atraso = max(0.0, ocioso - self.cfg.minutos_inatividade * 60)
        sessao = self.sessao_atual() or {}
        bloqueada_em = agora - timedelta(seconds=int(atraso))
        if sessao.get("aberta_em"):
            bloqueada_em = max(bloqueada_em, datetime.fromisoformat(sessao["aberta_em"]))
        self.arm.gravar_estado(bloqueada_em=bloqueada_em)
        self._mudar_modo(TELA_APAGADA)

    def _encerrar_se_ficou_bloqueada(self) -> bool:
        """30 min na tela bloqueada: encerra, com a saída no momento do bloqueio."""
        bloqueada_em, sessao = self.arm.estado("bloqueada_em"), self.sessao_atual()
        if (self.modo != TELA_APAGADA or sessao is None or bloqueada_em is None
                or self.relogio() - bloqueada_em < LIMITE_TELA_BLOQUEADA):
            return False
        # Sinais da tela bloqueada que não subiram não interessam mais (e não
        # devem fazer o servidor retomar a sessão só para encerrá-la).
        for item in self.arm.itens():
            if item["dados"].get("sessao") == sessao["local"] and item["dados"].get("tela") == "bloqueada":
                self.arm.remover(item["seq"])
        self.arm.adicionar("encerramento", {"sessao": sessao["local"], "motivo": "inatividade"}, bloqueada_em)
        self._encerrar_local(POR_INATIVIDADE)
        return True

    def outro_aluno(self) -> None:
        """Encerra a sessão atual como normal e volta ao login (revezamento)."""
        with self._trava:
            sessao = self.sessao_atual()
            if sessao is not None:
                self._enfileirar("encerramento", {"sessao": sessao["local"]})
            self._encerrar_local()
        if self._rede_liberada():
            self.enviar_fila()

    # ===================================================================== adm

    def desbloquear_adm(self, senha: str) -> Resultado:
        """Só online: nada que sirva para conferir a senha fica no notebook."""
        with self._trava:
            if self.modo != LOGIN:
                return Resultado(False, "O desbloqueio é feito na tela de login.")
            try:
                resposta = self._pedir("POST", "/api/adm/desbloqueio-maquina", {"senha": senha})
            except TokenRecusado:
                return Resultado(False, MAQUINA_RECUSADA)
            except LimiteDePedidos:
                return self._sem_servidor()
            except SemRede:
                return Resultado(False, ADM_SEM_CONEXAO)
            if not resposta.ok or resposta.dados.get("ok") is not True:
                return Resultado(False, resposta.dados.get("mensagem") or "Senha incorreta.")
            self._mudar_modo(MANUTENCAO)
            return Resultado(True)

    def entrar_com_senha_do_dia(self, senha: str) -> Resultado:
        """Senha do dia no campo do PIN: libera como o desbloqueio do adm (manutenção).
        Só online; o site confere e registra a entrada."""
        with self._trava:
            if self.modo != LOGIN:
                return Resultado(False, "Já existe uma sessão aberta.")
            try:
                resposta = self._pedir("POST", "/api/notebook/senha-do-dia", {"senha": senha})
            except TokenRecusado:
                return Resultado(False, MAQUINA_RECUSADA)
            except LimiteDePedidos:
                return self._sem_servidor()
            except SemRede:
                return Resultado(False, SEM_CONEXAO)
            if not resposta.ok or resposta.dados.get("ok") is not True:
                return Resultado(False, "Dados não conferem." if resposta.erro == "senha_incorreta"
                                 else resposta.dados.get("mensagem") or "Dados não conferem.")
            self._mudar_modo(MANUTENCAO)
            return Resultado(True)

    def sair_porque_o_adm_desligou(self) -> bool:
        """O adm desligou o bloqueio no painel: encerra a sessão aberta (se houver)
        e autoriza a saída, para a vigia não reabrir. Só vale com o aviso do site."""
        if not self.bloqueio_desligado:
            return False
        self.desligamento()
        with self._trava:
            self.saida_autorizada = True
        return True

    def precisa_reconfigurar(self) -> bool:
        """O site recusou o token (o número foi configurado em outro notebook, ou a
        máquina foi revogada) e ninguém está usando: volta a pedir o número."""
        return self.token_recusado and self.modo == LOGIN

    def autorizar_saida(self) -> bool:
        """"Fechar o Bastião": só na manutenção, isto é, depois da senha do adm."""
        with self._trava:
            self.saida_autorizada = self.modo == MANUTENCAO
            return self.saida_autorizada

    def sair_da_manutencao(self) -> None:
        with self._trava:
            if self.modo == MANUTENCAO:
                self._mudar_modo(LOGIN)

    def _atualizar_turmas(self) -> None:
        """Lista de turmas da tela de login. Sem rede, serve também de teste de volta."""
        try:
            resposta = self._pedir("GET", "/api/notebook/turmas")
        except (SemRede, TokenRecusado):
            return
        self._ultimas_turmas = self.relogio()
        turmas = resposta.dados.get("turmas") if resposta.ok else None
        vigia = resposta.dados.get("vigia") if resposta.ok else None
        if isinstance(vigia, dict):  # o site ajusta, dentro de uma faixa segura
            self.detector.limite_s = na_faixa(vigia.get("segundos"), FAIXA_LIMITE_S, LIMITE_S)
            self.detector.tolerancia_s = na_faixa(vigia.get("tolerancia"), FAIXA_TOLERANCIA_S, TOLERANCIA_S)
        if resposta.ok:
            self.bloqueio_desligado = resposta.dados.get("bloqueio_desligado") is True
        if isinstance(turmas, list) and turmas != self.turmas:
            self.turmas = [str(t) for t in turmas]
            self.eventos.put((TURMAS, ""))

    # ====================================================== contorno da trava

    def _registrar_contorno(self, tipo: str, detalhes: dict) -> bool:
        """No máximo uma ocorrência a cada 10 min (não inunda a fila)."""
        agora = self.relogio()
        if self._ultimo_uso_sem_sessao is not None and agora - self._ultimo_uso_sem_sessao < INTERVALO_USO_SEM_SESSAO:
            return False
        self._ultimo_uso_sem_sessao = agora
        sessao = self.sessao_atual()
        self._enfileirar_ocorrencia(tipo, detalhes, sessao["local"] if sessao and self.modo == TELA_APAGADA else None)
        return True

    def vigiar(self) -> bool:
        """Chamado uma vez por segundo por uma thread só dele. Não usa a rede nem
        a trava do ciclo, que pode estar esperando um timeout."""
        agora, modo = self.monotonico(), self.modo
        if modo != self._modo_vigiado:  # a tela acabou de abrir ou de voltar
            self._modo_vigiado = modo
            self.detector.abriu(agora)
        if (not self.vigiar_burla or modo not in (LOGIN, TELA_APAGADA) or self.desligando()
                or self.plataforma.tela_bloqueada()):
            self.detector.abriu(agora)  # ao sair desta situação, a tolerância recomeça
            return False
        duracao = self.detector.observar(agora, self.plataforma.situacao_da_tela(), self.plataforma.segundos_ocioso())
        if duracao is None or self.modo != modo:
            return False
        # Na tela de login não há sessão; na de bloqueio, a sessão é de quem saiu.
        tipo = "uso_sem_sessao" if modo == LOGIN else "janela_contornada"
        return self._registrar_contorno(tipo, {"segundos_de_uso_continuo": int(duracao)})

    # ============================================================= desligamento

    def desligando(self) -> bool:
        """Um desligamento que não se conclui (nem é cancelado) deixa de valer."""
        return (self._desligando_desde is not None
                and self.monotonico() - self._desligando_desde < VALIDADE_DO_DESLIGAMENTO_S)

    def desligamento_comecou(self) -> None:
        """O Windows perguntou se pode desligar. Ainda pode ser cancelado: a
        sessão continua; só não é burla o Windows esconder as janelas."""
        self._desligando_desde = self.monotonico()

    def desligamento_cancelado(self) -> None:
        """Alguém desistiu de desligar: volta tudo ao normal, inclusive a vigilância."""
        self._desligando_desde = None

    def desligamento(self) -> None:
        """Windows desligando de fato, ou aluno saindo: grava o encerramento normal."""
        self._desligando_desde = self.monotonico()
        with self._trava:
            sessao = self.sessao_atual()
            if sessao is not None:
                self._enfileirar("encerramento", {"sessao": sessao["local"]})
            self.arm.gravar_estado(sessao=None)
            self.modo = LOGIN
            if self._rede_liberada():
                self.enviar_fila()  # uma tentativa; se não subir, o servidor fecha pelo último sinal

    # ==================================================================== ciclo

    def ciclo(self) -> None:
        """Chamado a cada segundo pela thread de trabalho. Barato quando ocioso."""
        agora = self.relogio()
        with self._trava:
            # Bloqueio e fim por inatividade vêm antes do sinal: o sinal diz se a tela estava em uso.
            if self.modo == SESSAO and (
                self.plataforma.tela_bloqueada()
                or self.plataforma.segundos_ocioso() >= self.cfg.minutos_inatividade * 60
            ):
                self._bloquear(agora)
            self._encerrar_se_ficou_bloqueada()
            sessao = self.sessao_atual()
            if self.modo in (SESSAO, TELA_APAGADA) and sessao is not None:
                if self._ultimo_sinal is None or (agora - self._ultimo_sinal).total_seconds() >= self.cfg.intervalo_sinal_s:
                    self._ultimo_sinal = agora
                    self._enfileirar("sinal", {"sessao": sessao["local"],
                                               **({"tela": "bloqueada"} if self.modo == TELA_APAGADA else {})})

        if self._rede_liberada():
            if len(self.arm):
                self.enviar_fila()
            # Sem rede, este pedido curto também serve de teste (a cada 10 s)
            # para perceber que o servidor voltou, mesmo sem nada na fila.
            if (self.online is False or self._ultimas_turmas is None
                    or agora - self._ultimas_turmas >= INTERVALO_TURMAS):
                self._atualizar_turmas()


class Trabalhador(threading.Thread):
    """Roda `nucleo.ciclo()` a cada segundo, em segundo plano."""

    def __init__(self, nucleo: Nucleo, intervalo_s: float = 1.0):
        super().__init__(name="bastiao-trabalhador", daemon=True)
        self.nucleo = nucleo
        self.intervalo_s = intervalo_s
        self.parar = threading.Event()

    def run(self) -> None:
        while not self.parar.wait(self.intervalo_s):
            try:
                self.nucleo.ciclo()
            except Exception:  # noqa: BLE001 — nunca derrubar o cliente
                log.exception("erro no ciclo")


class Sentinela(threading.Thread):
    """Roda `nucleo.vigiar()` uma vez por segundo, sem nunca esperar a rede."""

    def __init__(self, nucleo: Nucleo, intervalo_s: float = 1.0):
        super().__init__(name="bastiao-sentinela", daemon=True)
        self.nucleo, self.intervalo_s = nucleo, intervalo_s
        self.parar = threading.Event()

    def run(self) -> None:
        while not self.parar.wait(self.intervalo_s):
            try:
                self.nucleo.vigiar()
            except Exception:  # noqa: BLE001 — nunca derrubar o cliente
                log.exception("erro na vigilância")
