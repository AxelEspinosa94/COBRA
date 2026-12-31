"""Pruebas del servicio FastAPI que invoca los programas COBOL.

Organizadas por criterio de aceptación del ticket:
  1. subprocess con timeout
  2. return codes COBOL -> HTTP (404, 409, 500)
  3. POST /transacciones escribe registros compatibles con el copybook
  4. bloqueo del batch
  5. logging estructurado
y una prueba de punta a punta.
"""

import json
import logging
import os
import shutil
import subprocess
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from api import almacen, cobol, logs
from api.config import cargar_config
from api.main import app
from cobra_data import codec
from cobra_data import copybook as cb

pytestmark = pytest.mark.skipif(
    shutil.which("cobc") is None or shutil.which("flock") is None, reason="requiere cobc y flock")

RAIZ = Path(__file__).resolve().parents[2]
COPYBOOKS = RAIZ / "copybooks"
RC = cb.cargar(COPYBOOKS / "CUENTA.cpy")
RT = cb.cargar(COPYBOOKS / "TRANSACCION.cpy")
FECHA = "20261229"

CUENTAS = [
    ("0000000001", "A", "A", "1000.00", "0.0360"),   # ahorro: 1000*0.036/360 = 0.10 diario
    ("0000000002", "C", "A", "500.00", "0"),
    ("0000000003", "C", "B", "300.00", "0"),         # bloqueada
]


