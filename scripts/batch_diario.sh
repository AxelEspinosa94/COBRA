#!/usr/bin/env bash
# =============================================================================
# batch_diario.sh - Orquestador del batch diario de COBRA (equivalente a un JCL)
#
#   Pasos:  VALTRAN -> PROCTRAN -> INTERES -> REPCIERRE
#
#   Antes de tocar el maestro se respalda. Si un paso falla (RC > 4), la
#   cadena se detiene y el maestro se RESTAURA desde el respaldo, así que el
#   día puede volver a correrse limpio. Convención de códigos (como en JCL):
#       0  correcto      4  aviso (p. ej. hubo rechazos): se continúa
#       8+ error: se detiene la cadena
#
#   Cada fecha se procesa UNA sola vez: al terminar se deja una marca. Volver a
#   correr la misma fecha requiere --forzar, que primero restaura el maestro al
#   estado previo a esa corrida (evita abonar intereses dos veces).
#
# Uso:
#   scripts/batch_diario.sh [opciones]
#
#   -f AAAAMMDD   fecha de proceso (default: hoy)
#   -t ARCHIVO    transacciones del día (default: data/entrada/transacciones.dat)
#   -d DIR        directorio de datos (default: data/salida); el maestro es
#                 DIR/maestro.idx y las salidas del día van a DIR/AAAAMMDD/
#   -b DIR        directorio de binarios (default: bin)
#   -F            forzar: volver a procesar una fecha ya completada
#   -h            ayuda
#
# Código de salida: el mayor RC de los pasos (0 o 4 = día cerrado), o el RC
# del paso que falló. 8 = fecha ya procesada / batch en ejecución, 12 = error
# de configuración (archivo o binario faltante).
# =============================================================================
set -uo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

FECHA="$(date +%Y%m%d)"
TRANSACCIONES="$RAIZ/data/entrada/transacciones.dat"
DATOS="$RAIZ/data/salida"
BIN="$RAIZ/bin"
FORZAR=0

uso() { sed -n '2,/^# =====/p' "$0" | sed 's/^# \{0,1\}//; /^=====/d'; }

while getopts "f:t:d:b:Fh" opt; do
  case "$opt" in
    f) FECHA="$OPTARG" ;;
    t) TRANSACCIONES="$OPTARG" ;;
    d) DATOS="$OPTARG" ;;
    b) BIN="$OPTARG" ;;
    F) FORZAR=1 ;;
    h) uso; exit 0 ;;
    *) uso >&2; exit 12 ;;
  esac
done

# ---------------------------------------------------------------------------
# Rutas del día
# ---------------------------------------------------------------------------
MAESTRO="$DATOS/maestro.idx"
DIA="$DATOS/$FECHA"
RESPALDO="$DIA/maestro_ini.idx"
MARCA="$DIA/.completado"
LOG="$DIA/batch.log"
CANDADO="$DATOS/.batch.lock"

ts() { date "+%Y-%m-%d %H:%M:%S"; }

# Antes de crear el directorio del día, los mensajes solo van a la terminal
log() { echo "$(ts) $*" | if [[ -d "$DIA" ]]; then tee -a "$LOG"; else cat; fi; }
falla_config() { log "ERROR: $*"; exit 12; }

# ---------------------------------------------------------------------------
# Validaciones previas: no se toca nada si algo falta
# ---------------------------------------------------------------------------
[[ "$FECHA" =~ ^[0-9]{8}$ ]] && date -d "$FECHA" >/dev/null 2>&1 \
  || falla_config "fecha de proceso inválida: '$FECHA' (se espera AAAAMMDD)"
[[ -f "$MAESTRO" ]]       || falla_config "no existe el maestro $MAESTRO (¿corriste CARGACTA?)"
[[ -f "$TRANSACCIONES" ]] || falla_config "no existe el archivo de transacciones $TRANSACCIONES"
for prog in VALTRAN PROCTRAN INTERES REPCIERRE; do
  [[ -x "$BIN/$prog" ]] || falla_config "no existe $BIN/$prog (¿corriste make?)"
done
[[ -f "$BIN/CALCINT.so" ]] || falla_config "no existe el módulo $BIN/CALCINT.so (¿corriste make?)"

