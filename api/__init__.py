"""Capa API de COBRA.

Reutiliza scripts/cobra_data (parser de copybooks y codec), para que el
formato de los registros salga siempre de los mismos copybooks que usa COBOL.
"""

import sys
from pathlib import Path

_SCRIPTS = str(Path(__file__).resolve().parent.parent / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
