"""Pruebas del contrato de la API (esquemas, formato de errores, OpenAPI).

Incluye pruebas de sincronía con los copybooks: si un copybook cambia sus
valores 88 o sus dígitos y el contrato no, estas pruebas fallan.
"""

from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient
from pydantic import ValidationError

from api import schemas as s
from api.main import app
from cobra_data import copybook as cb

RAIZ = Path(__file__).resolve().parents[2]
CUENTA = cb.cargar(RAIZ / "copybooks" / "CUENTA.cpy")
TRN = cb.cargar(RAIZ / "copybooks" / "TRANSACCION.cpy")
cliente = TestClient(app)


def _valores_88(campo, *nombres):
    return {lo for cond in campo.condiciones if cond.nombre in nombres for lo, _ in cond.rangos}


# ---------------------------------------------------------------------------
# Sincronía con los copybooks
# ---------------------------------------------------------------------------

def test_tipos_y_estatus_coinciden_con_cuenta_cpy():
    assert set(s.TIPO_CUENTA_COBOL) == _valores_88(CUENTA.campo("CTA-TIPO"), "CTA-TIPO-VALIDO")
    assert set(s.ESTATUS_COBOL) == _valores_88(CUENTA.campo("CTA-ESTATUS"), "CTA-ESTATUS-VALIDO")


def test_tipos_de_transaccion_coinciden_con_transaccion_cpy():
    """Los tipos que acepta la API son exactamente TRN-TIPO-VALIDO (sin INTERES)."""
    assert set(s.TIPO_TRN_COBOL) == _valores_88(TRN.campo("TRN-TIPO"), "TRN-TIPO-VALIDO")
    assert "I" not in s.TIPO_TRN_COBOL


@pytest.mark.parametrize("modelo,campo_api,campo_cpy", [
    (s.TransaccionNueva, "importe", TRN.campo("TRN-IMPORTE")),
    (s.Cuenta, "saldo", CUENTA.campo("CTA-SALDO")),
    (s.Cuenta, "tasa_anual", CUENTA.campo("CTA-TASA-ANUAL")),
])
def test_digitos_coinciden_con_el_pic(modelo, campo_api, campo_cpy):
    meta = modelo.model_fields[campo_api].metadata
    lee = lambda attr: next(getattr(m, attr) for m in meta if getattr(m, attr, None) is not None)
    assert lee("max_digits") == campo_cpy.digitos
    assert lee("decimal_places") == campo_cpy.escala


def test_longitud_de_campos_texto():
    assert s.Cuenta.model_fields["titular"].metadata[0].max_length == CUENTA.campo("CTA-TITULAR").longitud
    assert CUENTA.campo("CTA-NUMERO").longitud == 10 == TRN.campo("TRN-CUENTA").longitud


# ---------------------------------------------------------------------------
# Reglas de forma
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("datos", [
    {"cuenta": "0000012345", "tipo": "DEPOSITO", "importe": "0.01"},
    {"cuenta": "0000012345", "tipo": "RETIRO", "importe": "99999999999.99"},
    {"cuenta": "0000012345", "tipo": "COMISION", "importe": "35"},
    {"cuenta": "0000012345", "tipo": "TRANSFERENCIA", "importe": "250.00", "cuenta_destino": "0000067890"},
    # Destino igual al origen: es R06 (regla de negocio), la API lo deja pasar
    {"cuenta": "0000012345", "tipo": "TRANSFERENCIA", "importe": "1", "cuenta_destino": "0000012345"},
])
def test_transacciones_validas(datos):
    s.TransaccionNueva.model_validate(datos)


