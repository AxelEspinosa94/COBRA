#!/usr/bin/env bash
# =============================================================================
# golden.sh - Pruebas de regresión del batch con archivos golden
#
# Cada escenario es una carpeta tests/fixtures/<escenario>/ con:
#   cuentas.csv         cuentas iniciales (formato de 'generar_datos.py cargar')
#   transacciones.csv   transacciones del día
#   fecha               (opcional) fecha de proceso AAAAMMDD; default 20261107
#
# Para cada escenario se corre CARGACTA + batch_diario.sh en un directorio
# temporal y las salidas se vuelcan a TEXTO, para que un diff se pueda leer:
#   rc.txt         códigos de retorno de la carga y del batch
#   maestro.csv    maestro final (vía LISTMAE)
#   aplicadas.csv  movimientos aplicados, incluidos abonos de interés
#   rechazos.csv   rechazos con la transacción original decodificada
#   cierre.txt     reporte de cierre, tal cual
# y se comparan con tests/golden/<escenario>/. batch.log no se compara
# porque contiene horas.
#
# Uso:
#   scripts/golden.sh                       verifica todos los escenarios
#   scripts/golden.sh verificar dia_normal  verifica uno
#   scripts/golden.sh actualizar [esc...]   regenera los golden (revisar el
#                                           git diff antes de commitear)
#
# Sale con 0 si todo coincide, 1 si algún escenario difiere, 12 si hay un
# error de configuración.
# =============================================================================
set -uo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FIXTURES="$RAIZ/tests/fixtures"
GOLDEN="$RAIZ/tests/golden"
BIN="${COBRA_BIN:-$RAIZ/bin}"
DATOS_PY="python3 $RAIZ/scripts/generar_datos.py"
ARCHIVOS=(rc.txt maestro.csv aplicadas.csv rechazos.csv cierre.txt)

MODO="${1:-verificar}"
[[ $# -gt 0 ]] && shift
case "$MODO" in
  verificar|actualizar) ;;
  -h|--help) sed -n '2,/^# =====/p' "$0" | sed 's/^# \{0,1\}//; /^=====/d'; exit 0 ;;
  *) echo "uso: $0 [verificar|actualizar] [escenario...]" >&2; exit 12 ;;
esac

