"""Senha mestra POR MÁQUINA: desativa o Bastião neste notebook, mesmo sem internet.

O site calcula a senha (chave secreta + máquina + número da troca) e a mostra
só no painel do adm. O notebook recebe e guarda SÓ A IMPRESSÃO dela (PBKDF2,
lenta de propósito), nunca a senha: confere sem rede, mas quem copiar o
cliente.json não lê a senha, só pode tentar adivinhá-la, uma a uma.

Efeito: fecha o Bastião SÓ AGORA (igual ao Gerenciador de Tarefas); no próximo
logon ele volta. Usada, o site troca a senha daquela máquina quando o aviso de
uso chegar (vale uma vez).

O mesmo formato está em servidor/regras.py (impressao_da_senha_mestra).
"""

import hashlib
import hmac
import re

TAMANHO = 10
_PARECE = re.compile(r"\s*[A-Za-z0-9]{5}[\s-]?[A-Za-z0-9]{5}\s*")


def parece_senha_mestra(texto) -> bool:
    """No campo do PIN: 10 letras/números (com ou sem hífen) não é um PIN."""
    return isinstance(texto, str) and bool(_PARECE.fullmatch(texto))


def normalizar(texto) -> str:
    """Aceita minúsculas, espaço e hífen: "abcde fghjk" vale "ABCDEFGHJK"."""
    limpo = "".join(c for c in str(texto or "").upper() if c.isalnum())
    return limpo if len(limpo) == TAMANHO else ""


def impressao_valida(mestra) -> bool:
    if not isinstance(mestra, dict) or type(mestra.get("geracao")) is not int:
        return False
    partes = str(mestra.get("impressao", "")).split("$")
    return (len(partes) == 4 and partes[0] == "pbkdf2_sha256" and partes[1].isdigit()
            and 100_000 <= int(partes[1]) <= 2_000_000 and bool(re.fullmatch(r"[0-9a-f]{32}", partes[2]))
            and bool(re.fullmatch(r"[0-9a-f]{64}", partes[3])))


def conferir(texto, mestra) -> bool:
    """Lenta de propósito (~0,2 s): chame fora da thread da tela."""
    senha = normalizar(texto)
    if not senha or not impressao_valida(mestra):
        return False
    _, iteracoes, sal, esperado = mestra["impressao"].split("$")
    calculado = hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(sal), int(iteracoes)).hex()
    return hmac.compare_digest(calculado, esperado)
