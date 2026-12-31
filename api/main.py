"""API de COBRA: servicio que invoca los programas COBOL.

    uvicorn api.main:app --reload     ->  http://localhost:8000/docs

Configuración por variables de entorno: ver api/config.py.
Contrato: docs/api.md.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

from fastapi import Depends, FastAPI, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse

from api import almacen, cobol, logs
from api.config import Config, cargar_config
from api.schemas import (
    ESTATUS_COBOL,
    HTTP_POR_ERROR,
    TIPO_CUENTA_COBOL,
    CodigoError,
    Cuenta,
    EjecutarBatch,
    EstadoBatch,
    Error,
    PasoBatch,
    ResultadoBatch,
    Salud,
    Transaccion,
    TransaccionNueva,
)

log = logs.configurar()
PROGRAMAS = ("VALTRAN", "PROCTRAN", "INTERES", "REPCIERRE", "CONSCTA")

app = FastAPI(
    title="COBRA API",
    version="0.2.0",
    summary="REST layer over a COBOL banking batch core",
    description=(
        "La API valida la **forma** de los datos; las **reglas de negocio** "
        "(cuenta existe y está activa, saldo suficiente, destino válido) las "
        "aplica el núcleo COBOL en el batch diario. Una transacción aceptada "
        "(202) puede terminar RECHAZADA con un código R01–R07.\n\n"
        "Importes y tasas viajan como **string** (`\"1500.50\"`), nunca como float."
    ),
)


# ---------------------------------------------------------------------------
# Errores: un solo formato para todo 4xx/5xx
# ---------------------------------------------------------------------------

class ErrorAPI(Exception):
    def __init__(self, codigo: CodigoError, mensaje: str, detalle=None):
        self.codigo, self.mensaje, self.detalle = codigo, mensaje, detalle


def _respuesta_error(codigo: CodigoError, mensaje: str, detalle=None) -> JSONResponse:
    cuerpo = Error(codigo=codigo, mensaje=mensaje, detalle=detalle)
    return JSONResponse(status_code=HTTP_POR_ERROR[codigo], content=cuerpo.model_dump(mode="json"))


@app.exception_handler(ErrorAPI)
async def _manejar_error_api(request: Request, exc: ErrorAPI):
    log.warning("error_api", extra={"datos": {
        "ruta": request.url.path, "codigo": exc.codigo.value, "mensaje": exc.mensaje}})
    return _respuesta_error(exc.codigo, exc.mensaje, exc.detalle)


@app.exception_handler(cobol.TimeoutCobol)
async def _manejar_timeout(_: Request, exc: cobol.TimeoutCobol):
    return _respuesta_error(CodigoError.TIMEOUT_COBOL, str(exc), {"programa": exc.programa})


@app.exception_handler(RequestValidationError)
async def _manejar_validacion(_: Request, exc: RequestValidationError):
    campos = []
    for e in exc.errors():
        ruta = [str(p) for p in e["loc"] if p not in ("body", "path", "query")]
        campos.append({
            "campo": ".".join(ruta) or "(solicitud)",
            "error": e["msg"].removeprefix("Value error, "),
        })
    return _respuesta_error(CodigoError.VALIDACION, "La solicitud no tiene el formato esperado", campos)


def _errores(*codigos: CodigoError) -> dict:
    """Documenta en OpenAPI las respuestas de error de un endpoint."""
    respuestas: dict = {}
    for c in codigos:
        estatus = HTTP_POR_ERROR[c]
        previo = respuestas.get(estatus, {}).get("description")
        respuestas[estatus] = {
            "model": Error,
            "description": f"{previo}, {c.value}" if previo else c.value,
        }
    return respuestas


NUMERO = Path(pattern=r"^\d{10}$", description="Número de cuenta de 10 dígitos", examples=["0000012345"])


# ---------------------------------------------------------------------------
# Disponibilidad
# ---------------------------------------------------------------------------

def _faltantes(cfg: Config, programas=PROGRAMAS) -> list[str]:
    faltan = [str(cfg.bin / p) for p in programas if not (cfg.bin / p).is_file()]
    if "INTERES" in programas and not (cfg.bin / "CALCINT.so").is_file():
        faltan.append(str(cfg.bin / "CALCINT.so"))
    if not cfg.maestro.is_file():
        faltan.append(str(cfg.maestro))
    return faltan


def _exigir_disponible(cfg: Config, programas=PROGRAMAS) -> None:
    faltan = _faltantes(cfg, programas)
    if faltan:
        raise ErrorAPI(CodigoError.SERVICIO_NO_DISPONIBLE,
                       "Faltan archivos del núcleo COBOL (¿corriste make y make maestro?)",
                       {"faltan": faltan})


def _ultima_fecha(cfg: Config) -> str | None:
    if not cfg.datos.exists():
        return None
    hechas = sorted(d.name for d in cfg.datos.iterdir()
                    if d.is_dir() and d.name.isdigit() and (d / ".completado").exists())
    return hechas[-1] if hechas else None


# ---------------------------------------------------------------------------
# Cuentas
# ---------------------------------------------------------------------------

@app.get("/cuentas/{numero}", response_model=Cuenta, tags=["cuentas"],
         summary="Consulta de saldo y estatus",
         responses=_errores(CodigoError.VALIDACION, CodigoError.CUENTA_NO_ENCONTRADA,
                            CodigoError.ERROR_COBOL, CodigoError.TIMEOUT_COBOL,
                            CodigoError.SERVICIO_NO_DISPONIBLE))
def consultar_cuenta(numero: str = NUMERO, cfg: Config = Depends(cargar_config)):
    """Lee la cuenta del maestro mediante el programa COBOL CONSCTA.
    Refleja el estado al cierre del último batch: si hay un batch corriendo,
    se consulta el respaldo tomado al inicio de ese batch."""
    _exigir_disponible(cfg, ("CONSCTA",))
    try:
        datos = cobol.consultar_cuenta(cfg, numero)
    except cobol.ErrorConsulta as e:
        raise ErrorAPI(CodigoError.ERROR_COBOL, "CONSCTA terminó con error",
                       {"rc": e.rc, "stderr": e.stderr.strip()}) from None
    if datos is None:
        raise ErrorAPI(CodigoError.CUENTA_NO_ENCONTRADA, f"No existe la cuenta {numero}")
    return Cuenta(**{**datos, "tipo": TIPO_CUENTA_COBOL[datos["tipo"]],
                     "estatus": ESTATUS_COBOL[datos["estatus"]]})


# ---------------------------------------------------------------------------
# Transacciones
# ---------------------------------------------------------------------------

@app.post("/transacciones", response_model=Transaccion, status_code=202, tags=["transacciones"],
          summary="Registra una transacción para el próximo batch",
          responses=_errores(CodigoError.VALIDACION, CodigoError.SERVICIO_NO_DISPONIBLE))
def registrar_transaccion(transaccion: TransaccionNueva, cfg: Config = Depends(cargar_config)):
    """**202 Accepted**: la transacción queda PENDIENTE. Se valida y aplica en
    el próximo batch; su resultado se consulta con GET /transacciones/{id}."""
    try:
        cfg.datos.mkdir(parents=True, exist_ok=True)
        resultado = almacen.registrar(cfg, transaccion)
    except (OSError, OverflowError) as e:
        raise ErrorAPI(CodigoError.SERVICIO_NO_DISPONIBLE, f"No se pudo registrar: {e}") from None
    log.info("transaccion_registrada", extra={"datos": {
        "id": resultado["id"], "cuenta": transaccion.cuenta, "tipo": transaccion.tipo.value}})
    return Transaccion(**resultado)


@app.get("/transacciones/{id}", response_model=Transaccion, tags=["transacciones"],
         summary="Estado de una transacción (PENDIENTE, APLICADA o RECHAZADA)",
         responses=_errores(CodigoError.VALIDACION, CodigoError.TRANSACCION_NO_ENCONTRADA))
def consultar_transaccion(id: str = Path(pattern=r"^[A-Z0-9]{12}$", examples=["A26110700001"]),
                          cfg: Config = Depends(cargar_config)):
    datos = almacen.buscar(cfg, id)
    if datos is None:
        raise ErrorAPI(CodigoError.TRANSACCION_NO_ENCONTRADA, f"No existe la transacción {id}")
    return Transaccion(**datos)


# ---------------------------------------------------------------------------
# Batch
# ---------------------------------------------------------------------------

_PASO = re.compile(r"----- (\w+): fin  RC=(\d+)  \((\d+) s\)")
_FALLA = re.compile(r"ERROR: (\w+) terminó con RC=(\d+)")


def _pasos(log_batch: str) -> list[PasoBatch]:
    return [PasoBatch(programa=p, rc=int(rc), duracion_s=float(s)) for p, rc, s in _PASO.findall(log_batch)]


@app.post("/batch/ejecutar", response_model=ResultadoBatch, tags=["batch"],
          summary="Ejecuta el batch diario (síncrono)",
          responses=_errores(CodigoError.VALIDACION, CodigoError.BATCH_EN_EJECUCION,
                             CodigoError.FECHA_YA_PROCESADA, CodigoError.BATCH_ABORTADO,
                             CodigoError.TIMEOUT_COBOL, CodigoError.SERVICIO_NO_DISPONIBLE))
def ejecutar_batch(solicitud: EjecutarBatch | None = None, cfg: Config = Depends(cargar_config)):
    """Corre VALTRAN → PROCTRAN → INTERES → REPCIERRE con las transacciones
    pendientes. RC 0 → COMPLETADO, RC 4 → COMPLETADO_CON_AVISOS. Si un paso
    falla el maestro se restaura, las transacciones vuelven a pendientes y se
    responde 500 BATCH_ABORTADO."""
    fecha = (solicitud.fecha if solicitud and solicitud.fecha else cobol.hoy().strftime("%Y%m%d"))
    try:
        datetime.strptime(fecha, "%Y%m%d")
    except ValueError:
        raise ErrorAPI(CodigoError.VALIDACION, "La solicitud no tiene el formato esperado",
                       [{"campo": "fecha", "error": f"'{fecha}' no es una fecha válida"}]) from None
    _exigir_disponible(cfg, PROGRAMAS[:4])

    try:
        with cobol.candado_exclusivo(cfg.candado_api, bloqueante=False):
            return _correr_batch(cfg, fecha)
    except BlockingIOError:
        raise ErrorAPI(CodigoError.BATCH_EN_EJECUCION, "Ya hay un batch en ejecución") from None


def _correr_batch(cfg: Config, fecha: str) -> ResultadoBatch:
    if (cfg.datos / fecha / ".completado").exists():
        raise ErrorAPI(CodigoError.FECHA_YA_PROCESADA, f"La fecha {fecha} ya fue procesada",
                       {"fecha": fecha})
    if cobol.candado_tomado(cfg.candado_batch):      # p. ej. lanzado desde la terminal
        raise ErrorAPI(CodigoError.BATCH_EN_EJECUCION, "Ya hay un batch en ejecución")

    lote = almacen.tomar_lote(cfg, fecha)
    cmd = ["bash", str(cfg.script_batch), "-f", fecha, "-t", str(lote),
           "-d", str(cfg.datos), "-b", str(cfg.bin)]
    try:
        r = cobol.invocar_grupo("batch_diario", cmd, timeout=cfg.timeout_batch, env={})
    except cobol.TimeoutCobol:
        # El grupo se mató a la mitad: el siguiente batch detecta la corrida
        # incompleta y restaura el maestro desde el respaldo del día.
        almacen.devolver_lote(cfg, lote)
        raise

    log_dia = cfg.datos / fecha / "batch.log"
    texto_log = log_dia.read_text() if log_dia.exists() else r.stdout

    if r.rc > 4:
        almacen.devolver_lote(cfg, lote)
        if r.rc == 8:   # carrera: otro batch tomó el candado entre la revisión y el lanzamiento
            raise ErrorAPI(CodigoError.BATCH_EN_EJECUCION, "Ya hay un batch en ejecución")
        falla = _FALLA.search(texto_log)
        raise ErrorAPI(CodigoError.BATCH_ABORTADO,
                       "El batch se detuvo; el maestro se restauró desde el respaldo",
                       {"rc": r.rc, "paso": falla.group(1) if falla else None,
                        "pasos": [p.model_dump() for p in _pasos(texto_log)],
                        "salida": r.stdout.strip().splitlines()[-5:]})

    almacen.archivar_lote(cfg, lote, fecha)
    return ResultadoBatch(
        fecha=fecha, rc=r.rc,
        estado=EstadoBatch.COMPLETADO if r.rc == 0 else EstadoBatch.COMPLETADO_CON_AVISOS,
        pasos=_pasos(texto_log),
        transacciones_aplicadas=almacen.contar_aplicadas(cfg, fecha),
        transacciones_rechazadas=almacen.contar_rechazos(cfg, fecha),
        reporte=f"/batch/ultimo-reporte?fecha={fecha}",
    )


@app.get("/batch/ultimo-reporte", response_class=PlainTextResponse, tags=["batch"],
         summary="Reporte de cierre (texto de 132 columnas)",
         responses={200: {"content": {"text/plain": {}}, "description": "Reporte de cierre"},
                    **_errores(CodigoError.VALIDACION, CodigoError.REPORTE_NO_ENCONTRADO)})
def ultimo_reporte(fecha: str | None = Query(default=None, pattern=r"^\d{8}$",
                                             description="AAAAMMDD; default: la última fecha procesada"),
                   cfg: Config = Depends(cargar_config)):
    fecha = fecha or _ultima_fecha(cfg)
    reporte = cfg.datos / fecha / "cierre.txt" if fecha else None
    if reporte is None or not reporte.is_file() or not (cfg.datos / fecha / ".completado").exists():
        raise ErrorAPI(CodigoError.REPORTE_NO_ENCONTRADO,
                       f"No hay reporte para {fecha}" if fecha else "Todavía no se ha procesado ningún batch")
    return PlainTextResponse(reporte.read_text(), media_type="text/plain; charset=utf-8")


# ---------------------------------------------------------------------------
# Salud
# ---------------------------------------------------------------------------

@app.get("/health", response_model=Salud, tags=["salud"], summary="Estado del servicio",
         responses=_errores(CodigoError.SERVICIO_NO_DISPONIBLE))
def salud(cfg: Config = Depends(cargar_config)):
    estado = Salud(
        estado="ok",
        cobol=cobol.version_cobc(),
        maestro_disponible=cfg.maestro.is_file(),
        batch_en_ejecucion=cobol.batch_en_ejecucion(cfg),
        ultima_fecha_procesada=_ultima_fecha(cfg),
    )
    faltan = _faltantes(cfg)
    if faltan:
        raise ErrorAPI(CodigoError.SERVICIO_NO_DISPONIBLE, "Faltan archivos del núcleo COBOL",
                       {**estado.model_copy(update={"estado": "degradado"}).model_dump(mode="json"),
                        "faltan": faltan})
    return estado
