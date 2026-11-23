"""O "cérebro" do cliente, sem nada de interface.

Regras gerais:
- A ENTRADA exige o servidor: o PIN é sempre conferido lá (login, primeiro
  acesso e volta da tela apagada). Sem servidor, o notebook fica travado e a
  tela diz "Sem conexão com o servidor — chame o responsável". Não existe
  login provisório.
- Uma sessão já verificada continua numa queda curta de rede: sinais e
  encerramento ficam na fila cifrada e sobem, em ordem, quando a rede volta.
- Rede só com timeout de 3 s, para a tela nunca congelar.
- A tela (tela.py) nunca chama estes métodos na thread dela: usa threads
  em segundo plano, e recebe as mudanças de modo pela fila `eventos`.

Modos: login -> sessao -> tela_apagada -> sessao ...; e manutencao (adm).

BURLA DO LOGIN = a máquina usada por cima da tela de verificação: a tela
empurrada para trás ou minimizada COM o notebook em uso (o cliente vivo
detecta). Não dispara com bateria acabando, falta de energia, desligamento
normal nem com a tela do Windows bloqueada. "Cliente encerrado à força",
sozinho, é só uma ocorrência comum (não distingue sabotagem de bateria).
Quando o servidor confirma a burla, o aviso aparece na tela do notebook.
"""

import hashlib
import hmac
import logging
import math
import queue
import re
import secrets
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from .armazenamento import Armazenamento
from .configuracao import ConfiguracaoCliente
from .normalizacao import chave_aluno
from .plataforma import Plataforma
from .rede import LimiteDePedidos, Resposta, SemRede, Servidor, TokenRecusado

log = logging.getLogger("bastiao.cliente")

LOGIN, SESSAO, TELA_APAGADA, MANUTENCAO = "login", "sessao", "tela_apagada", "manutencao"
AVISO = "aviso"  # evento para a tela: mudou o aviso de BURLA DO LOGIN (não é um modo)

SEM_CONEXAO = "Sem conexão com o servidor — chame o responsável"
MAQUINA_RECUSADA = "Este notebook não está autorizado no servidor — chame o responsável"

ESPERA_ENTRE_TENTATIVAS_DE_REDE = timedelta(seconds=10)
INTERVALO_BATIMENTO = timedelta(seconds=60)
INTERVALO_HASH_ADM = timedelta(minutes=30)
INTERVALO_USO_SEM_SESSAO = timedelta(minutes=10)
OCIOSO_CONTA_COMO_USO_S = 30

_PIN = re.compile(r"[0-9]{4}")


@dataclass
class Resultado:
    ok: bool
    mensagem: str = ""
    offline: bool = False  # desbloqueio do adm feito sem rede (registro vai depois)
    segundos_espera: int = 0


def agora_local() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


def conferir_senha_pbkdf2(senha: str, guardado: str | None) -> bool:
    """Mesmo formato do servidor: pbkdf2_sha256$iteracoes$sal$hash."""
    try:
        formato, iteracoes, sal, esperado = (guardado or "").split("$")
        if formato != "pbkdf2_sha256":
            return False
        derivado = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), bytes.fromhex(sal), int(iteracoes))
    except ValueError:
        return False
    return hmac.compare_digest(derivado.hex(), esperado)


