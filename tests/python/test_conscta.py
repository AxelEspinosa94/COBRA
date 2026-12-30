"""Pruebas de CONSCTA: consulta de una cuenta del maestro.

El formato de salida es el contrato con la API:
    numero|tipo|estatus|saldo|tasa|fecha|titular
"""

import os
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from cobra_data import codec
from cobra_data import copybook as cb

pytestmark = pytest.mark.skipif(shutil.which("cobc") is None, reason="cobc no instalado")

RAIZ = Path(__file__).resolve().parents[2]
COPYBOOKS = RAIZ / "copybooks"
RC = cb.cargar(COPYBOOKS / "CUENTA.cpy")

CUENTAS = [
    # numero,       tipo, estatus, saldo,             tasa,     fecha,      titular
    ("0000000001", "A", "A", "10002.36",          "0.0850", "20261107", "MARIA HERNANDEZ LOPEZ"),
    ("0000000002", "C", "B", "-1234.56",          "0.0000", "20260101", "SALDO NEGATIVO"),
    ("0000000003", "C", "C", "0.00",              "0.0000", "20251231", "SALDO CERO"),
    ("0000000004", "A", "A", "99999999999.99",    "9.9999", "20261107", "MAXIMOS"),
    ("0000000005", "A", "A", "-99999999999.99",   "0.0001", "20261107", "MINIMO"),
    ("0000000006", "C", "A", "0.05",              "0.0000", "20261107", "NOMBRE | CON BARRA"),
    ("0000000007", "C", "A", "1.00",              "0.0000", "20261107", "PEÑA NÚÑEZ"),
    ("0000000008", "C", "A", "1.00",              "0.0000", "20261107", ""),
    ("9999999999", "A", "A", "7.00",              "0.0100", "20261107", "X" * 50),
]


def leer_salida(linea: str) -> dict:
    """Parser de referencia del formato de CONSCTA (el que usará la API)."""
    numero, tipo, estatus, saldo, tasa, fecha, titular = linea.split("|", 6)
    return {"numero": numero, "tipo": tipo, "estatus": estatus, "saldo": Decimal(saldo),
            "tasa": Decimal(tasa), "fecha": fecha, "titular": titular}


@pytest.fixture(scope="module")
def maestro(tmp_path_factory):
    d = tmp_path_factory.mktemp("conscta")
    for prog in ("CARGACTA", "CONSCTA"):
        r = subprocess.run(["cobc", "-x", "-I", str(COPYBOOKS), "-o", str(d / prog),
                            str(RAIZ / "src" / f"{prog}.cbl")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    regs = [codec.codificar(RC, dict(zip(
        ["CTA-NUMERO", "CTA-TIPO", "CTA-ESTATUS", "CTA-SALDO", "CTA-TASA-ANUAL",
         "CTA-FECHA-ACT", "CTA-TITULAR"], c))) for c in CUENTAS]
    (d / "cuentas.dat").write_bytes(b"".join(regs))
    env = {**os.environ, "DD_CUENTAS": str(d / "cuentas.dat"), "DD_MAESTRO": str(d / "maestro.idx")}
    assert subprocess.run([str(d / "CARGACTA")], env=env, capture_output=True).returncode == 0
    return d


def consultar(maestro, *args, archivo="maestro.idx"):
    env = {**os.environ, "DD_MAESTRO": str(maestro / archivo)}
    return subprocess.run([str(maestro / "CONSCTA"), *args], capture_output=True, text=True, env=env)


# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cuenta", CUENTAS, ids=lambda c: c[0])
def test_cuenta_encontrada(maestro, cuenta):
    numero, tipo, estatus, saldo, tasa, fecha, titular = cuenta
    r = consultar(maestro, numero)
    assert r.returncode == 0, r.stderr
    assert r.stderr == ""
    lineas = r.stdout.splitlines()
    assert len(lineas) == 1 and lineas[0] == lineas[0].rstrip()
    assert leer_salida(lineas[0]) == {
        "numero": numero, "tipo": tipo, "estatus": estatus, "saldo": Decimal(saldo),
        "tasa": Decimal(tasa), "fecha": fecha, "titular": codec.a_ascii(titular),
    }


def test_formato_exacto(maestro):
    assert consultar(maestro, "0000000001").stdout == \
        "0000000001|A|A|10002.36|0.0850|20261107|MARIA HERNANDEZ LOPEZ\n"
    assert consultar(maestro, "0000000002").stdout.split("|")[3] == "-1234.56"
    assert consultar(maestro, "0000000003").stdout.split("|")[3] == "0.00"
    assert consultar(maestro, "0000000006").stdout.split("|")[3] == "0.05"


def test_titular_con_barra_no_rompe_el_parseo(maestro):
    datos = leer_salida(consultar(maestro, "0000000006").stdout.rstrip("\n"))
    assert datos["titular"] == "NOMBRE | CON BARRA" and datos["saldo"] == Decimal("0.05")


def test_no_encontrada(maestro):
    r = consultar(maestro, "0000000099")
    assert r.returncode == 4
    assert r.stdout == ""
    assert "no encontrada" in r.stderr


@pytest.mark.parametrize("args", [[], ["12345"], ["12345678901"], ["00000ABC12"],
                                  ["0000000001", "extra"], ["-000000001"]])
def test_argumento_invalido(maestro, args):
    r = consultar(maestro, *args)
    assert r.returncode == 8
    assert r.stdout == ""
    assert "10 digitos" in r.stderr


def test_maestro_inexistente(maestro):
    r = consultar(maestro, "0000000001", archivo="no-existe.idx")
    assert r.returncode == 12
    assert r.stdout == ""
    assert "FILE STATUS 35" in r.stderr


def test_no_modifica_el_maestro(maestro):
    """Se abre en modo INPUT: consultar no cambia ni un byte."""
    archivo = maestro / "maestro.idx"
    antes = (archivo.read_bytes(), archivo.stat().st_mtime_ns)
    for c in CUENTAS:
        consultar(maestro, c[0])
    consultar(maestro, "0000000099")
    assert (archivo.read_bytes(), archivo.stat().st_mtime_ns) == antes


def test_solo_abre_en_modo_input():
    """Garantía de solo lectura, verificada sobre el fuente.

    En GnuCOBOL con Berkeley DB, abrir en I-O tampoco modifica el archivo si
    no se escribe, e incluso funciona sobre un archivo de solo lectura, así que
    en tiempo de ejecución no se distingue de INPUT. Por eso se revisa el código.
    """
    fuente = (RAIZ / "src" / "CONSCTA.cbl").read_text(encoding="utf-8")
    sentencias = [l.split("*>")[0].strip().upper() for l in fuente.splitlines()
                  if len(l) > 6 and l[6] not in "*/"]
    aperturas = [s for s in sentencias if s.startswith("OPEN ")]
    assert aperturas == ["OPEN INPUT MAESTRO"]
    assert not [s for s in sentencias if s.split()[:1] in (["WRITE"], ["REWRITE"], ["DELETE"])]
