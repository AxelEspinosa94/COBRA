"""Contrato de la API de COBRA: esquemas de request y response.

Principio de diseño
-------------------
La API valida la FORMA de los datos (tipos, formatos, rangos que caben en
los copybooks). Las REGLAS DE NEGOCIO (cuenta existe, está activa, hay saldo,
destino válido) se quedan en el núcleo COBOL (VALTRAN / PROCTRAN), que es la
única fuente de verdad. Así la API no duplica reglas que podrían divergir.

Convenciones
------------
- Importes y tasas son Decimal y viajan en JSON como STRING ("1500.50"),
  nunca como float, para no perder centavos.
- Los códigos de una letra de COBOL se exponen como palabras
  (A -> "AHORRO"); los mapas de conversión están al final de este módulo.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

# ---------------------------------------------------------------------------
# Tipos base (límites tomados de los copybooks)
# ---------------------------------------------------------------------------

NumeroCuenta = Annotated[
    str,
    Field(pattern=r"^\d{10}$", description="Número de cuenta: 10 dígitos (CTA-NUMERO PIC X(10))",
          examples=["0000012345"]),
]

# CTA-SALDO / TRN-IMPORTE: PIC S9(11)V99 -> hasta 99,999,999,999.99
Importe = Annotated[
    Decimal,
    Field(gt=0, max_digits=13, decimal_places=2,
          description="Importe positivo con hasta 2 decimales y 11 enteros",
          examples=["1500.50"]),
]
Saldo = Annotated[
    Decimal,
    Field(max_digits=13, decimal_places=2, description="Saldo con 2 decimales", examples=["10002.36"]),
]
# CTA-TASA-ANUAL: PIC 9V9(4) -> 0.0000 a 9.9999
Tasa = Annotated[
    Decimal,
    Field(ge=0, max_digits=5, decimal_places=4,
          description="Tasa anual en decimal: 0.0850 = 8.5 %", examples=["0.0850"]),
]
FechaProceso = Annotated[
    str,
    Field(pattern=r"^\d{8}$", description="Fecha de proceso AAAAMMDD", examples=["20261107"]),
]


class Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=False)


# ---------------------------------------------------------------------------
# Enumeraciones
# ---------------------------------------------------------------------------

class TipoCuenta(str, Enum):
    AHORRO = "AHORRO"
    CHEQUES = "CHEQUES"


class EstatusCuenta(str, Enum):
    ACTIVA = "ACTIVA"
    BLOQUEADA = "BLOQUEADA"
    CERRADA = "CERRADA"


class TipoTransaccion(str, Enum):
    """Tipos que un cliente puede enviar. INTERES lo genera solo el batch."""
    DEPOSITO = "DEPOSITO"
    RETIRO = "RETIRO"
    TRANSFERENCIA = "TRANSFERENCIA"
    COMISION = "COMISION"


class EstadoTransaccion(str, Enum):
    PENDIENTE = "PENDIENTE"      # registrada, espera el próximo batch
    APLICADA = "APLICADA"        # PROCTRAN la aplicó al maestro
    RECHAZADA = "RECHAZADA"      # VALTRAN o PROCTRAN la rechazó (ver codigo_rechazo)


class EstadoBatch(str, Enum):
    COMPLETADO = "COMPLETADO"                  # RC 0
    COMPLETADO_CON_AVISOS = "COMPLETADO_CON_AVISOS"  # RC 4 (p. ej. hubo rechazos)


# ---------------------------------------------------------------------------
# Cuentas
# ---------------------------------------------------------------------------

class Cuenta(Modelo):
    """GET /cuentas/{numero} -> 200"""
    numero: NumeroCuenta
    titular: str = Field(max_length=50, examples=["MARIA HERNANDEZ LOPEZ"])
    tipo: TipoCuenta
    saldo: Saldo
    tasa_anual: Tasa
    estatus: EstatusCuenta
    fecha_actualizacion: date = Field(description="Último movimiento aplicado (CTA-FECHA-ACT)")


# ---------------------------------------------------------------------------
# Transacciones
# ---------------------------------------------------------------------------

class TransaccionNueva(Modelo):
    """POST /transacciones (request)"""
    cuenta: NumeroCuenta
    tipo: TipoTransaccion
    importe: Importe
    cuenta_destino: NumeroCuenta | None = Field(
        default=None, description="Obligatoria en TRANSFERENCIA; prohibida en los demás tipos")

    @model_validator(mode="after")
    def _destino_segun_tipo(self):
        if self.tipo is TipoTransaccion.TRANSFERENCIA and self.cuenta_destino is None:
            raise ValueError("cuenta_destino es obligatoria en una TRANSFERENCIA")
        if self.tipo is not TipoTransaccion.TRANSFERENCIA and self.cuenta_destino is not None:
            raise ValueError(f"cuenta_destino no aplica a un {self.tipo.value}")
        # Que destino != origen es regla de negocio (R06): la valida VALTRAN.
        return self

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [
            {"cuenta": "0000012345", "tipo": "DEPOSITO", "importe": "1500.50"},
            {"cuenta": "0000012345", "tipo": "TRANSFERENCIA", "importe": "250.00",
             "cuenta_destino": "0000067890"},
        ]},
    )


class Transaccion(Modelo):
    """POST /transacciones -> 202  y  GET /transacciones/{id} -> 200"""
    id: str = Field(pattern=r"^[A-Z0-9]{12}$", examples=["A26110700001"],
                    description="TRN-ID: 'A' + AAMMDD + secuencia de 5 dígitos")
    cuenta: NumeroCuenta
    tipo: TipoTransaccion
    importe: Importe
    cuenta_destino: NumeroCuenta | None = None
    fecha_hora: datetime = Field(description="Momento en que la API la registró")
    estado: EstadoTransaccion
    fecha_proceso: FechaProceso | None = Field(
        default=None, description="Batch que la procesó (null mientras está PENDIENTE)")
    codigo_rechazo: str | None = Field(
        default=None, pattern=r"^R0[1-7]$", description="R01..R07 si fue RECHAZADA")
    motivo_rechazo: str | None = None


# ---------------------------------------------------------------------------
# Batch
# ---------------------------------------------------------------------------

class EjecutarBatch(Modelo):
    """POST /batch/ejecutar (request, opcional)"""
    fecha: FechaProceso | None = Field(default=None, description="Default: hoy")


class PasoBatch(Modelo):
    programa: str = Field(examples=["VALTRAN"])
    rc: int = Field(ge=0, examples=[4])
    duracion_s: float = Field(ge=0)


class ResultadoBatch(Modelo):
    """POST /batch/ejecutar -> 200 (el batch corre de forma síncrona)"""
    fecha: FechaProceso
    rc: int = Field(ge=0, le=4)
    estado: EstadoBatch
    pasos: list[PasoBatch]
    transacciones_aplicadas: int = Field(ge=0)
    transacciones_rechazadas: int = Field(ge=0)
    reporte: str = Field(description="Ruta del reporte en la API", examples=["/batch/ultimo-reporte?fecha=20261107"])


# ---------------------------------------------------------------------------
# Salud y errores
# ---------------------------------------------------------------------------

class Salud(Modelo):
    """GET /health -> 200 (o 503 si algo esencial falta)"""
    estado: str = Field(pattern=r"^(ok|degradado)$")
    cobol: str = Field(description="Versión de cobc", examples=["cobc (GnuCOBOL) 3.1.2.0"])
    maestro_disponible: bool
    batch_en_ejecucion: bool
    ultima_fecha_procesada: FechaProceso | None = None


class CodigoError(str, Enum):
    VALIDACION = "VALIDACION"
    CUENTA_NO_ENCONTRADA = "CUENTA_NO_ENCONTRADA"
    TRANSACCION_NO_ENCONTRADA = "TRANSACCION_NO_ENCONTRADA"
    REPORTE_NO_ENCONTRADO = "REPORTE_NO_ENCONTRADO"
    BATCH_EN_EJECUCION = "BATCH_EN_EJECUCION"
    FECHA_YA_PROCESADA = "FECHA_YA_PROCESADA"
    BATCH_ABORTADO = "BATCH_ABORTADO"
    ERROR_COBOL = "ERROR_COBOL"
    TIMEOUT_COBOL = "TIMEOUT_COBOL"
    SERVICIO_NO_DISPONIBLE = "SERVICIO_NO_DISPONIBLE"
    NO_IMPLEMENTADO = "NO_IMPLEMENTADO"


class Error(Modelo):
    """Cuerpo de TODA respuesta de error (4xx y 5xx)."""
    codigo: CodigoError = Field(description="Código estable, pensado para programas")
    mensaje: str = Field(description="Explicación para personas")
    detalle: list[dict] | dict | None = Field(
        default=None, description="Información adicional (campos inválidos, RC, paso que falló...)")


# Estatus HTTP de cada código de error
HTTP_POR_ERROR: dict[CodigoError, int] = {
    CodigoError.VALIDACION: 422,
    CodigoError.CUENTA_NO_ENCONTRADA: 404,
    CodigoError.TRANSACCION_NO_ENCONTRADA: 404,
    CodigoError.REPORTE_NO_ENCONTRADO: 404,
    CodigoError.BATCH_EN_EJECUCION: 409,
    CodigoError.FECHA_YA_PROCESADA: 409,
    CodigoError.BATCH_ABORTADO: 500,
    CodigoError.ERROR_COBOL: 500,
    CodigoError.NO_IMPLEMENTADO: 501,
    CodigoError.SERVICIO_NO_DISPONIBLE: 503,
    CodigoError.TIMEOUT_COBOL: 504,
}


# ---------------------------------------------------------------------------
# Mapas COBOL <-> API
# ---------------------------------------------------------------------------

TIPO_CUENTA_COBOL = {"A": TipoCuenta.AHORRO, "C": TipoCuenta.CHEQUES}
ESTATUS_COBOL = {"A": EstatusCuenta.ACTIVA, "B": EstatusCuenta.BLOQUEADA, "C": EstatusCuenta.CERRADA}
TIPO_TRN_A_COBOL = {
    TipoTransaccion.DEPOSITO: "D",
    TipoTransaccion.RETIRO: "R",
    TipoTransaccion.TRANSFERENCIA: "T",
    TipoTransaccion.COMISION: "C",
}
TIPO_TRN_COBOL = {v: k for k, v in TIPO_TRN_A_COBOL.items()}
