"""Pruebas de VALTRAN: validación de transacciones contra el maestro.

La prueba principal usa el manifiesto esperados.csv del generador: cada
transacción debe terminar en VALIDAS o en RECHAZOS con exactamente el código
que el generador sembró. R04 (saldo insuficiente) debe pasar como válida,
porque lo detecta PROCTRAN.
"""

import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from cobra_data import codec, generador
from cobra_data import copybook as cb

pytestmark = pytest.mark.skipif(shutil.which("cobc") is None, reason="cobc no instalado")

RAIZ = Path(__file__).resolve().parents[2]
COPYBOOKS = RAIZ / "copybooks"
RC = cb.cargar(COPYBOOKS / "CUENTA.cpy")
RT = cb.cargar(COPYBOOKS / "TRANSACCION.cpy")
RR = cb.cargar(COPYBOOKS / "RECHAZO.cpy")
FECHA = "20261115"


@pytest.fixture(scope="module")
def binarios(tmp_path_factory):
    d = tmp_path_factory.mktemp("bin")
    for prog in ("CARGACTA", "VALTRAN"):
        r = subprocess.run(
            ["cobc", "-x", "-I", str(COPYBOOKS), "-o", str(d / prog.lower()),
             str(RAIZ / "src" / f"{prog}.cbl")],
            capture_output=True, text=True,
        )
        assert r.returncode == 0, r.stderr
    return d


def _correr(binarios, tmp_path, cuentas: list[dict], movs: list[bytes], **env_extra):
    (tmp_path / "cuentas.dat").write_bytes(b"".join(codec.codificar(RC, c) for c in cuentas))
    (tmp_path / "movs.dat").write_bytes(b"".join(movs))
    env = {
        **os.environ,
        "DD_CUENTAS": str(tmp_path / "cuentas.dat"),
        "DD_MAESTRO": str(tmp_path / "maestro.idx"),
        "DD_MOVS": str(tmp_path / "movs.dat"),
        "DD_VALIDAS": str(tmp_path / "validas.dat"),
        "DD_RECHAZOS": str(tmp_path / "rechazos.dat"),
        "COBRA_FECHA_PROCESO": FECHA,
        **env_extra,
    }
    carga = subprocess.run([str(binarios / "cargacta")], capture_output=True, text=True, env=env)
    assert carga.returncode in (0, 4), carga.stdout
    return subprocess.run([str(binarios / "valtran")], capture_output=True, text=True, env=env)


def _salidas(tmp_path):
    validas = (tmp_path / "validas.dat").read_bytes()
    rechazos = (tmp_path / "rechazos.dat").read_bytes()
    v = [validas[i : i + 80] for i in range(0, len(validas), 80)]
    r = [rechazos[i : i + 160] for i in range(0, len(rechazos), 160)]
    return v, r


def _id(reg80: bytes) -> str:
    return reg80[:12].decode()


def _cuenta(numero, estatus="A", saldo="1000.00"):
    return {"CTA-NUMERO": numero, "CTA-TITULAR": "PRUEBA", "CTA-TIPO": "C",
            "CTA-SALDO": saldo, "CTA-TASA-ANUAL": "0", "CTA-ESTATUS": estatus,
            "CTA-FECHA-ACT": "20261101"}


def _trn(i, cuenta, tipo="D", importe="10.00", destino="", fecha_hora=FECHA + "120000"):
    return codec.codificar(RT, {
        "TRN-ID": f"T{i:011d}", "TRN-CUENTA": cuenta, "TRN-TIPO": tipo,
        "TRN-IMPORTE": importe, "TRN-CTA-DESTINO": destino, "TRN-FECHA-HORA": fecha_hora,
    })


# ---------------------------------------------------------------------------
# Contra el manifiesto del generador
# ---------------------------------------------------------------------------

def test_coincide_con_esperados_del_generador(binarios, tmp_path):
    res = generador.generar(100, 2000, 42, 15, date(2026, 11, 15))
    movs = [codec.codificar(RT, t) for t in res.transacciones]
    r = _correr(binarios, tmp_path, res.cuentas, movs)
    assert r.returncode == 4, r.stdout

    validas, rechazos = _salidas(tmp_path)
    esperado_rechazo = {e["TRN-ID"]: e["CODIGO-ESPERADO"]
                        for e in res.esperados if e["CODIGO-ESPERADO"] not in ("", "R04")}
    esperado_valida = [e["TRN-ID"] for e in res.esperados
                       if e["CODIGO-ESPERADO"] in ("", "R04")]

    obtenido_rechazo = {_id(x[:80]): x[80:83].decode() for x in rechazos}
    assert obtenido_rechazo == esperado_rechazo

    # Las válidas salen completas, sin modificar y en el orden original
    assert [_id(v) for v in validas] == esperado_valida
    por_id = {t["TRN-ID"]: m for t, m in zip(res.transacciones, movs)}
    assert all(v == por_id[_id(v)] for v in validas)

    # El rechazo conserva la transacción original byte a byte
    assert all(x[:80] == por_id[_id(x[:80])] for x in rechazos)