# Un solo batch a la vez sobre el mismo maestro
mkdir -p "$DATOS"
exec 9>"$CANDADO"
flock -n 9 || { log "ERROR: ya hay un batch en ejecución sobre $DATOS"; exit 8; }

if [[ -f "$MARCA" ]]; then
  if [[ $FORZAR -eq 0 ]]; then
    log "ERROR: la fecha $FECHA ya fue procesada ($(cat "$MARCA")). Usa -F para reprocesarla."
    exit 8
  fi
  log "AVISO: reprocesando $FECHA (-F): se restaura el maestro al inicio de esa corrida"
  cp "$RESPALDO" "$MAESTRO" || falla_config "no se pudo restaurar $RESPALDO"
  rm -f "$MARCA"
elif [[ -f "$RESPALDO" ]]; then
  # Hay respaldo pero no marca: una corrida previa no terminó (falló o se
  # interrumpió). El maestro pudo quedar a medias: se vuelve al respaldo,
  # que es la foto del inicio del día, en lugar de sobrescribirlo.
  log "AVISO: corrida previa de $FECHA incompleta; se restaura el maestro desde su respaldo"
  cp "$RESPALDO" "$MAESTRO" || falla_config "no se pudo restaurar $RESPALDO"
fi

# ---------------------------------------------------------------------------
# Preparación del día
# ---------------------------------------------------------------------------
mkdir -p "$DIA"
: > "$LOG"
log "===== COBRA batch diario - fecha de proceso $FECHA ====="
log "Maestro       : $MAESTRO"
log "Transacciones : $TRANSACCIONES"
log "Salidas       : $DIA"

# El respaldo se toma solo la primera vez: en un reintento o un -F, el que ya
# existe es la foto correcta del inicio del día.
if [[ ! -f "$RESPALDO" ]]; then
  cp "$MAESTRO" "$RESPALDO" || falla_config "no se pudo respaldar el maestro"
  log "Respaldo del maestro: $RESPALDO"
else
  log "Respaldo del maestro (existente): $RESPALDO"
fi

export COBRA_FECHA_PROCESO="$FECHA"
export COB_LIBRARY_PATH="$BIN"
export DD_MAESTRO="$MAESTRO"
export DD_MAESTROINI="$RESPALDO"
export DD_MOVS="$TRANSACCIONES"
export DD_VALIDAS="$DIA/validas.dat"
export DD_RECHAZOS="$DIA/rechazos.dat"
export DD_APLICADAS="$DIA/aplicadas.dat"
export DD_REPORTE="$DIA/cierre.txt"

# Las salidas de una corrida anterior fallida no deben mezclarse
rm -f "$DD_VALIDAS" "$DD_RECHAZOS" "$DD_APLICADAS" "$DD_REPORTE"

# ---------------------------------------------------------------------------
# Ejecución
# ---------------------------------------------------------------------------
RC_MAX=0

restaurar() {
  if cp "$RESPALDO" "$MAESTRO"; then
    log "Maestro RESTAURADO desde el respaldo: el día puede volver a correrse"
  else
    log "ERROR CRÍTICO: no se pudo restaurar el maestro desde $RESPALDO"
  fi
}

paso() {
  local nombre="$1" inicio fin rc
  inicio=$(date +%s)
  log "----- $nombre: inicio"
  "$BIN/$nombre" 2>&1 | sed 's/^/    /' | tee -a "$LOG"
  rc=${PIPESTATUS[0]}
  fin=$(date +%s)
  log "----- $nombre: fin  RC=$rc  ($((fin - inicio)) s)"
  (( rc > RC_MAX )) && RC_MAX=$rc
  if (( rc > 4 )); then
    log "ERROR: $nombre terminó con RC=$rc; se detiene la cadena"
    restaurar
    log "===== Batch ABORTADO (RC=$rc) ====="
    exit "$rc"
  fi
}

paso VALTRAN
paso PROCTRAN
paso INTERES
paso REPCIERRE

echo "$(ts) RC=$RC_MAX" > "$MARCA"
log "===== Batch COMPLETADO (RC=$RC_MAX) - reporte: $DD_REPORTE ====="
exit "$RC_MAX"
