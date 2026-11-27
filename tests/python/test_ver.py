"""Pruebas del comando 'ver' de generar_datos.py (incluido --expandir)."""

import subprocess
import sys
from pathlib import Path

from cobra_data import codec
from cobra_data import copybook as cb

RAIZ = Path(__file__).resolve().parents[2]
SCRIPT = RAIZ / "scripts" / "generar_datos.py"
RT = cb.cargar(RAIZ / "copybooks" / "TRANSACCION.cpy")
RR = cb.cargar(RAIZ / "copybooks" / "RECHAZO.cpy")


def _ver(*args):
    return subprocess.run([sys.executable, str(SCRIPT), "ver", *map(str, args)],
                          capture_output=True, text=True)


def _rechazo(trn: bytes, codigo="R04") -> bytes:
    reg = bytearray(codec.codificar(RR, {"RCH-CODIGO": codigo, "RCH-DESCRIPCION": "X",
                                         "RCH-FECHA-PROCESO": "20261107"}))
    reg[:80] = trn
    return bytes(reg)


def test_expandir_decodifica_la_transaccion(tmp_path):
    trn = codec.codificar(RT, {"TRN-ID": "T00000000001", "TRN-CUENTA": "0000000001",
                               "TRN-TIPO": "R", "TRN-IMPORTE": "-1234.56",
                               "TRN-FECHA-HORA": "20261107083000"})
    (tmp_path / "r.dat").write_bytes(_rechazo(trn))
    r = _ver("RECHAZO", tmp_path / "r.dat", "--csv", "--expandir", "RCH-TRANSACCION=TRANSACCION")
    assert r.returncode == 0, r.stderr
    encabezado, fila = r.stdout.splitlines()
    assert encabezado.startswith("TRN-ID,TRN-CUENTA,TRN-TIPO,TRN-IMPORTE,")
    assert "RCH-TRANSACCION" not in encabezado
    assert fila == "T00000000001,0000000001,R,-1234.56,,20261107083000,R04,X,20261107"


def test_expandir_tolera_comp3_corrupto(tmp_path):
    trn = bytearray(codec.codificar(RT, {"TRN-ID": "T00000000002", "TRN-CUENTA": "1"}))
    imp = RT.campo("TRN-IMPORTE")
    trn[imp.offset : imp.offset + imp.longitud] = b"\xff" * imp.longitud
    (tmp_path / "r.dat").write_bytes(_rechazo(bytes(trn), "R03"))
    r = _ver("RECHAZO", tmp_path / "r.dat", "--csv", "--expandir", "RCH-TRANSACCION=TRANSACCION")
    assert r.returncode == 0, r.stderr
    assert "<invalido:FFFFFFFFFFFFFF>" in r.stdout


def test_expandir_valida_longitud(tmp_path):
    """Expandir un campo con un copybook de otra longitud es un error claro."""
    (tmp_path / "r.dat").write_bytes(_rechazo(b" " * 80))
    r = _ver("RECHAZO", tmp_path / "r.dat", "--expandir", "RCH-CODIGO=TRANSACCION")
    assert r.returncode != 0
    assert "mide 3 bytes" in r.stderr
