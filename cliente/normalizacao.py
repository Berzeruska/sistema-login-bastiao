"""Mesma normalização de sala e nome do servidor (servidor/regras.py).

Usada só para o cliente lembrar, por aluno, a espera de 30 s informada pelo
servidor. Quem confere de verdade é o servidor.
"""

import re
import unicodedata

_SALA_IGNORAR_ANTES = str.maketrans("", "", "ºª°")
_SALA_IGNORAR_DEPOIS = re.compile(r"[\s\-‐‑–—]+")


def _sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def chave_nome(texto) -> str:
    return " ".join(_sem_acento(texto or "").casefold().split())


def chave_sala(texto) -> str:
    texto = (texto or "").translate(_SALA_IGNORAR_ANTES)
    return _SALA_IGNORAR_DEPOIS.sub("", _sem_acento(texto).casefold())


def chave_aluno(sala, nome) -> str:
    return f"{chave_sala(sala)}|{chave_nome(nome)}"
