"""Mesma normalização de e-mail do servidor (servidor/regras.py).

Usada só para o cliente lembrar, por aluno, a espera de 30 s informada pelo
servidor. Quem confere de verdade é o servidor.
"""


def chave_email(texto) -> str:
    return (texto or "").strip().lower()