def test_registro_de_rechazo_completo(binarios, tmp_path):
    movs = [_trn(1, "0000000099")]
    r = _correr(binarios, tmp_path, [_cuenta("0000000001")], movs)
    assert r.returncode == 4
    _, rechazos = _salidas(tmp_path)
    rch = codec.decodificar(RR, rechazos[0])
    assert rch["RCH-CODIGO"] == "R01"
    assert rch["RCH-DESCRIPCION"] == "CUENTA ORIGEN INEXISTENTE"
    assert str(rch["RCH-FECHA-PROCESO"]) == FECHA


# ---------------------------------------------------------------------------
# Casos que el generador no produce
# ---------------------------------------------------------------------------

def test_casos_especificos(binarios, tmp_path):
    cuentas = [_cuenta("0000000001"), _cuenta("0000000002"),
               _cuenta("0000000003", estatus="B"), _cuenta("0000000004", estatus="C")]
    corrupto = bytearray(_trn(9, "0000000001"))
    imp = RT.campo("TRN-IMPORTE")
    corrupto[imp.offset : imp.offset + imp.longitud] = b"\xff" * imp.longitud
    # El codec no deja escribir letras en un campo numérico: se inyectan a mano
    fecha_letras = bytearray(_trn(7, "0000000001"))
    fh = RT.campo("TRN-FECHA-HORA")
    fecha_letras[fh.offset : fh.offset + fh.longitud] = b"2026111A120000"

    movs = [
        _trn(1, "0000000001", "T", destino="0000000002"),          # válida
        _trn(2, "0000000001", "T", destino="0000000003"),          # destino bloqueado
        _trn(3, "0000000001", "T", destino="0000000004"),          # destino cerrado
        _trn(4, "0000000004"),                                     # origen cerrado
        _trn(5, "0000000001", fecha_hora=FECHA + "246000"),        # hora 24
        _trn(6, "0000000001", fecha_hora=FECHA + "126100"),        # minuto 61
        bytes(fecha_letras),                                       # no numérica
        _trn(8, "0000000001", "D", "0.00"),                        # importe cero
        bytes(corrupto),                                           # COMP-3 corrupto
        # Varias fallas a la vez: gana la primera regla (cuenta inexistente)
        _trn(10, "0000000099", "X", "-5.00", fecha_hora="20261399000000"),
        _trn(11, "0000000002", "C", "35.00"),                      # válida (comisión)
    ]
    r = _correr(binarios, tmp_path, cuentas, movs)
    assert r.returncode == 4, r.stdout
    validas, rechazos = _salidas(tmp_path)

    assert [_id(v) for v in validas] == ["T00000000001", "T00000000011"]
    obtenido = {_id(x[:80]): (x[80:83].decode(), x[83:133].decode().strip()) for x in rechazos}
    assert obtenido == {
        "T00000000002": ("R06", "CUENTA DESTINO NO ACTIVA"),
        "T00000000003": ("R06", "CUENTA DESTINO NO ACTIVA"),
        "T00000000004": ("R02", "CUENTA ORIGEN CERRADA"),
        "T00000000005": ("R07", "HORA INVALIDA"),
        "T00000000006": ("R07", "HORA INVALIDA"),
        "T00000000007": ("R07", "FECHA U HORA NO NUMERICA"),
        "T00000000008": ("R03", "IMPORTE CERO O NEGATIVO"),
        "T00000000009": ("R03", "IMPORTE NO NUMERICO"),
        "T00000000010": ("R01", "CUENTA ORIGEN INEXISTENTE"),
    }


def test_sin_rechazos_regresa_cero(binarios, tmp_path):
    r = _correr(binarios, tmp_path, [_cuenta("0000000001")], [_trn(1, "0000000001")])
    assert r.returncode == 0, r.stdout
    validas, rechazos = _salidas(tmp_path)
    assert len(validas) == 1 and rechazos == []


def test_maestro_inexistente_es_error_fatal(binarios, tmp_path):
    (tmp_path / "movs.dat").write_bytes(_trn(1, "0000000001"))
    env = {**os.environ, "DD_MOVS": str(tmp_path / "movs.dat"),
           "DD_MAESTRO": str(tmp_path / "no-existe.idx"),
           "DD_VALIDAS": str(tmp_path / "v.dat"), "DD_RECHAZOS": str(tmp_path / "r.dat"),
           "COBRA_FECHA_PROCESO": FECHA}
    r = subprocess.run([str(binarios / "valtran")], capture_output=True, text=True, env=env)
    assert r.returncode == 12
    assert "OPEN" in r.stdout and "MAESTRO" in r.stdout


def test_fecha_de_proceso_invalida(binarios, tmp_path):
    r = _correr(binarios, tmp_path, [_cuenta("0000000001")], [_trn(1, "0000000001")],
                COBRA_FECHA_PROCESO="20261340")
    assert r.returncode == 12
    assert "fecha de proceso invalida" in r.stdout
