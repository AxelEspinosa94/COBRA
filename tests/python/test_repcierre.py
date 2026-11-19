"""Pruebas de REPCIERRE: reporte de cierre diario.

Se corre el batch completo (CARGACTA, VALTRAN, PROCTRAN, INTERES, REPCIERRE),
se parsea el reporte de texto y se compara contra una simulación en Python.
"""

import os
import re
import shutil
import subprocess
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from cobra_data import codec, generador
from cobra_data import copybook as cb

pytestmark = pytest.mark.skipif(shutil.which("cobc") is None, reason="cobc no instalado")

RAIZ = Path(__file__).resolve().parents[2]
COPYBOOKS = RAIZ / "copybooks"
RC = cb.cargar(COPYBOOKS / "CUENTA.cpy")
RT = cb.cargar(COPYBOOKS / "TRANSACCION.cpy")
FECHA = "20261118"
PROGRAMAS = ("CARGACTA", "VALTRAN", "PROCTRAN", "INTERES", "REPCIERRE")


@pytest.fixture(scope="module")
def binarios(tmp_path_factory):
    d = tmp_path_factory.mktemp("bin")
    trabajos = [("-x", p, d / p.lower()) for p in PROGRAMAS] + [("-m", "CALCINT", d / "CALCINT.so")]
    for modo, prog, salida in trabajos:
        r = subprocess.run(["cobc", modo, "-I", str(COPYBOOKS), "-o", str(salida),
                            str(RAIZ / "src" / f"{prog}.cbl")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    return d


def _env(binarios, tmp_path, **extra):
    env = {**os.environ, "COBRA_FECHA_PROCESO": FECHA, "COB_LIBRARY_PATH": str(binarios),
           "DD_MAESTRO": str(tmp_path / "maestro.idx"),
           "DD_MAESTROINI": str(tmp_path / "maestro_ini.idx"),
           "DD_REPORTE": str(tmp_path / "cierre.txt")}
    for n in ("CUENTAS", "MOVS", "VALIDAS", "RECHAZOS", "APLICADAS"):
        env[f"DD_{n}"] = str(tmp_path / f"{n.lower()}.dat")
    env.update(extra)
    return env


def _run(binarios, prog, env):
    return subprocess.run([str(binarios / prog)], capture_output=True, text=True, env=env)


def _batch(binarios, tmp_path, cuentas, transacciones, **extra):
    env = _env(binarios, tmp_path, **extra)
    (tmp_path / "cuentas.dat").write_bytes(b"".join(codec.codificar(RC, c) for c in cuentas))
    (tmp_path / "movs.dat").write_bytes(b"".join(codec.codificar(RT, t) for t in transacciones))
    assert _run(binarios, "cargacta", env).returncode in (0, 4)
    shutil.copy(tmp_path / "maestro.idx", tmp_path / "maestro_ini.idx")   # respaldo
    for prog in ("valtran", "proctran", "interes"):
        assert _run(binarios, prog, env).returncode in (0, 4), prog
    return _run(binarios, "repcierre", env)


# ---------------------------------------------------------------------------
# Parseo del reporte
# ---------------------------------------------------------------------------

def _importe(texto: str) -> Decimal:
    t = texto.strip().replace(",", "")
    return -Decimal(t[:-1]) if t.endswith("-") else Decimal(t)


def _paginas(texto: str) -> list[list[str]]:
    return [p.strip("\n").split("\n") for p in texto.split("\f")]


def _detalles(texto: str):
    """(grupo, cuenta, inicial, movimiento, interes, final, marca) por renglón."""
    filas, grupo = [], None
    for linea in texto.split("\n"):
        m = re.match(r"TIPO DE CUENTA: (\w[\w ]*?)(?: \(CONTINUACION\))?$", linea)
        if m:
            grupo = m.group(1)
            continue
        if re.match(r"\d{10} ", linea) or linea.startswith("?"):
            campos = [linea[33:56], linea[58:81], linea[83:106], linea[108:131]]
            filas.append((grupo, linea[:10], *map(_importe, campos), linea[131:132] or " "))
    return filas


def _renglon_total(texto: str, etiqueta: str):
    for linea in texto.split("\n"):
        if linea.startswith(etiqueta):
            return [_importe(linea[c : c + 23]) for c in (33, 58, 83, 108)]
    raise AssertionError(etiqueta)


def _rechazos(texto: str) -> dict[str, tuple[int, Decimal]]:
    salida = {}
    for linea in texto.split("\n"):
        m = re.match(r"  (R0\d|TOTAL)\s", linea)
        if m:
            salida[m.group(1)] = (int(linea[45:56].replace(",", "")), _importe(linea[58:81]))
    return salida


# ---------------------------------------------------------------------------

def _simular(res):
    """Saldo inicial, movimiento neto, interés y saldo final por cuenta."""
    ini = {c["CTA-NUMERO"]: c["CTA-SALDO"] for c in res.cuentas}
    mov = dict.fromkeys(ini, Decimal(0))
    for t, e in zip(res.transacciones, res.esperados):
        if e["CODIGO-ESPERADO"]:
            continue
        imp, cta = t["TRN-IMPORTE"], t["TRN-CUENTA"]
        mov[cta] += imp if t["TRN-TIPO"] == "D" else -imp
        if t["TRN-TIPO"] == "T":
            mov[t["TRN-CTA-DESTINO"]] += imp
    intereses = {}
    for c in res.cuentas:
        n, saldo = c["CTA-NUMERO"], ini[c["CTA-NUMERO"]] + mov[c["CTA-NUMERO"]]
        i = Decimal(0)
        if c["CTA-TIPO"] == "A" and c["CTA-ESTATUS"] == "A" and saldo > 0:
            i = (saldo * c["CTA-TASA-ANUAL"] / 360).quantize(Decimal("0.01"), ROUND_HALF_UP)
        intereses[n] = i
    return ini, mov, intereses


def test_reporte_completo(binarios, tmp_path):
    res = generador.generar(120, 2500, 7, 12, date(2026, 11, 18))
    r = _batch(binarios, tmp_path, res.cuentas, res.transacciones)
    assert r.returncode == 0, r.stdout
    texto = (tmp_path / "cierre.txt").read_text()

    ini, mov, inte = _simular(res)
    tipo = {c["CTA-NUMERO"]: c["CTA-TIPO"] for c in res.cuentas}
    filas = _detalles(texto)
    assert len(filas) == len(res.cuentas)

    for grupo, n, i, m, it, f, marca in filas:
        assert grupo == {"A": "AHORRO", "C": "CHEQUES"}[tipo[n]]
        assert (i, m, it, f) == (ini[n], mov[n], inte[n], ini[n] + mov[n] + inte[n]), n
        assert marca == " "

    # Orden: AHORRO antes que CHEQUES y por número de cuenta dentro del grupo
    assert [(g, n) for g, n, *_ in filas] == sorted((g, n) for g, n, *_ in filas)

    # Subtotales y total general
    for nombre, letra in (("AHORRO", "A"), ("CHEQUES", "C")):
        cuentas = [n for n in ini if tipo[n] == letra]
        esperado = [sum(d[n] for n in cuentas) for d in (ini, mov, inte)]
        esperado.append(sum(esperado))
        assert _renglon_total(texto, f"SUBTOTAL {nombre} ({len(cuentas)})") == esperado
    tot = _renglon_total(texto, f"TOTAL GENERAL ({len(ini)})")
    assert tot[0] + tot[1] + tot[2] == tot[3]

    # Rechazos por código = manifiesto del generador
    rch = _rechazos(texto)
    for k in range(1, 8):
        codigo = f"R0{k}"
        cantidad = sum(1 for e in res.esperados if e["CODIGO-ESPERADO"] == codigo)
        assert rch[codigo][0] == cantidad, codigo
    assert rch["TOTAL"][0] == sum(1 for e in res.esperados if e["CODIGO-ESPERADO"])

    assert "CUADRE: OK" in texto
    assert not list(tmp_path.glob("*.tmp")), "el archivo de trabajo no se borró"


def test_paginacion(binarios, tmp_path):
    res = generador.generar(60, 200, 3, 10, date(2026, 11, 18))
    r = _batch(binarios, tmp_path, res.cuentas, res.transacciones, COBRA_LINEAS_PAGINA="15")
    assert r.returncode == 0, r.stdout
    paginas = _paginas((tmp_path / "cierre.txt").read_text())
    assert len(paginas) > 5

    for k, pag in enumerate(paginas, start=1):
        assert len(pag) <= 15, (k, len(pag))
        assert pag[0].startswith("COBRA - BANCO DEMO")
        assert pag[0].endswith(f"PAGINA: {k:>4}")
        assert pag[1].startswith("FECHA DE PROCESO: 2026-11-18")
        assert pag[3].startswith("CUENTA     TITULAR")
        assert all(len(l) <= 132 for l in pag)
        # Si la página arranca a mitad de un grupo, se indica la continuación
        if k > 1 and re.match(r"\d{10} ", pag[5]):
            pytest.fail(f"página {k} empieza con detalle sin indicar el tipo")


def test_no_cuadra_marca_y_rc16(binarios, tmp_path):
    """Maestro final alterado sin movimientos que lo expliquen."""
    env = _env(binarios, tmp_path)
    cuentas = [{"CTA-NUMERO": f"000000000{i}", "CTA-TITULAR": "X", "CTA-TIPO": "C",
                "CTA-SALDO": "100.00", "CTA-TASA-ANUAL": "0", "CTA-ESTATUS": "A",
                "CTA-FECHA-ACT": "20260101"} for i in (1, 2)]
    (tmp_path / "cuentas.dat").write_bytes(b"".join(codec.codificar(RC, c) for c in cuentas))
    _run(binarios, "cargacta", env)
    shutil.copy(tmp_path / "maestro.idx", tmp_path / "maestro_ini.idx")
    cuentas[1]["CTA-SALDO"] = "150.00"     # alguien tocó el saldo "por fuera"
    (tmp_path / "cuentas.dat").write_bytes(b"".join(codec.codificar(RC, c) for c in cuentas))
    _run(binarios, "cargacta", env)

    r = _run(binarios, "repcierre", env)
    assert r.returncode == 16, r.stdout
    texto = (tmp_path / "cierre.txt").read_text()
    marcas = {n: m for _, n, *_, m in _detalles(texto)}
    assert marcas == {"0000000001": " ", "0000000002": "*"}
    assert "CUADRE: NO CUADRA  (1 cuenta(s) marcadas con *)" in texto


def test_movimiento_sin_cuenta(binarios, tmp_path):
    """Un movimiento de una cuenta que no está en el maestro no se pierde."""
    env = _env(binarios, tmp_path)
    c = {"CTA-NUMERO": "0000000001", "CTA-TITULAR": "X", "CTA-TIPO": "C", "CTA-SALDO": "100.00",
         "CTA-TASA-ANUAL": "0", "CTA-ESTATUS": "A", "CTA-FECHA-ACT": "20260101"}
    (tmp_path / "cuentas.dat").write_bytes(codec.codificar(RC, c))
    _run(binarios, "cargacta", env)
    shutil.copy(tmp_path / "maestro.idx", tmp_path / "maestro_ini.idx")
    (tmp_path / "aplicadas.dat").write_bytes(codec.codificar(RT, {
        "TRN-ID": "T00000000001", "TRN-CUENTA": "0000000999", "TRN-TIPO": "D",
        "TRN-IMPORTE": "25.00", "TRN-FECHA-HORA": FECHA + "120000"}))

    r = _run(binarios, "repcierre", env)
    assert r.returncode == 16
    texto = (tmp_path / "cierre.txt").read_text()
    assert "TIPO DE CUENTA: SIN MAESTRO" in texto
    huerfana = [f for f in _detalles(texto) if f[1] == "0000000999"]
    assert huerfana == [("SIN MAESTRO", "0000000999", Decimal(0), Decimal("25.00"),
                         Decimal(0), Decimal(0), "*")]


def test_dia_sin_movimientos(binarios, tmp_path):
    """Sin APLICADAS ni RECHAZOS (ambos opcionales): todo en cero y cuadra."""
    r = _batch(binarios, tmp_path,
               [{"CTA-NUMERO": "0000000001", "CTA-TITULAR": "X", "CTA-TIPO": "C",
                 "CTA-SALDO": "100.00", "CTA-TASA-ANUAL": "0", "CTA-ESTATUS": "A",
                 "CTA-FECHA-ACT": "20260101"}], [])
    assert r.returncode == 0, r.stdout
    texto = (tmp_path / "cierre.txt").read_text()
    assert _rechazos(texto)["TOTAL"] == (0, Decimal(0))
    assert "CUADRE: OK" in texto
