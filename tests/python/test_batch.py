"""Pruebas del orquestador scripts/batch_diario.sh."""

import os
import shutil
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from cobra_data import codec, generador
from cobra_data import copybook as cb

pytestmark = pytest.mark.skipif(
    shutil.which("cobc") is None or shutil.which("flock") is None,
    reason="requiere cobc y flock",
)

RAIZ = Path(__file__).resolve().parents[2]
COPYBOOKS = RAIZ / "copybooks"
SCRIPT = RAIZ / "scripts" / "batch_diario.sh"
RC = cb.cargar(COPYBOOKS / "CUENTA.cpy")
RT = cb.cargar(COPYBOOKS / "TRANSACCION.cpy")
FECHA = "20261118"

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
               DISPLAY CTA-NUMERO "|" WS-SALDO
               READ MAESTRO NEXT
           END-PERFORM
           CLOSE MAESTRO
           STOP RUN.
"""


@pytest.fixture(scope="module")
def binarios(tmp_path_factory):
    d = tmp_path_factory.mktemp("bin")
    (d / "LEEMAE.cbl").write_text(LECTOR)
    trabajos = [("-x", RAIZ / "src" / f"{p}.cbl", d / p)
                for p in ("CARGACTA", "VALTRAN", "PROCTRAN", "INTERES", "REPCIERRE")]
    trabajos += [("-m", RAIZ / "src" / "CALCINT.cbl", d / "CALCINT.so"),
                 ("-x", d / "LEEMAE.cbl", d / "leemae")]
    for modo, fuente, salida in trabajos:
        r = subprocess.run(["cobc", modo, "-I", str(COPYBOOKS), "-o", str(salida), str(fuente)],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    return d


@pytest.fixture
def entorno(binarios, tmp_path):
    """Maestro cargado y transacciones del día en un directorio limpio."""
    res = generador.generar(40, 300, 11, 12, date(2026, 11, 18))
    datos = tmp_path / "datos"
    datos.mkdir()
    (tmp_path / "cuentas.dat").write_bytes(b"".join(codec.codificar(RC, c) for c in res.cuentas))
    (tmp_path / "trn.dat").write_bytes(b"".join(codec.codificar(RT, t) for t in res.transacciones))
    env = {**os.environ, "DD_CUENTAS": str(tmp_path / "cuentas.dat"),
           "DD_MAESTRO": str(datos / "maestro.idx")}
    assert subprocess.run([str(binarios / "CARGACTA")], env=env, capture_output=True).returncode == 0
    return {"tmp": tmp_path, "datos": datos, "bin": binarios, "trn": tmp_path / "trn.dat"}


def batch(e, *extra, bin_dir=None):
    cmd = ["bash", str(SCRIPT), "-f", FECHA, "-t", str(e["trn"]), "-d", str(e["datos"]),
           "-b", str(bin_dir or e["bin"]), *extra]
    return subprocess.run(cmd, capture_output=True, text=True)


def saldos(e) -> dict[str, Decimal]:
    r = subprocess.run([str(e["bin"] / "leemae")], capture_output=True, text=True, check=True,
                       env={**os.environ, "DD_MAESTRO": str(e["datos"] / "maestro.idx")})
    return {n: Decimal(s) for n, s in (l.split("|") for l in r.stdout.splitlines())}


def dia(e) -> Path:
    return e["datos"] / FECHA


# ---------------------------------------------------------------------------

def test_corrida_completa(entorno):
    antes = saldos(entorno)
    r = batch(entorno)
    assert r.returncode == 4, r.stdout          # hubo rechazos: aviso, no error
    d = dia(entorno)
    for f in ("validas.dat", "rechazos.dat", "aplicadas.dat", "cierre.txt",
              "maestro_ini.idx", "batch.log", ".completado"):
        assert (d / f).exists(), f

    log = (d / "batch.log").read_text()
    pasos = ["VALTRAN", "PROCTRAN", "INTERES", "REPCIERRE"]
    posiciones = [log.index(f"----- {p}: inicio") for p in pasos]
    assert posiciones == sorted(posiciones)                    # en orden
    for p in pasos:
        assert f"----- {p}: fin  RC=" in log
    assert "Batch COMPLETADO (RC=4)" in log
    assert "CUADRE: OK" in (d / "cierre.txt").read_text()
    assert saldos(entorno) != antes                            # el maestro avanzó


def test_misma_fecha_dos_veces_se_rechaza(entorno):
    batch(entorno)
    despues = saldos(entorno)
    r = batch(entorno)
    assert r.returncode == 8
    assert "ya fue procesada" in r.stdout
    assert saldos(entorno) == despues                          # no se abonó dos veces


def test_forzar_reprocesa_desde_el_respaldo(entorno):
    batch(entorno)
    primera = saldos(entorno)
    reporte1 = (dia(entorno) / "cierre.txt").read_text()
    r = batch(entorno, "-F")
    assert r.returncode == 4, r.stdout
    assert "reprocesando" in r.stdout
    assert saldos(entorno) == primera                          # idempotente
    assert (dia(entorno) / "cierre.txt").read_text() == reporte1


def test_falla_a_la_mitad_restaura_y_permite_reintentar(entorno, tmp_path):
    antes = saldos(entorno)
    roto = tmp_path / "bin-roto"
    shutil.copytree(entorno["bin"], roto)
    (roto / "CALCINT.so").unlink()
    (roto / "CALCINT.so").write_bytes(b"no es un modulo")     # INTERES falla con RC 12

    r = batch(entorno, bin_dir=roto)
    assert r.returncode == 12, r.stdout
    log = (dia(entorno) / "batch.log").read_text()
    assert "----- PROCTRAN: fin  RC=4" in log                  # PROCTRAN sí corrió...
    assert "INTERES terminó con RC=12" in log
    assert "REPCIERRE" not in log                              # ...REPCIERRE no
    assert "Maestro RESTAURADO" in log
    assert saldos(entorno) == antes                            # nada a medias
    assert not (dia(entorno) / ".completado").exists()

    # Corregido el problema, el mismo día corre sin -F y queda igual que
    # una corrida limpia
    r = batch(entorno)
    assert r.returncode == 4, r.stdout
    assert "corrida previa de 20261118 incompleta" in r.stdout


def test_interrupcion_sin_restaurar(entorno):
    """Simula un kill a la mitad: maestro alterado, respaldo sin marca."""
    antes = saldos(entorno)
    d = dia(entorno)
    d.mkdir()
    shutil.copy(entorno["datos"] / "maestro.idx", d / "maestro_ini.idx")
    # "a medias": se aplica PROCTRAN a mano sobre el maestro
    env = {**os.environ, "COBRA_FECHA_PROCESO": FECHA, "DD_MOVS": str(entorno["trn"]),
           "DD_MAESTRO": str(entorno["datos"] / "maestro.idx"),
           "DD_VALIDAS": str(d / "validas.dat"), "DD_RECHAZOS": str(d / "rechazos.dat"),
           "DD_APLICADAS": str(d / "aplicadas.dat")}
    subprocess.run([str(entorno["bin"] / "VALTRAN")], env=env, capture_output=True)
    subprocess.run([str(entorno["bin"] / "PROCTRAN")], env=env, capture_output=True)
    assert saldos(entorno) != antes

    r = batch(entorno)
    assert r.returncode == 4, r.stdout
    # El resultado debe ser el de UNA sola aplicación del día
    limpio_dir = entorno["tmp"] / "limpio"
    shutil.copytree(entorno["datos"], limpio_dir)
    shutil.rmtree(limpio_dir / FECHA)
    shutil.copy(d / "maestro_ini.idx", limpio_dir / "maestro.idx")
    limpio = dict(entorno, datos=limpio_dir)
    assert batch(limpio).returncode == 4
    assert saldos(entorno) == saldos(limpio)


@pytest.mark.parametrize("quitar,mensaje", [
    ("maestro", "no existe el maestro"),
    ("transacciones", "no existe el archivo de transacciones"),
    ("binario", "no existe"),
])
def test_configuracion_incompleta_no_toca_nada(entorno, tmp_path, quitar, mensaje):
    bin_dir = entorno["bin"]
    if quitar == "maestro":
        (entorno["datos"] / "maestro.idx").unlink()
    elif quitar == "transacciones":
        entorno["trn"].unlink()
    else:
        bin_dir = tmp_path / "bin-incompleto"
        shutil.copytree(entorno["bin"], bin_dir)
        (bin_dir / "REPCIERRE").unlink()
    r = batch(entorno, bin_dir=bin_dir)
    assert r.returncode == 12
    assert mensaje in r.stdout
    assert not dia(entorno).exists()


def test_fecha_invalida(entorno):
    r = subprocess.run(["bash", str(SCRIPT), "-f", "20261340", "-d", str(entorno["datos"])],
                       capture_output=True, text=True)
    assert r.returncode == 12
    assert "fecha de proceso inválida" in r.stdout


def test_dos_batch_a_la_vez(entorno):
    candado = entorno["datos"] / ".batch.lock"
    with subprocess.Popen(["flock", str(candado), "sleep", "5"]) as ocupado:
        try:
            for _ in range(50):          # espera a que el otro tome el candado
                if subprocess.run(["flock", "-n", str(candado), "true"]).returncode:
                    break
            r = batch(entorno)
            assert r.returncode == 8
            assert "ya hay un batch en ejecución" in r.stdout
        finally:
            ocupado.kill()
