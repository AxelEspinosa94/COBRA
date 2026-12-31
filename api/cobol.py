"""Invocación de los programas COBOL y del orquestador del batch.

Cada invocación se registra como un evento JSON "invocacion_cobol" con el
programa, sus argumentos, el código de retorno y la duración.
"""

from __future__ import annotations

import fcntl
import logging
import os
import signal
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from api.config import Config

log = logging.getLogger("cobra.api")


class TimeoutCobol(Exception):
    def __init__(self, programa: str, segundos: float):
        super().__init__(f"{programa} excedió {segundos:g} s")
        self.programa, self.segundos = programa, segundos


@dataclass
class Resultado:
    rc: int
    stdout: str
    stderr: str
    duracion_ms: float


def _registrar(programa: str, args: list[str], rc: int | None, inicio: float,
               resultado: str, stderr: str = "") -> float:
    duracion = round((time.monotonic() - inicio) * 1000, 1)
    datos = {"programa": programa, "args": args, "rc": rc, "duracion_ms": duracion,
             "resultado": resultado}
    if stderr and resultado != "ok":
        datos["stderr"] = stderr.strip()[-500:]
    nivel = logging.INFO if resultado == "ok" else logging.WARNING
    log.log(nivel, "invocacion_cobol", extra={"datos": datos})
    return duracion


def invocar(programa: str, cmd: list[str], *, timeout: float, env: dict[str, str],
            rc_esperados: tuple[int, ...] = (0,)) -> Resultado:
    """Programas simples (sin hijos), como CONSCTA: subprocess.run con timeout.

    rc_esperados: códigos que son un resultado normal (p. ej. 4 = no
    encontrada en CONSCTA) y se registran como INFO, no como WARNING.
    """
    inicio = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, **env})
    except subprocess.TimeoutExpired:
        _registrar(programa, cmd[1:], None, inicio, "timeout")
        raise TimeoutCobol(programa, timeout) from None
    duracion = _registrar(programa, cmd[1:], p.returncode, inicio,
                          "ok" if p.returncode in rc_esperados else "rc_error", p.stderr)
    return Resultado(p.returncode, p.stdout, p.stderr, duracion)


def invocar_grupo(programa: str, cmd: list[str], *, timeout: float, env: dict[str, str]) -> Resultado:
    """Para el orquestador, que lanza procesos hijos (los programas COBOL).

    Es el mismo patrón que subprocess.run(timeout=...), pero el proceso corre
    en su propio grupo y, si se vence el tiempo, se mata el grupo COMPLETO.
    subprocess.run solo mataría a bash: el programa COBOL que estuviera
    corriendo seguiría vivo y con el candado del batch tomado.
    """
    inicio = time.monotonic()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         env={**os.environ, **env}, start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        _registrar(programa, cmd[1:], None, inicio, "timeout")
        raise TimeoutCobol(programa, timeout) from None
    duracion = _registrar(programa, cmd[1:], p.returncode, inicio,
                          "ok" if p.returncode in (0, 4) else "rc_error", err or out)
    return Resultado(p.returncode, out, err, duracion)


# ---------------------------------------------------------------------------
# Candados (flock, compatibles con el 'flock' de batch_diario.sh)
# ---------------------------------------------------------------------------

@contextmanager
def candado_exclusivo(ruta: Path, bloqueante: bool = True):
    """Toma un flock exclusivo; con bloqueante=False lanza BlockingIOError si
    alguien más lo tiene."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | (0 if bloqueante else fcntl.LOCK_NB))
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def candado_tomado(ruta: Path) -> bool:
    """True si otro proceso tiene el candado (se prueba sin esperar)."""
    if not ruta.exists():
        return False
    try:
        with candado_exclusivo(ruta, bloqueante=False):
            return False
    except BlockingIOError:
        return True


def batch_en_ejecucion(cfg: Config) -> bool:
    return candado_tomado(cfg.candado_batch) or candado_tomado(cfg.candado_api)


# ---------------------------------------------------------------------------
# CONSCTA
# ---------------------------------------------------------------------------

class ErrorConsulta(Exception):
    def __init__(self, rc: int, stderr: str):
        super().__init__(stderr.strip() or f"RC={rc}")
        self.rc, self.stderr = rc, stderr


def maestro_para_consulta(cfg: Config) -> Path:
    """El maestro vivo, o el respaldo del día si hay un batch corriendo.

    Durante el batch el maestro está a medio procesar (CONSCTA puede leerlo,
    no hay bloqueo de lectura). El respaldo del día es exactamente el estado
    al cierre anterior, que es lo que promete el contrato.
    """
    if batch_en_ejecucion(cfg):
        en_curso = sorted(
            (d for d in cfg.datos.iterdir()
             if d.is_dir() and (d / "maestro_ini.idx").exists() and not (d / ".completado").exists()),
            reverse=True,
        )
        if en_curso:
            return en_curso[0] / "maestro_ini.idx"
    return cfg.maestro


def consultar_cuenta(cfg: Config, numero: str) -> dict | None:
    """Ejecuta CONSCTA. None si la cuenta no existe; ErrorConsulta si falla."""
    maestro = maestro_para_consulta(cfg)
    r = invocar("CONSCTA", [str(cfg.bin / "CONSCTA"), numero],
                timeout=cfg.timeout_consulta, env={"DD_MAESTRO": str(maestro)},
                rc_esperados=(0, 4))
    if r.rc == 4:
        return None
    if r.rc != 0:
        raise ErrorConsulta(r.rc, r.stderr)
    return parsear_conscta(r.stdout.rstrip("\n"))


def parsear_conscta(linea: str) -> dict:
    """numero|tipo|estatus|saldo|tasa|fecha|titular (titular al final: puede traer '|')."""
    numero, tipo, estatus, saldo, tasa, fecha, titular = linea.split("|", 6)
    return {
        "numero": numero, "tipo": tipo, "estatus": estatus,
        "saldo": Decimal(saldo), "tasa_anual": Decimal(tasa),
        "fecha_actualizacion": datetime.strptime(fecha, "%Y%m%d").date(),
        "titular": titular,
    }


def version_cobc() -> str:
    try:
        r = subprocess.run(["cobc", "--version"], capture_output=True, text=True, timeout=5)
        return r.stdout.splitlines()[0] if r.returncode == 0 and r.stdout else "desconocida"
    except (OSError, subprocess.TimeoutExpired):
        return "no instalado"


def hoy() -> date:
    return date.today()
