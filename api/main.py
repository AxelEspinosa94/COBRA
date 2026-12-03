"""API de COBRA: contrato declarado (M4, ticket 1).

Los endpoints existen con sus modelos y errores documentados, de modo que
/docs y /openapi.json muestran el contrato completo. La lógica se implementa
en el ticket "Servicio FastAPI que invoca los programas COBOL"; mientras
tanto cada endpoint responde 501 NO_IMPLEMENTADO.

    uvicorn api.main:app --reload     ->  http://localhost:8000/docs
"""

from __future__ import annotations

from fastapi import FastAPI, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse

from api.schemas import (
    HTTP_POR_ERROR,
    CodigoError,
    Cuenta,
    EjecutarBatch,
    Error,
    ResultadoBatch,
    Salud,
    Transaccion,
    TransaccionNueva,
)

app = FastAPI(
    title="COBRA API",
    version="0.1.0",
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
async def _manejar_error_api(_: Request, exc: ErrorAPI):
    return _respuesta_error(exc.codigo, exc.mensaje, exc.detalle)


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


def _pendiente(endpoint: str):
    raise ErrorAPI(CodigoError.NO_IMPLEMENTADO, f"{endpoint}: contrato definido, implementación pendiente")


NUMERO = Path(pattern=r"^\d{10}$", description="Número de cuenta de 10 dígitos", examples=["0000012345"])


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/cuentas/{numero}", response_model=Cuenta, tags=["cuentas"],
         summary="Consulta de saldo y estatus",
         responses=_errores(CodigoError.VALIDACION, CodigoError.CUENTA_NO_ENCONTRADA,
                            CodigoError.ERROR_COBOL, CodigoError.TIMEOUT_COBOL,
                            CodigoError.SERVICIO_NO_DISPONIBLE))
def consultar_cuenta(numero: str = NUMERO):
    """Lee la cuenta del maestro mediante el subprograma COBOL CONSCTA.
    Refleja el estado al cierre del último batch."""
    _pendiente("GET /cuentas/{numero}")


@app.post("/transacciones", response_model=Transaccion, status_code=202, tags=["transacciones"],
          summary="Registra una transacción para el próximo batch",
          responses=_errores(CodigoError.VALIDACION, CodigoError.SERVICIO_NO_DISPONIBLE))
def registrar_transaccion(transaccion: TransaccionNueva):
    """**202 Accepted**: la transacción queda PENDIENTE. Se valida y aplica en
    el próximo batch; su resultado se consulta con GET /transacciones/{id}."""
    _pendiente("POST /transacciones")


@app.get("/transacciones/{id}", response_model=Transaccion, tags=["transacciones"],
         summary="Estado de una transacción (PENDIENTE, APLICADA o RECHAZADA)",
         responses=_errores(CodigoError.TRANSACCION_NO_ENCONTRADA))
def consultar_transaccion(id: str = Path(pattern=r"^[A-Z0-9]{12}$", examples=["A26110700001"])):
    _pendiente("GET /transacciones/{id}")


@app.post("/batch/ejecutar", response_model=ResultadoBatch, tags=["batch"],
          summary="Ejecuta el batch diario (síncrono)",
          responses=_errores(CodigoError.VALIDACION, CodigoError.BATCH_EN_EJECUCION,
                             CodigoError.FECHA_YA_PROCESADA, CodigoError.BATCH_ABORTADO,
                             CodigoError.TIMEOUT_COBOL, CodigoError.SERVICIO_NO_DISPONIBLE))
def ejecutar_batch(solicitud: EjecutarBatch | None = None):
    """Corre VALTRAN → PROCTRAN → INTERES → REPCIERRE con las transacciones
    pendientes. RC 0 → COMPLETADO, RC 4 → COMPLETADO_CON_AVISOS. Si un paso
    falla el maestro se restaura y se responde 500 BATCH_ABORTADO."""
    _pendiente("POST /batch/ejecutar")


@app.get("/batch/ultimo-reporte", response_class=PlainTextResponse, tags=["batch"],
         summary="Reporte de cierre (texto de 132 columnas)",
         responses={200: {"content": {"text/plain": {}}, "description": "Reporte de cierre"},
                    **_errores(CodigoError.VALIDACION, CodigoError.REPORTE_NO_ENCONTRADO)})
def ultimo_reporte(fecha: str | None = Query(default=None, pattern=r"^\d{8}$",
                                             description="AAAAMMDD; default: la última fecha procesada")):
    _pendiente("GET /batch/ultimo-reporte")


@app.get("/health", response_model=Salud, tags=["salud"], summary="Estado del servicio",
         responses=_errores(CodigoError.SERVICIO_NO_DISPONIBLE))
def salud():
    _pendiente("GET /health")
