"""Hash de PIN, senhas e tokens.

Senhas (professor e adm): PBKDF2-SHA256 com sal, 600 mil iterações.
Formato: "pbkdf2_sha256$<iteracoes>$<sal hex>$<hash hex>".

PIN: primeiro HMAC-SHA256 com o pepper (segredo guardado fora do banco),
depois PBKDF2. Formato: "hmac_pbkdf2_sha256$<iteracoes>$<sal hex>$<hash hex>".
Um PIN tem só 10 mil combinações; sem o pepper, quem roubasse o banco testaria
todas em minutos. Com o pepper, o banco sozinho não basta.

Tokens de máquina são aleatórios e longos (256 bits); por isso basta um
SHA-256 simples para guardá-los — não há o que adivinhar por força bruta.
"""

import hashlib
import hmac
import secrets

# Valor recomendado pela OWASP para PBKDF2-SHA256. Os testes reduzem isso.
ITERACOES = 600_000


def _derivar(segredo: bytes, sal: bytes, iteracoes: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", segredo, sal, iteracoes)


def _conferir(formato_esperado: str, segredo: bytes, guardado: str | None) -> bool:
    if not guardado:
        return False
    try:
        formato, iteracoes, sal_hex, hash_hex = guardado.split("$")
        if formato != formato_esperado:
            return False
        derivado = _derivar(segredo, bytes.fromhex(sal_hex), int(iteracoes))
    except ValueError:
        return False
    return hmac.compare_digest(derivado.hex(), hash_hex)


# ------------------------------------------------------------------- senhas

def gerar_hash(senha: str) -> str:
    sal = secrets.token_bytes(16)
    return f"pbkdf2_sha256${ITERACOES}${sal.hex()}${_derivar(senha.encode('utf-8'), sal, ITERACOES).hex()}"


def conferir_hash(senha: str, guardado: str | None) -> bool:
    return _conferir("pbkdf2_sha256", senha.encode("utf-8"), guardado)


def gastar_tempo_como_conferencia(senha: str) -> None:
    """Conferência falsa quando o usuário não existe, para o tempo de resposta
    não revelar quais usuários existem."""
    _derivar(senha.encode("utf-8"), b"\0" * 16, ITERACOES)


# ---------------------------------------------------------------------- PIN

def _com_pepper(pin: str, pepper: bytes) -> bytes:
    return hmac.new(pepper, pin.encode("utf-8"), hashlib.sha256).digest()


def gerar_hash_pin(pin: str, pepper: bytes, iteracoes: int) -> str:
    sal = secrets.token_bytes(16)
    derivado = _derivar(_com_pepper(pin, pepper), sal, iteracoes)
    return f"hmac_pbkdf2_sha256${iteracoes}${sal.hex()}${derivado.hex()}"


def conferir_hash_pin(pin: str, pepper: bytes, guardado: str | None) -> bool:
    return _conferir("hmac_pbkdf2_sha256", _com_pepper(pin, pepper), guardado)


# ------------------------------------------------------------------- tokens

def gerar_token() -> str:
    # Nunca começa com "-": "--token -abc" seria lido como opção pelo argparse
    # (o comando `configurar` do cliente), e 1 token em 64 falharia ao colar.
    while True:
        token = secrets.token_urlsafe(32)
        if not token.startswith("-"):
            return token


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
