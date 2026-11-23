"""Fila e estado do cliente: SÓ NA MEMÓRIA.

Nada daqui vai para o disco: nenhum dado de aluno, PIN, sessão ou registro fica
no notebook (no disco só há o cliente.json: endereço do site, número e token).
Se o cliente for fechado, o que estava na fila se perde, e tudo bem: o servidor
fecha a sessão pelo último sinal que recebeu ("sem aviso").

A fila serve para uma queda curta de rede durante uma sessão já verificada.
Cada execução tem uma `instancia` (aleatória) e numera os itens (1, 2, 3...):
assim o servidor não aplica duas vezes um item reenviado.
"""

import threading
import uuid
from datetime import datetime


class Armazenamento:
    def __init__(self):
        self.instancia = uuid.uuid4().hex
        self._trava = threading.RLock()
        self._proximo_seq = 1
        self._itens: list[dict] = []
        self._estado: dict = {}

    # ------------------------------------------------------------------ estado

    def estado(self, chave, padrao=None):
        with self._trava:
            return self._estado.get(chave, padrao)

    def gravar_estado(self, **valores) -> None:
        with self._trava:
            self._estado.update(valores)

    # -------------------------------------------------------------------- fila

    def adicionar(self, tipo: str, dados: dict, hora_evento: datetime) -> dict:
        with self._trava:
            item = {"seq": self._proximo_seq, "tipo": tipo, "dados": dados,
                    "hora_evento": hora_evento.isoformat(timespec="seconds")}
            self._proximo_seq += 1
            self._itens.append(item)
            return item

    def itens(self) -> list[dict]:
        with self._trava:
            return [dict(i) for i in self._itens]

    def primeiro(self) -> dict | None:
        with self._trava:
            return dict(self._itens[0]) if self._itens else None

    def remover(self, seq: int) -> None:
        with self._trava:
            self._itens = [i for i in self._itens if i["seq"] != seq]

    def remover_da_sessao(self, sessao_local: str) -> int:
        with self._trava:
            antes = len(self._itens)
            self._itens = [i for i in self._itens if i["dados"].get("sessao") != sessao_local]
            return antes - len(self._itens)

    def __len__(self) -> int:
        with self._trava:
            return len(self._itens)