@pytest.mark.parametrize("datos,fragmento", [
    ({"cuenta": "12345", "tipo": "DEPOSITO", "importe": "1"}, "pattern"),
    ({"cuenta": "00000ABC45", "tipo": "DEPOSITO", "importe": "1"}, "pattern"),
    ({"cuenta": "0000012345", "tipo": "DEPOSITO", "importe": "0"}, "greater than 0"),
    ({"cuenta": "0000012345", "tipo": "DEPOSITO", "importe": "-5"}, "greater than 0"),
    ({"cuenta": "0000012345", "tipo": "DEPOSITO", "importe": "1.234"}, "decimal places"),
    ({"cuenta": "0000012345", "tipo": "DEPOSITO", "importe": "100000000000.00"}, "digits"),
    ({"cuenta": "0000012345", "tipo": "INTERES", "importe": "1"}, "DEPOSITO"),
    ({"cuenta": "0000012345", "tipo": "TRANSFERENCIA", "importe": "1"}, "obligatoria"),
    ({"cuenta": "0000012345", "tipo": "RETIRO", "importe": "1", "cuenta_destino": "0000000002"}, "no aplica"),
    ({"cuenta": "0000012345", "tipo": "DEPOSITO", "importe": "1", "extra": 1}, "Extra inputs"),
])
def test_transacciones_invalidas(datos, fragmento):
    with pytest.raises(ValidationError, match=fragmento):
        s.TransaccionNueva.model_validate(datos)


def test_importes_viajan_como_string():
    c = s.Cuenta(numero="0000000001", titular="X", tipo="AHORRO", saldo=Decimal("10002.36"),
                 tasa_anual=Decimal("0.0850"), estatus="ACTIVA", fecha_actualizacion="2026-11-07")
    js = c.model_dump(mode="json")
    assert js["saldo"] == "10002.36" and js["tasa_anual"] == "0.0850"


def test_todo_codigo_de_error_tiene_estatus_http():
    assert set(s.HTTP_POR_ERROR) == set(s.CodigoError)


# ---------------------------------------------------------------------------
# Formato de errores y OpenAPI
# ---------------------------------------------------------------------------

def test_error_de_validacion_tiene_formato_uniforme():
    r = cliente.post("/transacciones", json={"cuenta": "123", "tipo": "DEPOSITO", "importe": "1.234"})
    assert r.status_code == 422
    cuerpo = r.json()
    assert cuerpo["codigo"] == "VALIDACION"
    assert {d["campo"] for d in cuerpo["detalle"]} == {"cuenta", "importe"}


def test_error_de_modelo_completo():
    r = cliente.post("/transacciones", json={"cuenta": "0000012345", "tipo": "TRANSFERENCIA", "importe": "1"})
    assert r.status_code == 422
    assert r.json()["detalle"] == [{"campo": "(solicitud)",
                                    "error": "cuenta_destino es obligatoria en una TRANSFERENCIA"}]


def test_path_invalido():
    r = cliente.get("/cuentas/12AB")
    assert r.status_code == 422 and r.json()["detalle"][0]["campo"] == "numero"


@pytest.mark.parametrize("metodo,ruta,cuerpo", [
    ("get", "/cuentas/0000012345", None),
    ("post", "/transacciones", {"cuenta": "0000012345", "tipo": "DEPOSITO", "importe": "1"}),
    ("get", "/transacciones/A26110700001", None),
    ("post", "/batch/ejecutar", None),
    ("get", "/batch/ultimo-reporte", None),
    ("get", "/health", None),
])
def test_endpoints_declarados_responden_501(metodo, ruta, cuerpo):
    r = getattr(cliente, metodo)(ruta, json=cuerpo) if cuerpo else getattr(cliente, metodo)(ruta)
    assert r.status_code == 501
    assert r.json()["codigo"] == "NO_IMPLEMENTADO"


def test_openapi_documenta_errores():
    rutas = cliente.get("/openapi.json").json()["paths"]
    assert set(rutas) == {"/cuentas/{numero}", "/transacciones", "/transacciones/{id}",
                          "/batch/ejecutar", "/batch/ultimo-reporte", "/health"}
    assert {"200", "404", "422"} <= set(rutas["/cuentas/{numero}"]["get"]["responses"])
    assert {"202", "422"} <= set(rutas["/transacciones"]["post"]["responses"])
    assert {"409", "500"} <= set(rutas["/batch/ejecutar"]["post"]["responses"])
