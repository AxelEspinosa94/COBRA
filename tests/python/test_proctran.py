"""Pruebas de PROCTRAN: aplicación de movimientos al maestro.

Se corre la cadena CARGACTA -> VALTRAN -> PROCTRAN y se compara el maestro
resultante, cuenta por cuenta, contra una simulación independiente en Python.
"""

import os
import shutil
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from cobra_data import codec, generador
from cobra_data import copybook as cb

pytestmark = pytest.mark.skipif(shutil.which("cobc") is None, reason="cobc no instalado")

RAIZ = Path(__file__).resolve().parents[2]
COPYBOOKS = RAIZ / "copybooks"
RC = cb.cargar(COPYBOOKS / "CUENTA.cpy")
RT = cb.cargar(COPYBOOKS / "TRANSACCION.cpy")
FECHA = "20261115"

LECTOR = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. LEEMAE.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT MAESTRO ASSIGN TO "MAESTRO"
               ORGANIZATION IS INDEXED
               ACCESS MODE IS SEQUENTIAL
               RECORD KEY IS CTA-NUMERO
               FILE STATUS IS FS.
       DATA DIVISION.
       FILE SECTION.
       FD  MAESTRO.
       COPY CUENTA.
       WORKING-STORAGE SECTION.
       01  FS                      PIC XX.
       01  WS-SALDO                PIC -9(11).99.
       PROCEDURE DIVISION.
       PRINCIPAL.
           OPEN INPUT MAESTRO
           READ MAESTRO NEXT
           PERFORM UNTIL FS NOT = "00"
               MOVE CTA-SALDO TO WS-SALDO
               DISPLAY CTA-NUMERO "|" WS-SALDO "|" CTA-FECHA-ACT
               READ MAESTRO NEXT
           END-PERFORM
           CLOSE MAESTRO
           STOP RUN.
