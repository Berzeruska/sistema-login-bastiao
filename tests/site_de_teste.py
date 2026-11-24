"""Um waitress de verdade, numa porta livre, que os testes ligam e desligam.

Fechar o servidor de fora do fio dele deixava o select() com um descritor morto
("Bad file descriptor"): um aviso inofensivo, mas que esconderia um de verdade.
Aqui quem fecha tudo é o próprio fio do servidor, acordado pelo gatilho dele.
"""

import contextlib
import threading

import waitress
from waitress import wasyncore


class SiteDeTeste:
    def __init__(self, app, threads=2, **opcoes):
        self._servidor = waitress.create_server(app, host="127.0.0.1", port=0, threads=threads, **opcoes)
        self.porta = self._servidor.effective_port
        self.url = f"http://127.0.0.1:{self.porta}"
        self._fio = threading.Thread(target=self._servidor.run, daemon=True)
        self._fio.start()

    def fechar(self) -> None:
        with contextlib.suppress(OSError):  # já fechado
            self._servidor.trigger.pull_trigger(lambda: wasyncore.close_all(self._servidor._map, ignore_all=True))
        self._fio.join(5)
        assert not self._fio.is_alive(), "o servidor de teste não parou"
        self._servidor.task_dispatcher.shutdown()
