"""Versão curta do teste de carga: 30 notebooks, sinais a cada 2 s (em vez de 60).

O intervalo curto deixa a carga MAIS pesada que a real, e o teste termina em
segundos. Para a simulação com 60 s: python -m tests.carga
"""

from tests import carga


def test_30_notebooks_ao_mesmo_tempo(capsys):
    resultado = carga.executar(notebooks=30, rodadas=3, intervalo=2.0, espalhar=0.5)
    with capsys.disabled():
        print("\n[carga]", resultado["resumo"])

    assert resultado["erros"] == []  # nenhum "database is locked", nenhum 500
    assert resultado["problemas_na_cadeia"] == []
    assert resultado["sessoes_encerradas_normalmente"] == 30
    assert resultado["resumo"]["login"]["pedidos"] == 30
    assert resultado["resumo"]["sinal"]["pedidos"] == 90
    # Folgas generosas (máquina de teste pode estar ocupada); os números reais
    # vão no resumo do módulo.
    assert resultado["resumo"]["login"]["pior_ms"] < 5000
    assert resultado["resumo"]["sinal"]["pior_ms"] < 1000
