"""Configuración del servicio, leída de variables de entorno.

    COBRA_RAIZ               raíz del repo              (default: carpeta padre de api/)
    COBRA_BIN                ejecutables COBOL          (default: $COBRA_RAIZ/bin)
    COBRA_DATOS              maestro y salidas del día  (default: $COBRA_RAIZ/data/salida)
    COBRA_TIMEOUT_CONSULTA   segundos para CONSCTA      (default: 5)
    COBRA_TIMEOUT_BATCH      segundos para el batch     (default: 600)

Se lee en cada petición (es barato), así las pruebas pueden cambiarla con
monkeypatch sin reiniciar la app.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

RAIZ_REPO = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    raiz: Path
    bin: Path
    datos: Path
    timeout_consulta: float
    timeout_batch: float

    @property
    def maestro(self) -> Path:
        return self.datos / "maestro.idx"

    @property
    def pendientes(self) -> Path:
        """Cola de transacciones registradas por la API (registros de 80 bytes)."""
        return self.datos / "pendientes.dat"

    @property
    def lotes(self) -> Path:
        """Lotes entregados al batch: lotes/AAAAMMDD.dat."""
        return self.datos / "lotes"

    @property
    def candado_batch(self) -> Path:
        """El candado que toma batch_diario.sh (flock)."""
        return self.datos / ".batch.lock"

    @property
    def candado_api(self) -> Path:
        """Candado propio de la API para POST /batch/ejecutar."""
        return self.datos / ".api-batch.lock"

    @property
    def secuencia(self) -> Path:
        """Contador de IDs de transacción por día."""
        return self.datos / ".secuencia-api"

    @property
    def script_batch(self) -> Path:
        return self.raiz / "scripts" / "batch_diario.sh"

    @property
    def copybooks(self) -> Path:
        return self.raiz / "copybooks"


def cargar_config() -> Config:
    raiz = Path(os.environ.get("COBRA_RAIZ", RAIZ_REPO))
    return Config(
        raiz=raiz,
        bin=Path(os.environ.get("COBRA_BIN", raiz / "bin")),
        datos=Path(os.environ.get("COBRA_DATOS", raiz / "data" / "salida")),
        timeout_consulta=float(os.environ.get("COBRA_TIMEOUT_CONSULTA", 5)),
        timeout_batch=float(os.environ.get("COBRA_TIMEOUT_BATCH", 600)),
    )