if [[ $# -gt 0 ]]; then
  ESCENARIOS=("$@")
else
  mapfile -t ESCENARIOS < <(find "$FIXTURES" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort)
fi
if [[ ${#ESCENARIOS[@]} -eq 0 ]]; then
  echo "golden: no hay escenarios en $FIXTURES"
  exit 0
fi

for prog in CARGACTA LISTMAE; do
  [[ -x "$BIN/$prog" ]] || { echo "golden: no existe $BIN/$prog (¿corriste make?)" >&2; exit 12; }
done

TRABAJO="$(mktemp -d)"
trap 'rm -rf "$TRABAJO"' EXIT

# -----------------------------------------------------------------------------
# Corre un escenario y deja sus salidas en texto en el directorio $2
# -----------------------------------------------------------------------------
correr() {
  local esc="$1" out="$2" fix="$FIXTURES/$1" tmp="$TRABAJO/$1"
  local fecha=20261107
  [[ -f "$fix/fecha" ]] && fecha="$(tr -d '[:space:]' < "$fix/fecha")"
  for f in cuentas.csv transacciones.csv; do
    [[ -f "$fix/$f" ]] || { echo "golden: falta $fix/$f" >&2; return 12; }
  done

  mkdir -p "$tmp/datos" "$out"
  # Las fixtures pueden traer datos inválidos a propósito: los avisos de los
  # niveles 88 se ignoran, pero un error de formato sí detiene la prueba.
  $DATOS_PY cargar CUENTA "$fix/cuentas.csv" -o "$tmp/cuentas.dat" >/dev/null 2>"$tmp/cargar.err" \
    && $DATOS_PY cargar TRANSACCION "$fix/transacciones.csv" -o "$tmp/trn.dat" >/dev/null 2>>"$tmp/cargar.err" \
    || { cat "$tmp/cargar.err" >&2; return 12; }

  DD_CUENTAS="$tmp/cuentas.dat" DD_MAESTRO="$tmp/datos/maestro.idx" \
    "$BIN/CARGACTA" >"$tmp/cargacta.out" 2>&1
  local rc_carga=$?

  bash "$RAIZ/scripts/batch_diario.sh" -f "$fecha" -t "$tmp/trn.dat" -d "$tmp/datos" -b "$BIN" \
    >"$tmp/batch.out" 2>&1
  local rc_batch=$?

  printf 'CARGACTA=%s\nBATCH=%s\n' "$rc_carga" "$rc_batch" > "$out/rc.txt"

  local dia="$tmp/datos/$fecha"
  DD_MAESTRO="$tmp/datos/maestro.idx" DD_LISTADO="$tmp/maestro.lst" \
    "$BIN/LISTMAE" >/dev/null
  $DATOS_PY ver CUENTA "$tmp/maestro.lst" --csv > "$out/maestro.csv"

  if [[ -f "$dia/aplicadas.dat" ]]; then
    $DATOS_PY ver TRANSACCION "$dia/aplicadas.dat" --csv > "$out/aplicadas.csv"
  else
    : > "$out/aplicadas.csv"
  fi
  if [[ -f "$dia/rechazos.dat" ]]; then
    $DATOS_PY ver RECHAZO "$dia/rechazos.dat" --csv \
      --expandir RCH-TRANSACCION=TRANSACCION > "$out/rechazos.csv"
  else
    : > "$out/rechazos.csv"
  fi
  if [[ -f "$dia/cierre.txt" ]]; then
    cp "$dia/cierre.txt" "$out/cierre.txt"
  else
    : > "$out/cierre.txt"
  fi
  # Si el batch falló, su salida ayuda a entender por qué
  [[ $rc_batch -gt 4 ]] && sed 's/^/    | /' "$tmp/batch.out" >&2
  return 0
}

# -----------------------------------------------------------------------------
FALLAS=0
for esc in "${ESCENARIOS[@]}"; do
  [[ -d "$FIXTURES/$esc" ]] || { echo "golden: no existe el escenario $esc" >&2; exit 12; }
  obtenido="$TRABAJO/salida/$esc"
  correr "$esc" "$obtenido" || exit $?

  if [[ "$MODO" == actualizar ]]; then
    mkdir -p "$GOLDEN/$esc"
    for f in "${ARCHIVOS[@]}"; do cp "$obtenido/$f" "$GOLDEN/$esc/$f"; done
    echo "  ACTUALIZADO  $esc  -> tests/golden/$esc/"
    continue
  fi

  difieren=()
  for f in "${ARCHIVOS[@]}"; do
    esperado="$GOLDEN/$esc/$f"
    if [[ ! -f "$esperado" ]]; then
      difieren+=("$f (no existe golden; corre 'make golden-batch')")
    elif ! diff -q "$esperado" "$obtenido/$f" >/dev/null; then
      difieren+=("$f")
    fi
  done

  if [[ ${#difieren[@]} -eq 0 ]]; then
    echo "  OK     $esc"
  else
    FALLAS=$((FALLAS + 1))
    echo "  FALLA  $esc"
    for f in "${difieren[@]}"; do
      echo "         difiere: $f"
      nombre="${f%% *}"
      if [[ -f "$GOLDEN/$esc/$nombre" ]]; then
        diff -u --label "esperado: tests/golden/$esc/$nombre" --label "obtenido" \
          "$GOLDEN/$esc/$nombre" "$obtenido/$nombre" | head -40 | sed 's/^/           /'
        n=$(diff "$GOLDEN/$esc/$nombre" "$obtenido/$nombre" | grep -c '^[<>]')
        [[ $n -gt 0 ]] && echo "           ($n línea(s) distintas en total)"
      fi
    done
  fi
done

if [[ "$MODO" == verificar && $FALLAS -gt 0 ]]; then
  echo "golden: $FALLAS escenario(s) con diferencias."
  echo "  Si el cambio es intencional: make golden-batch, revisa 'git diff tests/golden' y commitea."
  exit 1
fi
exit 0
