"""Quando marcar BURLA DO LOGIN (o "preto"). Só a conta, sem Windows e sem rede.

Preto = a máquina USADA DE VERDADE sem sessão válida. Para isso é preciso, ao
mesmo tempo e de forma contínua, por mais que alguns segundos (5, configurável):
- outra janela visível por cima da tela de verificação; e
- teclado ou mouse em uso, DEPOIS que a tela perdeu a frente.

Nunca é preto: a tela fechada que volta sozinha (cada abertura tem uma
tolerância), uma janela que aparece e some, alguém parado na frente de um aviso
do Windows, ou qualquer leitura incerta. Na dúvida, não marca: o registro
preto precisa ser confiável.
"""

NA_FRENTE, FORA, INCERTA = "na_frente", "fora", "incerta"

LIMITE_S = 5
TOLERANCIA_S = 10
ATIVO_S = 1.5        # houve tecla ou mouse desde a última olhada (uma por segundo)
PAUSA_MAXIMA_S = 3   # pausa maior que esta quebra o "contínuo"
# Limites do que o site pode configurar: nem preto num piscar, nem nunca.
FAIXA_LIMITE_S = (3, 60)
FAIXA_TOLERANCIA_S = (5, 120)


def na_faixa(valor, faixa: tuple[int, int], padrao: int) -> int:
    if type(valor) is not int:
        return padrao
    return min(faixa[1], max(faixa[0], valor))


def classificar_tela(nosso_pid: int, pid_da_frente: int | None, pid_no_ponto: int | None) -> str:
    """Onde está a tela de verificação.

    `pid_da_frente`: de quem é a janela em primeiro plano. `pid_no_ponto`: de
    quem é a janela que se VÊ no meio dela. Outro programa pode ter o foco do
    teclado estando escondido atrás da nossa tela: isso não é uso.
    """
    if pid_da_frente is None:
        return INCERTA
    if pid_da_frente == nosso_pid:
        return NA_FRENTE
    if pid_no_ponto is None:
        return INCERTA
    if pid_no_ponto == nosso_pid:
        return NA_FRENTE
    return FORA if pid_no_ponto == pid_da_frente else INCERTA


class DetectorDeUso:
    """Recebe uma observação por segundo. Os tempos são monotônicos, em segundos."""

    def __init__(self, limite_s: int = LIMITE_S, tolerancia_s: int = TOLERANCIA_S):
        self.limite_s, self.tolerancia_s = limite_s, tolerancia_s
        self._aberta_em: float | None = None
        self._ultima_olhada: float | None = None
        self.zerar()

    def zerar(self) -> None:
        self._inicio: float | None = None       # primeiro toque do uso contínuo
        self._ultimo_toque: float | None = None

    def abriu(self, agora: float) -> None:
        """A tela acabou de abrir ou de voltar: começa a tolerância."""
        self._aberta_em = agora
        self.zerar()

    def observar(self, agora: float, situacao: str, ocioso_s: float) -> float | None:
        """Devolve quantos segundos de uso contínuo, quando é burla; senão, None."""
        anterior, self._ultima_olhada = self._ultima_olhada, agora
        if anterior is not None and not 0 <= agora - anterior <= PAUSA_MAXIMA_S:
            self.zerar()  # ficou sem olhar (notebook dormiu, máquina lenta): não dá para dizer que foi contínuo
        if self._aberta_em is None:
            self._aberta_em = agora
        if agora - self._aberta_em < self.tolerancia_s or situacao != FORA:
            self.zerar()
            return None
        if ocioso_s >= ATIVO_S:
            if self._ultimo_toque is not None and agora - self._ultimo_toque > PAUSA_MAXIMA_S:
                self.zerar()
            return None
        if self._ultimo_toque is None or agora - self._ultimo_toque > PAUSA_MAXIMA_S:
            self._inicio = agora
        self._ultimo_toque = agora
        duracao = agora - self._inicio
        if duracao < self.limite_s:
            return None
        self.zerar()
        return duracao