class Nucleo:
    def __init__(self, cfg: ConfiguracaoCliente, servidor: Servidor, armazenamento: Armazenamento,
                 plataforma: Plataforma, relogio=agora_local):
        self.cfg = cfg
        self.servidor = servidor
        self.arm = armazenamento
        self.plataforma = plataforma
        self.relogio = relogio
        self.janela = None  # a tela informa, para a checagem de "uso sem sessão"
        self.eventos: "queue.Queue[tuple[str, str]]" = queue.Queue()
        self.modo = LOGIN
        self.online: bool | None = None
        self.token_recusado = False
        self._trava = threading.RLock()
        self._proxima_tentativa_rede: datetime | None = None
        self._limite_ate: datetime | None = None  # o servidor pediu para esperar (limite de pedidos)
        self._ultimo_sinal: datetime | None = None
        self._ultimo_batimento: datetime | None = None
        self._ultimo_hash_adm: datetime | None = None
        self._ultimo_uso_sem_sessao: datetime | None = None
        # False no modo --dev: janela comum, que perde a frente o tempo todo
        # sem que isso seja burla. E durante o desligamento, nada é burla.
        self.vigiar_burla = True
        self._desligando = False

    # =============================================================== início

    def iniciar(self) -> None:
        with self._trava:
            for ocorrencia in self.arm.abrir():
                self._enfileirar_ocorrencia(ocorrencia["tipo"], ocorrencia["detalhes"])
            batimento = self.arm.estado("batimento")
            sessao = self.arm.estado("sessao")
            if batimento and not self.arm.estado("encerrado_limpo", True):
                # A última execução não terminou direito: processo morto,
                # tela de login fechada à força, ou queda de energia.
                self._enfileirar_ocorrencia(
                    "cliente_encerrado_a_forca",
                    {"ultimo_batimento": batimento, "modo": self.arm.estado("modo"),
                     "aluno": {"sala": sessao["sala"], "nome": sessao["nome"]} if sessao else None},
                    sessao["local"] if sessao else None,
                )
            # A sessão que ficou aberta não continua: o servidor a fecha por
            # falta de sinal, e o aluno entra de novo.
            agora = self.relogio()
            self.arm.gravar_estado(sessao=None, encerrado_limpo=False, batimento=agora.isoformat(), modo=LOGIN)
            self._ultimo_batimento = agora
            self.modo = LOGIN
        self.ciclo()

    # ============================================================ utilidades

    def _agora_iso(self) -> str:
        return self.relogio().isoformat(timespec="seconds")

    def _mudar_modo(self, modo: str, mensagem: str = "") -> None:
        self.modo = modo
        self.arm.gravar_estado(modo=modo)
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
            self._ultimo_hash_adm = None  # voltou: atualiza o hash do adm já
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
            return "POST", f"/api/notebook/sessoes/{sessao_id}/{tipo}", corpo
        if tipo == "ocorrencia":
            corpo.update(tipo=dados["tipo_ocorrencia"], detalhes=dados.get("detalhes"), sessao_id=sessao_id)
            return "POST", "/api/notebook/ocorrencias", corpo
        if tipo == "desbloqueio_offline":
            return "POST", "/api/adm/desbloqueio-maquina-offline", corpo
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

    def _abrir_local(self, local: str, sala: str, nome: str, origem: str) -> None:
        self.arm.gravar_estado(sessao={"local": local, "sala": sala, "nome": nome, "origem": origem,
                                       "aberta_em": self._agora_iso()})
        self._ultimo_sinal = self.relogio()
        self._mudar_modo(SESSAO)

    def _encerrar_local(self, mensagem: str = "") -> None:
        self.arm.gravar_estado(sessao=None)
        self._mudar_modo(LOGIN, mensagem)

    def entrar(self, sala: str, nome: str, pin: str) -> Resultado:
        sala, nome = " ".join((sala or "").split()), " ".join((nome or "").split())
        if not sala or not nome:
            return Resultado(False, "Digite a sala e o nome.")
        if not _PIN.fullmatch(pin or ""):
            return Resultado(False, "O PIN tem 4 dígitos.")
        with self._trava:
            if self.modo != LOGIN:
                return Resultado(False, "Já existe uma sessão aberta.")
            chave = chave_aluno(sala, nome)
            espera = self._espera_restante(chave)
            if espera:
                return Resultado(False, f"Aguarde {espera} s para tentar de novo.", segundos_espera=espera)
            local, token = f"L-{uuid.uuid4().hex}", secrets.token_urlsafe(32)

            # Só o servidor libera. Tenta sempre (sem a espera de 10 s entre
            # tentativas): o aluno está na frente, e o timeout é de 3 s.
            if self.enviar_fila() != "vazia":
                return self._sem_servidor()
            try:
                resposta = self._pedir("POST", "/api/notebook/login",
                                       {"sala": sala, "nome": nome, "pin": pin, "token_sessao": token,
                                        **self._horas()})
            except (SemRede, TokenRecusado):
                return self._sem_servidor()
            if not resposta.ok:
                return self._resultado_de_erro(resposta, chave)
            self._limpar_espera(chave)
            self._guardar_sessao_servidor(local, resposta.dados["sessao_id"], token)
            self._limpar_aviso()
            self._abrir_local(local, sala, nome, "online")
            return Resultado(True)

    def primeiro_acesso(self, sala: str, nome: str, pin: str, confirmacao: str) -> Resultado:
        sala, nome = " ".join((sala or "").split()), " ".join((nome or "").split())
        if not sala or not nome:
            return Resultado(False, "Digite a sala e o nome.")
        if not _PIN.fullmatch(pin or ""):
            return Resultado(False, "O PIN tem 4 dígitos.")
        if pin != confirmacao:
            return Resultado(False, "Os dois PINs digitados são diferentes.")
        with self._trava:
            try:
                resposta = self._pedir("POST", "/api/notebook/cadastro-pin",
                                       {"sala": sala, "nome": nome, "pin": pin, "confirmacao": confirmacao})
            except (SemRede, TokenRecusado):
                return self._sem_servidor()
            if not resposta.ok:
                return Resultado(False, resposta.dados.get("mensagem") or "Não foi possível criar o PIN.")
            resultado = self.entrar(sala, nome, pin)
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
            chave = chave_aluno(sessao["sala"], sessao["nome"])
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
                resposta = Resposta(200, {})
            elif resposta == "sem_rede":
                return None
            elif resposta == "recusada" or resposta.erro in ("retomada_recusada", "sessao_nao_encontrada"):
                self.arm.remover_da_sessao(local)
                self._encerrar_local("Sua sessão foi encerrada no servidor. Entre de novo.")
                return Resultado(False, "Sua sessão foi encerrada no servidor. Entre de novo.")
        if not resposta.ok:
            return self._resultado_de_erro(resposta, chave)
        self._limpar_espera(chave)
        self._mudar_modo(SESSAO)
        return Resultado(True)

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
        with self._trava:
            if self.modo != LOGIN:
                return Resultado(False, "O desbloqueio é feito na tela de login.")
            if self._limite_ate is not None and self.relogio() < self._limite_ate:
                return self._sem_servidor()  # o servidor mandou esperar: não é falta de rede
            if self._rede_liberada():
                try:
                    resposta = self._pedir("POST", "/api/adm/desbloqueio-maquina", {"senha": senha})
                except LimiteDePedidos:
                    return self._sem_servidor()
                except (SemRede, TokenRecusado):
                    resposta = None
                if resposta is not None:
                    if resposta.ok:
                        self._mudar_modo(MANUTENCAO)
                        return Resultado(True)
                    return Resultado(False, resposta.dados.get("mensagem") or "Senha incorreta.")
            guardado = self.arm.estado("adm_hash")
            if not guardado:
                return Resultado(False, "Sem conexão, e este notebook ainda não tem a senha do adm guardada.")
            if not conferir_senha_pbkdf2(senha, guardado):
                return Resultado(False, "Senha incorreta.")
            self._enfileirar("desbloqueio_offline", {})
            self._mudar_modo(MANUTENCAO)
            return Resultado(True, "Desbloqueado sem conexão; o registro vai ao servidor depois.", offline=True)

    def sair_da_manutencao(self) -> None:
        with self._trava:
            if self.modo == MANUTENCAO:
                self._mudar_modo(LOGIN)

    def _atualizar_hash_adm(self) -> None:
        try:
            resposta = self._pedir("GET", "/api/notebook/adm-hash")
        except (SemRede, TokenRecusado):
            return
        if resposta.ok and resposta.dados.get("senha_hash"):
            self.arm.gravar_estado(adm_hash=resposta.dados["senha_hash"])
        self._ultimo_hash_adm = self.relogio()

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

    def _maquina_em_uso(self) -> bool:
        """Alguém mexe no notebook agora? (Não conta: vigia desligada no
        --dev, desligamento em andamento, tela do Windows bloqueada.)"""
        return (self.vigiar_burla and not self._desligando and not self.plataforma.tela_bloqueada()
                and self.plataforma.segundos_ocioso() < OCIOSO_CONTA_COMO_USO_S)

    def janela_contornada(self, como: str) -> bool:
        """A tela avisa que foi minimizada/escondida quando devia cobrir tudo.
        Só é burla com a máquina em uso (ex.: o Windows esconde as janelas
        ao desligar ou hibernar, e isso não conta)."""
        with self._trava:
            if self.modo not in (LOGIN, TELA_APAGADA) or not self._maquina_em_uso():
                return False
            return self._registrar_contorno("janela_contornada", {"como": como})

    # ============================================================= desligamento

    def desligamento(self) -> None:
        """Windows desligando ou aluno saindo: grava o encerramento normal."""
        self._desligando = True  # a partir daqui, janela escondida não é burla
        with self._trava:
            sessao = self.sessao_atual()
            if sessao is not None:
                self._enfileirar("encerramento", {"sessao": sessao["local"]})
            self.arm.gravar_estado(sessao=None, encerrado_limpo=True)
            self.modo = LOGIN
            if self._rede_liberada():
                self.enviar_fila()  # uma tentativa; o que não subir vai na próxima vez

    # ==================================================================== ciclo

    def ciclo(self) -> None:
        """Chamado a cada segundo pela thread de trabalho. Barato quando ocioso."""
        agora = self.relogio()
        with self._trava:
            if self._ultimo_batimento is None or agora - self._ultimo_batimento >= INTERVALO_BATIMENTO:
                self._ultimo_batimento = agora
                self.arm.gravar_estado(batimento=agora.isoformat())

            sessao = self.sessao_atual()
            if self.modo in (SESSAO, TELA_APAGADA) and sessao is not None:
                if self._ultimo_sinal is None or (agora - self._ultimo_sinal).total_seconds() >= self.cfg.intervalo_sinal_s:
                    self._ultimo_sinal = agora
                    self._enfileirar("sinal", {"sessao": sessao["local"]})

            if self.modo == SESSAO and (
                self.plataforma.tela_bloqueada()
                or self.plataforma.segundos_ocioso() >= self.cfg.minutos_inatividade * 60
            ):
                self._mudar_modo(TELA_APAGADA)

            if (self.modo in (LOGIN, TELA_APAGADA) and self._maquina_em_uso()
                    and not self.plataforma.janela_em_primeiro_plano(self.janela)):
                # Alguém usa o notebook, mas a tela de verificação foi
                # empurrada para trás: BURLA DO LOGIN. Na tela de login, não
                # há sessão; na de bloqueio, a sessão é de quem saiu.
                if self.modo == LOGIN:
                    self._registrar_contorno("uso_sem_sessao", {"segundos_ocioso": self.plataforma.segundos_ocioso()})
                else:
                    self._registrar_contorno("janela_contornada",
                                             {"como": "tela de bloqueio fora da frente com o notebook em uso"})

        if self._rede_liberada():
            if len(self.arm):
                self.enviar_fila()
            # Sem rede, este pedido curto também serve de teste (a cada 10 s)
            # para perceber que o servidor voltou, mesmo sem nada na fila.
            if (self.online is False or self._ultimo_hash_adm is None
                    or agora - self._ultimo_hash_adm >= INTERVALO_HASH_ADM):
                self._atualizar_hash_adm()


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
