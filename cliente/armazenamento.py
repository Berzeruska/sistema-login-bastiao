"""Fila e estado local, num arquivo cifrado (Fernet).

Fernet = AES + HMAC: além de esconder o conteúdo, detecta qualquer alteração.
Arquivo mexido não decifra, e isso vira a ocorrência "fila_adulterada".

Cada fila tem uma `instancia` (aleatória) e numera os itens (seq 1, 2, 3...).
O servidor acompanha a numeração: um buraco (itens apagados) ou uma fila nova
no lugar da antiga viram ocorrência lá. O arquivo `fila.id`, em texto puro,
guarda a instância atual: se a fila sumir e ele ficar, o cliente percebe
na hora ("fila_apagada").
"""

import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class Armazenamento:
    def __init__(self, pasta: str | Path, chave: str):
        self.pasta = Path(pasta)
        self.arquivo = self.pasta / "fila.bin"
        self.marcador = self.pasta / "fila.id"
        self._fernet = Fernet(chave.encode("ascii"))
        self._trava = threading.RLock()
        self._dados: dict = {}

    # ------------------------------------------------------------ abrir/salvar

    def abrir(self) -> list[dict]:
        """Carrega o arquivo. Devolve ocorrências de adulteração detectadas."""
        self.pasta.mkdir(parents=True, exist_ok=True)
        ocorrencias = []
        with self._trava:
            if self.arquivo.exists():
                try:
                    self._dados = json.loads(self._fernet.decrypt(self.arquivo.read_bytes()))
                    return ocorrencias
                except (InvalidToken, ValueError):
                    guardado = self.arquivo.with_name(f"fila.adulterada-{uuid.uuid4().hex[:8]}.bin")
                    os.replace(self.arquivo, guardado)
                    ocorrencias.append({"tipo": "fila_adulterada",
                                        "detalhes": {"copia_guardada": guardado.name,
                                                     "instancia_anterior": self._ler_marcador()}})
            elif self.marcador.exists():
                ocorrencias.append({"tipo": "fila_apagada",
                                    "detalhes": {"instancia_anterior": self._ler_marcador()}})
            self._dados = {"instancia": uuid.uuid4().hex, "proximo_seq": 1, "itens": [], "estado": {}}
            self._salvar()
            self.marcador.write_text(self._dados["instancia"], encoding="ascii")
        return ocorrencias

    def _ler_marcador(self) -> str | None:
        try:
            return self.marcador.read_text(encoding="ascii").strip() or None
        except OSError:
            return None

    def _salvar(self) -> None:
        # Grava num temporário e troca: uma queda de energia no meio da
        # gravação não deixa o arquivo pela metade.
        temporario = self.arquivo.with_suffix(".tmp")
        temporario.write_bytes(self._fernet.encrypt(json.dumps(self._dados).encode("utf-8")))
        os.replace(temporario, self.arquivo)

    # ------------------------------------------------------------------ estado

    @property
    def instancia(self) -> str:
        return self._dados["instancia"]

    def estado(self, chave, padrao=None):
        with self._trava:
            return self._dados["estado"].get(chave, padrao)

    def gravar_estado(self, **valores) -> None:
        with self._trava:
            self._dados["estado"].update(valores)
            self._salvar()

    def apagar_estado(self, chave: str) -> None:
        with self._trava:
            if chave in self._dados["estado"]:
                del self._dados["estado"][chave]
                self._salvar()

    # -------------------------------------------------------------------- fila

    def adicionar(self, tipo: str, dados: dict, hora_evento: datetime) -> dict:
        with self._trava:
            item = {"seq": self._dados["proximo_seq"], "tipo": tipo, "dados": dados,
                    "hora_evento": hora_evento.isoformat(timespec="seconds")}
            self._dados["proximo_seq"] += 1
            self._dados["itens"].append(item)
            self._salvar()
            return item

    def itens(self) -> list[dict]:
        with self._trava:
            return [dict(i) for i in self._dados["itens"]]

    def primeiro(self) -> dict | None:
        with self._trava:
            return dict(self._dados["itens"][0]) if self._dados["itens"] else None

    def remover(self, seq: int) -> None:
        with self._trava:
            self._dados["itens"] = [i for i in self._dados["itens"] if i["seq"] != seq]
            self._salvar()

    def remover_da_sessao(self, sessao_local: str) -> int:
        with self._trava:
            antes = len(self._dados["itens"])
            self._dados["itens"] = [i for i in self._dados["itens"]
                                    if i["dados"].get("sessao") != sessao_local]
            self._salvar()
            return antes - len(self._dados["itens"])

    def __len__(self) -> int:
        with self._trava:
            return len(self._dados["itens"])
