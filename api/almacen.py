"""Transacciones registradas por la API.

Ciclo de vida en disco (todo bajo COBRA_DATOS):

    POST /transacciones  ->  pendientes.dat          (se agrega un registro de 80 bytes)
    POST /batch/ejecutar ->  lotes/AAAAMMDD.dat      (la cola se mueve y se entrega al batch)
    batch terminado      ->  AAAAMMDD/aplicadas.dat  (APLICADA)
                             AAAAMMDD/rechazos.dat   (RECHAZADA, con su código)
    batch abortado       ->  el lote regresa a pendientes.dat

Los registros se escriben con el codec de cobra_data a partir de
TRANSACCION.cpy: el mismo layout que leen VALTRAN y PROCTRAN.
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from pathlib import Path

from cobra_data import codec
from cobra_data import copybook as cb

from api.cobol import candado_exclusivo
from api.config import Config
from api.schemas import TIPO_TRN_A_COBOL, TIPO_TRN_COBOL, EstadoTransaccion, TransaccionNueva


@lru_cache
def _layouts(copybooks: Path):
    return cb.cargar(copybooks / "TRANSACCION.cpy"), cb.cargar(copybooks / "RECHAZO.cpy")


def _candado_cola(cfg: Config) -> Path:
    return cfg.datos / ".pendientes.lock"


# ---------------------------------------------------------------------------
# Registro
# ---------------------------------------------------------------------------

def siguiente_id(cfg: Config, ahora: datetime) -> str:
    """'A' + AAMMDD + secuencia de 5 dígitos, persistente entre reinicios."""
    dia = ahora.strftime("%y%m%d")
    with candado_exclusivo(cfg.secuencia.with_suffix(".lock")):
        previo = cfg.secuencia.read_text().split() if cfg.secuencia.exists() else []
        n = int(previo[1]) + 1 if len(previo) == 2 and previo[0] == dia else 1
        if n > 99999:
            raise OverflowError(f"se agotaron los IDs de transacción del día {dia}")
        cfg.secuencia.write_text(f"{dia} {n}\n")
    return f"A{dia}{n:05d}"


def registrar(cfg: Config, trn: TransaccionNueva, ahora: datetime | None = None) -> dict:
    """Escribe la transacción en la cola y devuelve su representación API."""
    ahora = (ahora or datetime.now()).replace(microsecond=0)
    registro, _ = _layouts(cfg.copybooks)
    ident = siguiente_id(cfg, ahora)
    datos = codec.codificar(registro, {
        "TRN-ID": ident,
        "TRN-CUENTA": trn.cuenta,
        "TRN-TIPO": TIPO_TRN_A_COBOL[trn.tipo],
        "TRN-IMPORTE": trn.importe,
        "TRN-CTA-DESTINO": trn.cuenta_destino or "",
        "TRN-FECHA-HORA": ahora.strftime("%Y%m%d%H%M%S"),
    })
    with candado_exclusivo(_candado_cola(cfg)):
        with open(cfg.pendientes, "ab") as f:
            f.write(datos)
    return {
        "id": ident, "cuenta": trn.cuenta, "tipo": trn.tipo, "importe": trn.importe,
        "cuenta_destino": trn.cuenta_destino, "fecha_hora": ahora,
        "estado": EstadoTransaccion.PENDIENTE,
    }


# ---------------------------------------------------------------------------
# Lotes
# ---------------------------------------------------------------------------

def tomar_lote(cfg: Config, fecha: str) -> Path:
    """Mueve la cola a lotes/<fecha>.dat. Lo que llegue después va a una cola nueva."""
    cfg.lotes.mkdir(parents=True, exist_ok=True)
    lote = cfg.lotes / f"{fecha}.dat"
    with candado_exclusivo(_candado_cola(cfg)):
        pendientes = cfg.pendientes.read_bytes() if cfg.pendientes.exists() else b""
        with open(lote, "ab") as f:
            f.write(pendientes)
        cfg.pendientes.unlink(missing_ok=True)
    return lote


def devolver_lote(cfg: Config, lote: Path) -> None:
    """Si el batch no se completó, el lote vuelve al frente de la cola."""
    with candado_exclusivo(_candado_cola(cfg)):
        nuevas = cfg.pendientes.read_bytes() if cfg.pendientes.exists() else b""
        cfg.pendientes.write_bytes(lote.read_bytes() + nuevas)
        lote.unlink()


def archivar_lote(cfg: Config, lote: Path, fecha: str) -> None:
    """Batch completado: el lote queda en la carpeta del día, como auditoría."""
    lote.replace(cfg.datos / fecha / "lote_api.dat")


def contar_aplicadas(cfg: Config, fecha: str) -> int:
    """Movimientos aplicados del día, sin contar los abonos de interés (tipo I)."""
    registro, _ = _layouts(cfg.copybooks)
    pos = registro.campo("TRN-TIPO").offset
    return sum(1 for r in _registros(cfg.datos / fecha / "aplicadas.dat", registro.longitud)
               if r[pos : pos + 1] != b"I")


def contar_rechazos(cfg: Config, fecha: str) -> int:
    _, rechazo = _layouts(cfg.copybooks)
    return sum(1 for _ in _registros(cfg.datos / fecha / "rechazos.dat", rechazo.longitud))


# ---------------------------------------------------------------------------
# Búsqueda
# ---------------------------------------------------------------------------

def _registros(ruta: Path, longitud: int):
    if ruta.exists():
        datos = ruta.read_bytes()
        for i in range(0, len(datos) - longitud + 1, longitud):
            yield datos[i : i + longitud]


def _a_api(registro, datos80: bytes) -> dict:
    t = codec.decodificar(registro, datos80)
    return {
        "id": t["TRN-ID"],
        "cuenta": t["TRN-CUENTA"],
        "tipo": TIPO_TRN_COBOL[t["TRN-TIPO"]],
        "importe": t["TRN-IMPORTE"],
        "cuenta_destino": t["TRN-CTA-DESTINO"] or None,
        "fecha_hora": datetime.strptime(str(t["TRN-FECHA-HORA"]), "%Y%m%d%H%M%S"),
    }


def buscar(cfg: Config, ident: str) -> dict | None:
    """Estado de una transacción de la API, buscando de lo más reciente a lo más viejo."""
    registro, rechazo = _layouts(cfg.copybooks)
    clave = ident.encode()

    pendientes = [cfg.pendientes] + sorted(cfg.lotes.glob("*.dat")) if cfg.lotes.exists() else [cfg.pendientes]
    for ruta in pendientes:
        for r in _registros(ruta, registro.longitud):
            if r[:12] == clave:
                return {**_a_api(registro, r), "estado": EstadoTransaccion.PENDIENTE}

    dias = sorted((d for d in cfg.datos.iterdir() if d.is_dir() and d.name.isdigit()), reverse=True) \
        if cfg.datos.exists() else []
    for dia in dias:
        for r in _registros(dia / "rechazos.dat", rechazo.longitud):
            if r[:12] == clave:
                rch = codec.decodificar(rechazo, r)
                return {**_a_api(registro, r[:80]), "estado": EstadoTransaccion.RECHAZADA,
                        "fecha_proceso": dia.name, "codigo_rechazo": rch["RCH-CODIGO"],
                        "motivo_rechazo": rch["RCH-DESCRIPCION"]}
        for r in _registros(dia / "aplicadas.dat", registro.longitud):
            if r[:12] == clave:
                return {**_a_api(registro, r), "estado": EstadoTransaccion.APLICADA,
                        "fecha_proceso": dia.name}
    return None