"""


@pytest.fixture(scope="module")
def binarios(tmp_path_factory):
    d = tmp_path_factory.mktemp("bin")
    (d / "LEEMAE.cbl").write_text(LECTOR)
    fuentes = {p: RAIZ / "src" / f"{p}.cbl" for p in ("CARGACTA", "VALTRAN", "PROCTRAN")}
    fuentes["LEEMAE"] = d / "LEEMAE.cbl"
    for nombre, fuente in fuentes.items():
        r = subprocess.run(["cobc", "-x", "-I", str(COPYBOOKS), "-o", str(d / nombre.lower()), str(fuente)],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    return d


def _env(tmp_path):
    return {**os.environ, "COBRA_FECHA_PROCESO": FECHA,
            **{f"DD_{n}": str(tmp_path / f"{n.lower()}.dat")
               for n in ("CUENTAS", "MOVS", "VALIDAS", "RECHAZOS", "APLICADAS")},
            "DD_MAESTRO": str(tmp_path / "maestro.idx")}


def _run(binarios, prog, env):
    return subprocess.run([str(binarios / prog)], capture_output=True, text=True, env=env)


def _cadena(binarios, tmp_path, cuentas, movs, validar=True):
    """Carga el maestro y aplica. Con validar=False, PROCTRAN recibe los
    movimientos directo (para probar sus defensas sin pasar por VALTRAN)."""
    env = _env(tmp_path)
    (tmp_path / "cuentas.dat").write_bytes(b"".join(codec.codificar(RC, c) for c in cuentas))
    assert _run(binarios, "cargacta", env).returncode == 0
    if validar:
        (tmp_path / "movs.dat").write_bytes(b"".join(movs))
        assert _run(binarios, "valtran", env).returncode in (0, 4)
    else:
        (tmp_path / "validas.dat").write_bytes(b"".join(movs))
    return _run(binarios, "proctran", env)


def _maestro(binarios, tmp_path) -> dict[str, tuple[Decimal, str]]:
    r = _run(binarios, "leemae", _env(tmp_path))
    salida = {}
    for linea in r.stdout.splitlines():
        num, saldo, fecha = linea.split("|")
        salida[num] = (Decimal(saldo), fecha)
    return salida


def _rechazos(tmp_path) -> dict[str, str]:
    datos = (tmp_path / "rechazos.dat").read_bytes()
    return {datos[i : i + 12].decode(): datos[i + 80 : i + 83].decode()
            for i in range(0, len(datos), 160)}


def _aplicadas(tmp_path) -> list[str]:
    datos = (tmp_path / "aplicadas.dat").read_bytes()
    return [datos[i : i + 12].decode() for i in range(0, len(datos), 80)]


def _cuenta(numero, saldo, estatus="A"):
    return {"CTA-NUMERO": numero, "CTA-TITULAR": "PRUEBA", "CTA-TIPO": "C",
            "CTA-SALDO": saldo, "CTA-TASA-ANUAL": "0", "CTA-ESTATUS": estatus,
            "CTA-FECHA-ACT": "20260101"}


def _trn(i, cuenta, tipo, importe, destino=""):
    return codec.codificar(RT, {
        "TRN-ID": f"T{i:011d}", "TRN-CUENTA": cuenta, "TRN-TIPO": tipo,
        "TRN-IMPORTE": importe, "TRN-CTA-DESTINO": destino,
        "TRN-FECHA-HORA": FECHA + "120000",
    })


# ---------------------------------------------------------------------------
# Cadena completa contra el generador
# ---------------------------------------------------------------------------

def test_cadena_completa_contra_simulacion(binarios, tmp_path):
    res = generador.generar(150, 3000, 99, 15, date(2026, 11, 15))
    movs = [codec.codificar(RT, t) for t in res.transacciones]
    r = _cadena(binarios, tmp_path, res.cuentas, movs)
    assert r.returncode == 4, r.stdout
    assert "Cuadre            : OK" in r.stdout

    # Rechazos de ambos pasos en un solo archivo, con el código sembrado
    esperado = {e["TRN-ID"]: e["CODIGO-ESPERADO"] for e in res.esperados if e["CODIGO-ESPERADO"]}
    assert _rechazos(tmp_path) == esperado
    assert "R04" in esperado.values()

    # Aplicadas = las válidas, en orden
    assert _aplicadas(tmp_path) == [e["TRN-ID"] for e in res.esperados if not e["CODIGO-ESPERADO"]]

    # Simulación independiente del saldo final de cada cuenta
    saldo = {c["CTA-NUMERO"]: c["CTA-SALDO"] for c in res.cuentas}
    fecha = {c["CTA-NUMERO"]: c["CTA-FECHA-ACT"] for c in res.cuentas}
    for t, e in zip(res.transacciones, res.esperados):
        if e["CODIGO-ESPERADO"]:
            continue
        cta, imp = t["TRN-CUENTA"], t["TRN-IMPORTE"]
        saldo[cta] += imp if t["TRN-TIPO"] == "D" else -imp
        fecha[cta] = FECHA
        if t["TRN-TIPO"] == "T":
            saldo[t["TRN-CTA-DESTINO"]] += imp
            fecha[t["TRN-CTA-DESTINO"]] = FECHA

    maestro = _maestro(binarios, tmp_path)
    assert maestro == {n: (saldo[n], fecha[n]) for n in saldo}
    assert all(s >= 0 for s, _ in maestro.values())


# ---------------------------------------------------------------------------
# Casos puntuales
# ---------------------------------------------------------------------------

MAX = "99999999999.99"


def test_reglas_y_atomicidad(binarios, tmp_path):
    cuentas = [
        _cuenta("0000000001", "100.00"),
        _cuenta("0000000002", "50.00"),
        _cuenta("0000000003", "99999999999.00"),   # casi en el máximo
        _cuenta("0000000004", "10.00"),
    ]
    movs = [
        _trn(1, "0000000001", "R", "100.00"),                   # retiro exacto -> 0
        _trn(2, "0000000001", "R", "0.01"),                     # R04: ya no hay saldo
        _trn(3, "0000000002", "C", "50.01"),                    # R04: comisión > saldo
        _trn(4, "0000000002", "T", "60.00", "0000000004"),      # R04: ninguna cambia
        _trn(5, "0000000003", "D", "1.00"),                     # R03: desborda
        _trn(6, "0000000004", "T", "5.00", "0000000003"),       # R03 destino: ninguna cambia
        _trn(7, "0000000004", "D", "40.00"),                    # depósito
        _trn(8, "0000000004", "R", "45.00"),                    # cubierto por el depósito previo
        _trn(9, "0000000002", "T", "20.00", "0000000001"),      # transferencia válida
    ]
    r = _cadena(binarios, tmp_path, cuentas, movs)
    assert r.returncode == 4, r.stdout
    assert "Cuadre            : OK" in r.stdout

    assert _rechazos(tmp_path) == {
        "T00000000002": "R04", "T00000000003": "R04", "T00000000004": "R04",
        "T00000000005": "R03", "T00000000006": "R03",
    }
    assert _aplicadas(tmp_path) == ["T00000000001", "T00000000007", "T00000000008", "T00000000009"]

    m = _maestro(binarios, tmp_path)
    assert m["0000000001"][0] == Decimal("20.00")             # 100 - 100 + 20
    assert m["0000000002"][0] == Decimal("30.00")             # 50 - 20
    assert m["0000000003"] == (Decimal("99999999999.00"), "20260101")  # intacta
    assert m["0000000004"][0] == Decimal("5.00")              # 10 + 40 - 45


def test_orden_importa(binarios, tmp_path):
    """El mismo retiro falla si llega antes del depósito que lo cubre."""
    movs = [_trn(1, "0000000001", "R", "80.00"), _trn(2, "0000000001", "D", "50.00")]
    r = _cadena(binarios, tmp_path, [_cuenta("0000000001", "50.00")], movs)
    assert _rechazos(tmp_path) == {"T00000000001": "R04"}
    assert _maestro(binarios, tmp_path)["0000000001"][0] == Decimal("100.00")
    assert r.returncode == 4


def test_totales_por_tipo(binarios, tmp_path):
    cuentas = [_cuenta("0000000001", "1000.00"), _cuenta("0000000002", "0.00")]
    movs = [
        _trn(1, "0000000001", "D", "10.50"), _trn(2, "0000000001", "D", "4.50"),
        _trn(3, "0000000001", "R", "100.00"),
        _trn(4, "0000000001", "T", "200.00", "0000000002"),
        _trn(5, "0000000001", "C", "35.00"),
    ]
    r = _cadena(binarios, tmp_path, cuentas, movs)
    assert r.returncode == 0, r.stdout
    lineas = {l.split()[0]: l.split()[1:] for l in r.stdout.splitlines() if l.startswith("    ")}
    assert lineas["Depositos"] == ["2", "15.00"]
    assert lineas["Retiros"] == ["1", "100.00"]
    assert lineas["Transferencias"] == ["1", "200.00"]
    assert lineas["Comisiones"] == ["1", "35.00"]


def test_defensa_transferencia_a_si_misma(binarios, tmp_path):
    """Si algo se salta VALTRAN, PROCTRAN no debe duplicar dinero."""
    movs = [_trn(1, "0000000001", "T", "10.00", "0000000001")]
    r = _cadena(binarios, tmp_path, [_cuenta("0000000001", "100.00")], movs, validar=False)
    assert _rechazos(tmp_path) == {"T00000000001": "R06"}
    assert _maestro(binarios, tmp_path)["0000000001"][0] == Decimal("100.00")
    assert r.returncode == 4


def test_crea_rechazos_si_no_existe(binarios, tmp_path):
    """RECHAZOS es OPTIONAL: si VALTRAN no corrió, PROCTRAN lo crea."""
    movs = [_trn(1, "0000000001", "R", "500.00")]
    _cadena(binarios, tmp_path, [_cuenta("0000000001", "100.00")], movs, validar=False)
    assert _rechazos(tmp_path) == {"T00000000001": "R04"}
