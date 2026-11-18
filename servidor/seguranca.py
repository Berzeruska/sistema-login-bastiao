"""Hash de PIN, senhas e tokens.

PIN e senhas: PBKDF2-SHA256 com sal aleatório. O formato guardado é
"pbkdf2_sha256$<iteracoes>$<sal hex>$<hash hex>", para que o número de
iterações possa subir no futuro sem invalidar os hashes antigos.

Tokens de máquina são aleatórios e longos (256 bits); por isso basta um
SHA-256 simples para guardá-los — não há o que adivinhar por força bruta.
"""

import hashlib
import hmac
import secrets

# Valor recomendado pela OWASP para PBKDF2-SHA256. Os testes reduzem isso
# para rodar rápido; em produção fica este.
ITERACOES = 600_000


def gerar_hash(segredo: str) -> str:
    sal = secrets.token_bytes(16)
    derivado = hashlib.pbkdf2_hmac("sha256", segredo.encode("utf-8"), sal, ITERACOES)
    return f"pbkdf2_sha256${ITERACOES}${sal.hex()}${derivado.hex()}"


def conferir_hash(segredo: str, guardado: str | None) -> bool:
    if not guardado:
        return False
    try:
        algoritmo, iteracoes, sal_hex, hash_hex = guardado.split("$")
    except ValueError:
        return False
    if algoritmo != "pbkdf2_sha256":
        return False
    derivado = hashlib.pbkdf2_hmac(
        "sha256", segredo.encode("utf-8"), bytes.fromhex(sal_hex), int(iteracoes)
    )
    return hmac.compare_digest(derivado.hex(), hash_hex)


_hash_ficticio = None


def gastar_tempo_como_conferencia(segredo: str) -> None:
    """Faz uma conferência falsa quando o usuário não existe.

    Assim a resposta demora o mesmo tanto e não revela, pelo tempo, quais
    usuários existem.
    """
    global _hash_ficticio
    if _hash_ficticio is None:
        _hash_ficticio = gerar_hash(secrets.token_hex(8))
    conferir_hash(segredo, _hash_ficticio)


def gerar_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
