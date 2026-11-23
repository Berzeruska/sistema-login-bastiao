"""Ponto de entrada do .exe (o PyInstaller precisa de um arquivo fora do pacote)."""

import os
import sys

try:
    from cliente.principal import main
    codigo = main()
except Exception:  # noqa: BLE001
    # Sem console, um erro não tratado abriria uma caixa de diálogo e o processo
    # ficaria parado nela: a vigia não perceberia a queda e não reabriria a tela.
    if getattr(sys, "frozen", False) and os.name == "nt":
        os._exit(1)
    raise
sys.exit(codigo)
