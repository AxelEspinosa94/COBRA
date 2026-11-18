"""Pruebas de INTERES: interés diario actual/360 con CALCINT.

El interés de cada cuenta se compara contra un cálculo independiente en
Python con Decimal y redondeo mitad-hacia-arriba (lo que hace ROUNDED).
"""

import os
import random
import shutil
import subprocess
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from cobra_data import codec
from cobra_data import copybook as cb

pytestmark = pytest.mark.skipif(shutil.which("cobc") is None, reason="cobc no instalado")

RAIZ = Path(__file__).resolve().parents[2]
COPYBOOKS = RAIZ / "copybooks"
RC = cb.cargar(COPYBOOKS / "CUENTA.cpy")
RT = cb.cargar(COPYBOOKS / "TRANSACCION.cpy")
FECHA = "20261118"
CENTAVO = Decimal("0.01")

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


def interes_esperado(saldo: Decimal, tasa: Decimal) -> Decimal:
    return (saldo * tasa / 360).quantize(CENTAVO, rounding=ROUND_HALF_UP)


@pytest.fixture(scope="module")
def binarios(tmp_path_factory):
    d = tmp_path_factory.mktemp("bin")
    (d / "LEEMAE.cbl").write_text(LECTOR)
    trabajos = [
        ["-x", RAIZ / "src" / "CARGACTA.cbl", d / "cargacta"],
        ["-x", RAIZ / "src" / "INTERES.cbl", d / "interes"],
        ["-m", RAIZ / "src" / "CALCINT.cbl", d / "CALCINT.so"],
        ["-x", d / "LEEMAE.cbl", d / "leemae"],
    ]
    for modo, fuente, salida in trabajos:
        r = subprocess.run(["cobc", modo, "-I", str(COPYBOOKS), "-o", str(salida), str(fuente)],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    return d


def _env(binarios, tmp_path, **extra):
    return {**os.environ, "COBRA_FECHA_PROCESO": FECHA,
            "COB_LIBRARY_PATH": str(binarios),
            "DD_CUENTAS": str(tmp_path / "cuentas.dat"),
            "DD_MAESTRO": str(tmp_path / "maestro.idx"),
            "DD_APLICADAS": str(tmp_path / "aplicadas.dat"), **extra}


def _correr(binarios, tmp_path, cuentas, **extra):
    env = _env(binarios, tmp_path, **extra)
    (tmp_path / "cuentas.dat").write_bytes(b"".join(codec.codificar(RC, c) for c in cuentas))
    assert subprocess.run([str(binarios / "cargacta")], capture_output=True, env=env).returncode == 0
    return subprocess.run([str(binarios / "interes")], capture_output=True, text=True, env=env)


def _maestro(binarios, tmp_path):
    r = subprocess.run([str(binarios / "leemae")], capture_output=True, text=True,
                       env=_env(binarios, tmp_path), check=True)
    return {n: (Decimal(s), f) for n, s, f in (l.split("|") for l in r.stdout.splitlines())}


def _movimientos(tmp_path):
    return codec.leer_archivo(RT, tmp_path / "aplicadas.dat")


def _cuenta(numero, saldo, tasa="0.0850", tipo="A", estatus="A"):
    return {"CTA-NUMERO": numero, "CTA-TITULAR": "PRUEBA", "CTA-TIPO": tipo,
            "CTA-SALDO": saldo, "CTA-TASA-ANUAL": tasa, "CTA-ESTATUS": estatus,
            "CTA-FECHA-ACT": "20260101"}


# ---------------------------------------------------------------------------

def test_redondeo_contra_python(binarios, tmp_path):
    """500 cuentas aleatorias + casos frontera: COBOL == Python, centavo a centavo."""
    rng = random.Random(2026)
    cuentas = [
        _cuenta(f"{i:010d}",
                str(Decimal(rng.randint(1, 50_000_000_00)) / 100),
                str(Decimal(rng.randint(1, 15000)) / 10000))
        for i in range(1, 501)
    ]
    frontera = [
        ("1800.00", "0.0010"),   # 0.005     -> 0.01 (mitad: sube)
        ("1080.00", "0.0050"),   # 0.015     -> 0.02
        ("360.00", "0.0125"),    # 0.0125    -> 0.01
        ("719.99", "0.0050"),    # 0.0099998 -> 0.01
        ("2519.99", "0.0050"),   # 0.0349998 -> 0.03
    ]
    for j, (s, t) in enumerate(frontera, start=901):
        cuentas.append(_cuenta(f"{j:010d}", s, t))

    r = _correr(binarios, tmp_path, cuentas)
    assert r.returncode == 0, r.stdout
    m = _maestro(binarios, tmp_path)
    movs = {mv["TRN-CUENTA"]: mv["TRN-IMPORTE"] for mv in _movimientos(tmp_path)}

    for c in cuentas:
        saldo, tasa = Decimal(c["CTA-SALDO"]), Decimal(c["CTA-TASA-ANUAL"])
        esperado = interes_esperado(saldo, tasa)
        assert m[c["CTA-NUMERO"]][0] == saldo + esperado, (c, esperado)
        if esperado:
            assert movs[c["CTA-NUMERO"]] == esperado
        else:
            assert c["CTA-NUMERO"] not in movs

    assert m["0000000901"][0] == Decimal("1800.01")
    assert m["0000000902"][0] == Decimal("1080.02")


def test_exclusiones(binarios, tmp_path):
    cuentas = [
        _cuenta("0000000001", "10000.00"),                          # abona 2.36
        _cuenta("0000000002", "10000.00", tipo="C", tasa="0"),      # cheques
        _cuenta("0000000003", "10000.00", estatus="B"),             # bloqueada
        _cuenta("0000000004", "10000.00", estatus="C"),             # cerrada
        _cuenta("0000000005", "0.00"),                              # sin saldo
        _cuenta("0000000006", "-50.00"),                            # negativo
        _cuenta("0000000007", "1.00", tasa="0.0100"),               # 0.0000277 -> 0.00
    ]
    r = _correr(binarios, tmp_path, cuentas)
    assert r.returncode == 0, r.stdout
    m = _maestro(binarios, tmp_path)

    assert m["0000000001"] == (Decimal("10002.36"), FECHA)
    for n, c in zip(("0000000002", "0000000003", "0000000004", "0000000005",
                     "0000000006", "0000000007"), cuentas[1:]):
        assert m[n] == (Decimal(c["CTA-SALDO"]), "20260101"), n   # sin cambio

    movs = _movimientos(tmp_path)
    assert [mv["TRN-CUENTA"] for mv in movs] == ["0000000001"]
    assert "No son de ahorro   :           1" in r.stdout
    assert "No activas         :           2" in r.stdout
    assert "Saldo <= 0         :           2" in r.stdout
    assert "Interes de 0.00    :           1" in r.stdout


def test_movimiento_de_auditoria(binarios, tmp_path):
    previo = codec.codificar(RT, {"TRN-ID": "T00000000001", "TRN-CUENTA": "0000000001",
                                  "TRN-TIPO": "D", "TRN-IMPORTE": "5", "TRN-FECHA-HORA": FECHA + "100000"})
    (tmp_path / "aplicadas.dat").write_bytes(previo)
    _correr(binarios, tmp_path, [_cuenta("0000000001", "10000.00"), _cuenta("0000000002", "3600.00", tasa="0.1000")])

    movs = _movimientos(tmp_path)
    assert movs[0]["TRN-ID"] == "T00000000001"          # lo previo se conserva (EXTEND)
    assert [(m["TRN-ID"], m["TRN-CUENTA"], m["TRN-TIPO"], m["TRN-IMPORTE"]) for m in movs[1:]] == [
        ("I26111800001", "0000000001", "I", Decimal("2.36")),
        ("I26111800002", "0000000002", "I", Decimal("1.00")),
    ]
    assert all(str(m["TRN-FECHA-HORA"]) == FECHA + "235959" for m in movs[1:])
    assert all(m["TRN-CTA-DESTINO"] == "" for m in movs[1:])


def test_desborde_no_abona(binarios, tmp_path):
    r = _correr(binarios, tmp_path, [_cuenta("0000000001", "99999999999.00", tasa="9.9999")])
    assert r.returncode == 4, r.stdout
    assert "desbordaria" in r.stdout
    assert _maestro(binarios, tmp_path)["0000000001"][0] == Decimal("99999999999.00")


def test_sin_calcint_es_error_fatal(binarios, tmp_path):
    vacio = tmp_path / "sin-modulos"
    vacio.mkdir()
    r = _correr(binarios, tmp_path, [_cuenta("0000000001", "100.00")], COB_LIBRARY_PATH=str(vacio))
    assert r.returncode == 12
    assert "CALCINT" in r.stdout