@pytest.fixture(scope="module")
def binarios(tmp_path_factory):
    d = tmp_path_factory.mktemp("bin")
    progs = ["CARGACTA", "VALTRAN", "PROCTRAN", "INTERES", "REPCIERRE", "CONSCTA"]
    trabajos = [("-x", p, d / p) for p in progs] + [("-m", "CALCINT", d / "CALCINT.so")]
    for modo, prog, salida in trabajos:
        r = subprocess.run(["cobc", modo, "-I", str(COPYBOOKS), "-o", str(salida),
                            str(RAIZ / "src" / f"{prog}.cbl")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    return d


def _cargar_maestro(binarios, datos: Path, cuentas=CUENTAS, destino="maestro.idx"):
    regs = [codec.codificar(RC, {"CTA-NUMERO": n, "CTA-TITULAR": f"TITULAR {n}", "CTA-TIPO": t,
                                 "CTA-ESTATUS": e, "CTA-SALDO": s, "CTA-TASA-ANUAL": tasa,
                                 "CTA-FECHA-ACT": "20261201"})
            for n, t, e, s, tasa in cuentas]
    (datos / "cuentas.dat").write_bytes(b"".join(regs))
    env = {**os.environ, "DD_CUENTAS": str(datos / "cuentas.dat"), "DD_MAESTRO": str(datos / destino)}
    assert subprocess.run([str(binarios / "CARGACTA")], env=env, capture_output=True).returncode == 0
    (datos / "cuentas.dat").unlink()


@pytest.fixture
def entorno(binarios, tmp_path, monkeypatch):
    datos = tmp_path / "datos"
    datos.mkdir()
    _cargar_maestro(binarios, datos)
    monkeypatch.setenv("COBRA_DATOS", str(datos))
    monkeypatch.setenv("COBRA_BIN", str(binarios))
    monkeypatch.setattr(cobol, "hoy", lambda: __import__("datetime").date(2026, 12, 29))
    return {"datos": datos, "bin": binarios, "cliente": TestClient(app), "tmp": tmp_path}


def _bin_con(entorno, programa: str, script: str) -> Path:
    """Copia de los binarios donde `programa` se reemplaza por un script."""
    d = entorno["tmp"] / f"bin-{programa}"
    shutil.copytree(entorno["bin"], d)
    (d / programa).unlink()
    (d / programa).write_text("#!/usr/bin/env bash\n" + script + "\n")
    (d / programa).chmod(0o755)
    return d


def _saldo(cliente, numero) -> Decimal:
    return Decimal(cliente.get(f"/cuentas/{numero}").json()["saldo"])


# ---------------------------------------------------------------------------
# 1. subprocess con timeout
# ---------------------------------------------------------------------------

def test_timeout_en_consulta(entorno, monkeypatch):
    monkeypatch.setenv("COBRA_BIN", str(_bin_con(entorno, "CONSCTA", "sleep 5")))
    monkeypatch.setenv("COBRA_TIMEOUT_CONSULTA", "0.3")
    inicio = time.monotonic()
    r = entorno["cliente"].get("/cuentas/0000000001")
    assert time.monotonic() - inicio < 3
    assert r.status_code == 504
    assert r.json()["codigo"] == "TIMEOUT_COBOL" and r.json()["detalle"] == {"programa": "CONSCTA"}


def test_timeout_en_batch_mata_todo_el_grupo(entorno, monkeypatch):
    """Si se vence el tiempo, no debe quedar vivo ningún proceso hijo con el candado."""
    marca = entorno["tmp"] / "seguia-vivo"
    bin_lento = _bin_con(entorno, "VALTRAN", f"sleep 3; touch {marca}")
    monkeypatch.setenv("COBRA_BIN", str(bin_lento))
    monkeypatch.setenv("COBRA_TIMEOUT_BATCH", "0.5")
    c = entorno["cliente"]
    ident = c.post("/transacciones", json={"cuenta": "0000000001", "tipo": "DEPOSITO",
                                           "importe": "1"}).json()["id"]
    r = c.post("/batch/ejecutar", json={"fecha": FECHA})
    assert r.status_code == 504
    time.sleep(3.5)
    assert not marca.exists(), "el VALTRAN lento siguió vivo después del timeout"
    assert not cobol.candado_tomado(entorno["datos"] / ".batch.lock")
    assert c.get(f"/transacciones/{ident}").json()["estado"] == "PENDIENTE"   # volvió a la cola


# ---------------------------------------------------------------------------
# 2. Return codes COBOL -> HTTP
# ---------------------------------------------------------------------------

def test_cuenta_encontrada_y_mapeo(entorno):
    r = entorno["cliente"].get("/cuentas/0000000003")
    assert r.status_code == 200
    assert r.json() == {"numero": "0000000003", "titular": "TITULAR 0000000003", "tipo": "CHEQUES",
                        "saldo": "300.00", "tasa_anual": "0.0000", "estatus": "BLOQUEADA",
                        "fecha_actualizacion": "2026-12-01"}


def test_rc4_es_404(entorno):
    r = entorno["cliente"].get("/cuentas/0000000099")
    assert r.status_code == 404 and r.json()["codigo"] == "CUENTA_NO_ENCONTRADA"


def test_rc12_es_500(entorno, monkeypatch):
    monkeypatch.setenv("COBRA_BIN", str(_bin_con(
        entorno, "CONSCTA", 'echo "CONSCTA ERROR: READ MAESTRO FILE STATUS 30" >&2; exit 12')))
    r = entorno["cliente"].get("/cuentas/0000000001")
    assert r.status_code == 500
    assert r.json()["codigo"] == "ERROR_COBOL"
    assert r.json()["detalle"] == {"rc": 12, "stderr": "CONSCTA ERROR: READ MAESTRO FILE STATUS 30"}


def test_batch_abortado_es_500_y_restaura(entorno, monkeypatch):
    c = entorno["cliente"]
    ident = c.post("/transacciones", json={"cuenta": "0000000001", "tipo": "DEPOSITO",
                                           "importe": "50.00"}).json()["id"]
    roto = entorno["tmp"] / "bin-roto"
    shutil.copytree(entorno["bin"], roto)
    (roto / "CALCINT.so").write_bytes(b"no es un modulo")
    monkeypatch.setenv("COBRA_BIN", str(roto))

    r = c.post("/batch/ejecutar", json={"fecha": FECHA})
    assert r.status_code == 500
    cuerpo = r.json()
    assert cuerpo["codigo"] == "BATCH_ABORTADO"
    assert cuerpo["detalle"]["rc"] == 12 and cuerpo["detalle"]["paso"] == "INTERES"
    assert [p["programa"] for p in cuerpo["detalle"]["pasos"]] == ["VALTRAN", "PROCTRAN", "INTERES"]

    monkeypatch.setenv("COBRA_BIN", str(entorno["bin"]))
    assert _saldo(c, "0000000001") == Decimal("1000.00")                # maestro restaurado
    assert c.get(f"/transacciones/{ident}").json()["estado"] == "PENDIENTE"

    r = c.post("/batch/ejecutar", json={"fecha": FECHA})                # corregido: reintento
    assert r.status_code == 200, r.json()
    assert c.get(f"/transacciones/{ident}").json()["estado"] == "APLICADA"
    assert _saldo(c, "0000000001") == Decimal("1050.11")                # 1050 + 1050*0.036/360


def test_fecha_ya_procesada_es_409(entorno):
    c = entorno["cliente"]
    assert c.post("/batch/ejecutar", json={"fecha": FECHA}).status_code == 200
    r = c.post("/batch/ejecutar", json={"fecha": FECHA})
    assert r.status_code == 409 and r.json()["codigo"] == "FECHA_YA_PROCESADA"


def test_maestro_faltante_es_503(entorno):
    (entorno["datos"] / "maestro.idx").unlink()
    c = entorno["cliente"]
    for r in (c.get("/cuentas/0000000001"), c.post("/batch/ejecutar"), c.get("/health")):
        assert r.status_code == 503 and r.json()["codigo"] == "SERVICIO_NO_DISPONIBLE"
    assert c.get("/health").json()["detalle"]["estado"] == "degradado"


# ---------------------------------------------------------------------------
# 3. POST /transacciones escribe registros compatibles con el copybook
# ---------------------------------------------------------------------------

def test_registro_de_longitud_fija(entorno):
    c = entorno["cliente"]
    r1 = c.post("/transacciones", json={"cuenta": "0000000001", "tipo": "TRANSFERENCIA",
                                        "importe": "250.75", "cuenta_destino": "0000000002"})
    r2 = c.post("/transacciones", json={"cuenta": "0000000002", "tipo": "COMISION", "importe": "35"})
    assert r1.status_code == r2.status_code == 202

    datos = (entorno["datos"] / "pendientes.dat").read_bytes()
    assert len(datos) == 2 * RT.longitud == 160
    t1, t2 = (codec.decodificar(RT, datos[i : i + 80]) for i in (0, 80))
    from datetime import datetime
    assert t1["TRN-ID"] == r1.json()["id"]
    assert t1["TRN-ID"].startswith("A" + datetime.now().strftime("%y%m%d"))
    assert (t1["TRN-CUENTA"], t1["TRN-TIPO"], t1["TRN-IMPORTE"], t1["TRN-CTA-DESTINO"]) == \
        ("0000000001", "T", Decimal("250.75"), "0000000002")
    assert (t2["TRN-TIPO"], t2["TRN-IMPORTE"], t2["TRN-CTA-DESTINO"]) == ("C", Decimal("35.00"), "")
    assert t2["TRN-ID"] != t1["TRN-ID"]


def test_ids_persistentes_y_por_dia(entorno):
    from datetime import datetime
    cfg = cargar_config()
    a = almacen.siguiente_id(cfg, datetime(2026, 12, 29, 10))
    b = almacen.siguiente_id(cargar_config(), datetime(2026, 12, 29, 11))   # "reinicio"
    c = almacen.siguiente_id(cfg, datetime(2026, 12, 30, 9))
    assert (a, b, c) == ("A26122900001", "A26122900002", "A26123000001")


# ---------------------------------------------------------------------------
# 4. Bloqueo del batch
# ---------------------------------------------------------------------------

def test_batch_simultaneo_desde_la_api(entorno, monkeypatch):
    """Un segundo batch se rechaza, y lo registrado durante el batch espera al siguiente."""
    monkeypatch.setenv("COBRA_BIN", str(_bin_con(
        entorno, "VALTRAN", f'sleep 1.5; exec {entorno["bin"]}/VALTRAN "$@"')))
    c = entorno["cliente"]
    antes = c.post("/transacciones", json={"cuenta": "0000000001", "tipo": "DEPOSITO",
                                           "importe": "10"}).json()["id"]
    resultados = []
    primero = threading.Thread(target=lambda: resultados.append(
        c.post("/batch/ejecutar", json={"fecha": FECHA})))
    primero.start()
    time.sleep(0.4)
    durante = c.post("/transacciones", json={"cuenta": "0000000002", "tipo": "DEPOSITO",
                                             "importe": "20"}).json()["id"]
    segundo = c.post("/batch/ejecutar", json={"fecha": FECHA})
    primero.join()

    assert segundo.status_code == 409 and segundo.json()["codigo"] == "BATCH_EN_EJECUCION"
    assert resultados[0].status_code == 200, resultados[0].json()
    assert c.get(f"/transacciones/{antes}").json()["estado"] == "APLICADA"
    assert c.get(f"/transacciones/{durante}").json()["estado"] == "PENDIENTE"


def test_candado_de_la_api(entorno):
    """Dos peticiones al mismo instante: la que no obtiene el candado se rechaza
    ANTES de tocar la cola (el candado del script llegaría demasiado tarde)."""
    c = entorno["cliente"]
    ident = c.post("/transacciones", json={"cuenta": "0000000001", "tipo": "DEPOSITO",
                                           "importe": "10"}).json()["id"]
    with cobol.candado_exclusivo(entorno["datos"] / ".api-batch.lock"):
        r = c.post("/batch/ejecutar", json={"fecha": FECHA})
    assert r.status_code == 409 and r.json()["codigo"] == "BATCH_EN_EJECUCION"
    assert (entorno["datos"] / "pendientes.dat").stat().st_size == 80       # cola intacta
    assert not (entorno["datos"] / "lotes" / f"{FECHA}.dat").exists()
    assert c.get(f"/transacciones/{ident}").json()["estado"] == "PENDIENTE"


def test_batch_lanzado_desde_la_terminal(entorno):
    candado = entorno["datos"] / ".batch.lock"
    candado.touch()
    with subprocess.Popen(["flock", str(candado), "sleep", "3"]) as ocupado:
        try:
            while not cobol.candado_tomado(candado):
                time.sleep(0.05)
            c = entorno["cliente"]
            r = c.post("/batch/ejecutar", json={"fecha": FECHA})
            assert r.status_code == 409 and r.json()["codigo"] == "BATCH_EN_EJECUCION"
            assert c.get("/health").json()["batch_en_ejecucion"] is True
        finally:
            ocupado.kill()


def test_consulta_durante_el_batch_lee_el_respaldo(entorno, binarios):
    """Mientras corre un batch, GET /cuentas muestra el cierre anterior."""
    dia = entorno["datos"] / FECHA
    dia.mkdir()
    _cargar_maestro(binarios, entorno["datos"], destino=f"{FECHA}/maestro_ini.idx",
                    cuentas=[("0000000001", "A", "A", "777.00", "0.0360")])
    c = entorno["cliente"]
    assert _saldo(c, "0000000001") == Decimal("1000.00")          # sin batch: maestro vivo
    candado = entorno["datos"] / ".batch.lock"
    candado.touch()
    with subprocess.Popen(["flock", str(candado), "sleep", "3"]) as ocupado:
        try:
            while not cobol.candado_tomado(candado):
                time.sleep(0.05)
            assert _saldo(c, "0000000001") == Decimal("777.00")   # con batch: el respaldo
        finally:
            ocupado.kill()


# ---------------------------------------------------------------------------
# 5. Logging estructurado
# ---------------------------------------------------------------------------

def test_cada_invocacion_se_registra(entorno, caplog):
    caplog.set_level(logging.INFO, logger="cobra.api")
    c = entorno["cliente"]
    c.get("/cuentas/0000000001")
    c.get("/cuentas/0000000099")
    c.post("/batch/ejecutar", json={"fecha": FECHA})

    eventos = [r.datos for r in caplog.records if r.getMessage() == "invocacion_cobol"]
    assert [(e["programa"], e["rc"], e["resultado"]) for e in eventos] == [
        ("CONSCTA", 0, "ok"), ("CONSCTA", 4, "ok"), ("batch_diario", 0, "ok")]
    assert all(e["duracion_ms"] >= 0 and isinstance(e["args"], list) for e in eventos)
    assert eventos[0]["args"] == ["0000000001"]

    # El formato es una línea JSON válida con campos planos
    linea = logs.FormatoJSON().format(next(r for r in caplog.records if r.getMessage() == "invocacion_cobol"))
    cuerpo = json.loads(linea)
    assert {"ts", "nivel", "evento", "programa", "rc", "duracion_ms"} <= set(cuerpo)


def test_fallas_incluyen_stderr_en_el_log(entorno, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="cobra.api")
    monkeypatch.setenv("COBRA_BIN", str(_bin_con(entorno, "CONSCTA", 'echo "falla de E/S" >&2; exit 12')))
    entorno["cliente"].get("/cuentas/0000000001")
    evento = next(r for r in caplog.records if r.getMessage() == "invocacion_cobol")
    assert evento.levelname == "WARNING"
    assert evento.datos["resultado"] == "rc_error" and evento.datos["stderr"] == "falla de E/S"


# ---------------------------------------------------------------------------
# Punta a punta
# ---------------------------------------------------------------------------

def test_dia_completo(entorno):
    c = entorno["cliente"]
    alta = lambda **t: c.post("/transacciones", json=t).json()["id"]
    dep = alta(cuenta="0000000001", tipo="DEPOSITO", importe="100.00")
    trf = alta(cuenta="0000000001", tipo="TRANSFERENCIA", importe="200.00", cuenta_destino="0000000002")
    propia = alta(cuenta="0000000002", tipo="TRANSFERENCIA", importe="1.00", cuenta_destino="0000000002")
    bloq = alta(cuenta="0000000003", tipo="RETIRO", importe="10.00")
    sobre = alta(cuenta="0000000002", tipo="RETIRO", importe="5000.00")

    r = c.post("/batch/ejecutar")                       # sin fecha: hoy (29/12/2026 en la prueba)
    assert r.status_code == 200, r.json()
    res = r.json()
    assert res["fecha"] == FECHA and res["estado"] == "COMPLETADO_CON_AVISOS" and res["rc"] == 4
    assert [p["programa"] for p in res["pasos"]] == ["VALTRAN", "PROCTRAN", "INTERES", "REPCIERRE"]
    assert (res["transacciones_aplicadas"], res["transacciones_rechazadas"]) == (2, 3)

    estado = {i: c.get(f"/transacciones/{i}").json() for i in (dep, trf, propia, bloq, sobre)}
    assert estado[dep]["estado"] == estado[trf]["estado"] == "APLICADA"
    assert {k: (v["estado"], v["codigo_rechazo"]) for k, v in estado.items()
            if v["estado"] == "RECHAZADA"} == {propia: ("RECHAZADA", "R06"), bloq: ("RECHAZADA", "R02"),
                                               sobre: ("RECHAZADA", "R04")}
    assert all(v["fecha_proceso"] == FECHA for v in estado.values())

    assert _saldo(c, "0000000001") == Decimal("900.09")   # 1000 + 100 - 200 + 900*0.036/360
    assert _saldo(c, "0000000002") == Decimal("700.00")
    assert _saldo(c, "0000000003") == Decimal("300.00")

    reporte = c.get("/batch/ultimo-reporte")
    assert reporte.status_code == 200 and reporte.headers["content-type"].startswith("text/plain")
    assert "FECHA DE PROCESO: 2026-12-29" in reporte.text and "CUADRE: OK" in reporte.text
    assert c.get("/batch/ultimo-reporte?fecha=20200101").status_code == 404

    salud = c.get("/health").json()
    assert salud["ultima_fecha_procesada"] == FECHA and salud["batch_en_ejecucion"] is False
    assert not (entorno["datos"] / "pendientes.dat").exists()
    assert (entorno["datos"] / FECHA / "lote_api.dat").stat().st_size == 5 * 80


def test_transaccion_inexistente(entorno):
    r = entorno["cliente"].get("/transacciones/A26122999999")
    assert r.status_code == 404 and r.json()["codigo"] == "TRANSACCION_NO_ENCONTRADA"
