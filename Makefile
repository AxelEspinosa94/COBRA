# =============================================================================
# COBRA - Makefile
#
#   make              compila todo (lint + programas + módulos)
#   make info         muestra qué se detectó como ejecutable y como módulo
#   make lint         revisa el formato fijo de .cbl y .cpy
#   make run PROG=X   ejecuta bin/X        (default: DEMO)
#   make test         golden de programas (tests/golden/*.out) y del batch
#                     completo por escenario (tests/fixtures/<escenario>/)
#   make test ESCENARIO=x       solo ese escenario del batch
#   make golden PROG=X          guarda la salida actual de X como esperada
#   make golden-batch [ESCENARIO=x]  regenera los golden del batch
#   make test-py      pruebas de Python (copybooks, codec, generador, interop)
#   make datos        genera datos de prueba en data/entrada/ (semilla fija)
#   make maestro      carga data/entrada/cuentas.dat al maestro indexado
#   make respaldo     copia el maestro a maestro_ini.idx (antes de validar)
#   make validar      valida data/entrada/transacciones.dat contra el maestro
#   make aplicar      aplica las transacciones válidas al maestro
#   make interes      abona el interés diario (actual/360) a cuentas de ahorro
#   make reporte      genera data/salida/cierre.txt (132 columnas)
#   make consulta CUENTA=X  consulta una cuenta del maestro (CONSCTA)
#   make api          levanta la API en http://localhost:8000 (docs en /docs)
#   make batch        batch diario completo con respaldo y bitácora
#                     (data/salida/AAAAMMDD/). Requiere make maestro.
#   make clean        borra binarios y temporales
#   make DEBUG=1      compila con chequeos en tiempo de ejecución (-debug -g)
#
# Convención:
#   - Todo src/*.cbl se compila como ejecutable (cobc -x) ...
#   - ... excepto los subprogramas (PROCEDURE DIVISION USING), que se
#     compilan como módulos llamables con CALL (cobc -m -> bin/NOMBRE.so)
# =============================================================================

SRC_DIR   := src
COPY_DIR  := copybooks
BIN_DIR   := bin
GOLDEN    := tests/golden

# Subprogramas llamables: se detectan solos. Un programa es módulo si su
# PROCEDURE DIVISION recibe parámetros (USING). Se ignoran comentarios.
#   make MODULOS_EXTRA="X Y"   fuerza otros como módulo
#   make MODULOS="X Y"         reemplaza la detección por completo
MODULOS   ?= $(basename $(notdir $(shell grep -lE \
               '^.{6} .*PROCEDURE[[:space:]]+DIVISION[[:space:]]+USING' \
               $(SRC_DIR)/*.cbl 2>/dev/null)))
MODULOS   += $(MODULOS_EXTRA)

COBC      := cobc
COBFLAGS  := -fixed -Wall -Wcolumn-overflow -Werror -I $(COPY_DIR)
ifeq ($(DEBUG),1)
  COBFLAGS += -debug -g
endif

# Flags que cobc pasa a gcc. El default de Ubuntu agrega -D_FORTIFY_SOURCE=2,
# que choca con el de gcc y ensucia la salida con un warning inofensivo.
export COB_CFLAGS ?= -pipe -finline-functions

# Los CALL dinámicos buscan los .so en esta ruta
export COB_LIBRARY_PATH := $(abspath $(BIN_DIR))

# -----------------------------------------------------------------------------
FUENTES     := $(wildcard $(SRC_DIR)/*.cbl)
COPYBOOKS   := $(wildcard $(COPY_DIR)/*.cpy)
PROGRAMAS   := $(basename $(notdir $(FUENTES)))
EJECUTABLES := $(filter-out $(MODULOS),$(PROGRAMAS))

BIN_EXE     := $(addprefix $(BIN_DIR)/,$(EJECUTABLES))
BIN_MOD     := $(addprefix $(BIN_DIR)/,$(addsuffix .so,$(MODULOS)))

PROG ?= DEMO

# Fecha de proceso de los datos de ejemplo y del batch
FECHA_PROCESO ?= 20261107

.PHONY: all info lint run test test-py datos maestro respaldo validar aplicar interes reporte batch consulta api golden golden-batch clean

all: lint $(BIN_MOD) $(BIN_EXE)

info:
	@echo "cobc         : $$($(COBC) --version | head -1)"
	@echo "Ejecutables  : $(or $(EJECUTABLES),(ninguno))"
	@echo "Módulos      : $(or $(strip $(MODULOS)),(ninguno))"
	@echo "Copybooks    : $(or $(notdir $(COPYBOOKS)),(ninguno))"
	@echo "Flags        : $(COBFLAGS)"

lint:
	@bash scripts/lint_cobol.sh $(FUENTES) $(COPYBOOKS)

# Ejecutables. Dependen de todos los copybooks: si cambia uno, se recompila.
$(BIN_DIR)/%: $(SRC_DIR)/%.cbl $(COPYBOOKS) | $(BIN_DIR)
	$(COBC) -x $(COBFLAGS) -o $@ $<

# Módulos llamables
$(BIN_DIR)/%.so: $(SRC_DIR)/%.cbl $(COPYBOOKS) | $(BIN_DIR)
	$(COBC) -m $(COBFLAGS) -o $@ $<

$(BIN_DIR):
	@mkdir -p $@

run: all
	@./$(BIN_DIR)/$(PROG)

# Para cada tests/golden/NOMBRE.out: ejecuta bin/NOMBRE y compara la salida
test: all
	@fallas=0; \
	for esperado in $(GOLDEN)/*.out; do \
	  [ -e "$$esperado" ] || { echo "test: no hay archivos en $(GOLDEN)/"; exit 0; }; \
	  prog=$$(basename "$$esperado" .out); \
	  if ./$(BIN_DIR)/$$prog | diff -u "$$esperado" - > /dev/null; then \
	    echo "  OK    $$prog"; \
	  else \
	    echo "  FALLA $$prog"; \
	    ./$(BIN_DIR)/$$prog | diff -u "$$esperado" - | sed 's/^/        /'; \
	    fallas=$$((fallas + 1)); \
	  fi; \
	done; \
	[ $$fallas -eq 0 ] || { echo "test: $$fallas prueba(s) fallaron"; exit 1; }
	@echo "Batch (golden por escenario):"
	@bash scripts/golden.sh verificar $(ESCENARIO)

# Regenera los golden del batch. Revisa 'git diff tests/golden' antes de
# commitear: lo que quede ahí es "la verdad".
golden-batch: all
	@bash scripts/golden.sh actualizar $(ESCENARIO)

# Genera o actualiza la salida esperada de un programa: make golden PROG=X
# Revisa el resultado antes de hacer commit: lo que quede aquí es "la verdad".
golden: all
	@mkdir -p $(GOLDEN)
	./$(BIN_DIR)/$(PROG) > $(GOLDEN)/$(PROG).out
	@echo "golden: $(GOLDEN)/$(PROG).out actualizado"

test-py:
	python3 -m pytest tests/python -q

# Datos de ejemplo reproducibles (misma semilla y fecha -> mismos bytes)
datos:
	python3 scripts/generar_datos.py generar --cuentas 100 --transacciones 1000 \
		--semilla 42 --fecha-proceso $(FECHA_PROCESO) --csv

# Carga inicial del maestro. RC 4 (hubo rechazos) no se trata como fallo.
maestro: all
	@mkdir -p data/salida
	@DD_CUENTAS=data/entrada/cuentas.dat DD_MAESTRO=data/salida/maestro.idx \
		./$(BIN_DIR)/CARGACTA; rc=$$?; [ $$rc -le 4 ] || exit $$rc

# Paso 1 del batch. RC 4 (hubo rechazos) es normal y no se trata como fallo.
validar: all
	@mkdir -p data/salida
	@COBRA_FECHA_PROCESO=$(FECHA_PROCESO) \
		DD_MOVS=data/entrada/transacciones.dat \
		DD_MAESTRO=data/salida/maestro.idx \
		DD_VALIDAS=data/salida/validas.dat \
		DD_RECHAZOS=data/salida/rechazos.dat \
		./$(BIN_DIR)/VALTRAN; rc=$$?; [ $$rc -le 4 ] || exit $$rc

# Paso 2 del batch. Agrega sus rechazos (R04) al archivo que dejó VALTRAN.
aplicar: all
	@COBRA_FECHA_PROCESO=$(FECHA_PROCESO) \
		DD_VALIDAS=data/salida/validas.dat \
		DD_MAESTRO=data/salida/maestro.idx \
		DD_APLICADAS=data/salida/aplicadas.dat \
		DD_RECHAZOS=data/salida/rechazos.dat \
		./$(BIN_DIR)/PROCTRAN; rc=$$?; [ $$rc -le 4 ] || exit $$rc

# Paso 3 del batch. Agrega los abonos (tipo I) a APLICADAS para auditoría.
# Ojo: correrlo dos veces el mismo día abona dos veces.
interes: all
	@COBRA_FECHA_PROCESO=$(FECHA_PROCESO) \
		DD_MAESTRO=data/salida/maestro.idx \
		DD_APLICADAS=data/salida/aplicadas.dat \
		./$(BIN_DIR)/INTERES; rc=$$?; [ $$rc -le 4 ] || exit $$rc

# Foto del maestro antes del batch: REPCIERRE la usa como saldo inicial
respaldo:
	cp data/salida/maestro.idx data/salida/maestro_ini.idx

# Paso 4 del batch. RC 16 = hay cuentas que no cuadran.
reporte: all
	@COBRA_FECHA_PROCESO=$(FECHA_PROCESO) \
		DD_MAESTROINI=data/salida/maestro_ini.idx \
		DD_MAESTRO=data/salida/maestro.idx \
		DD_APLICADAS=data/salida/aplicadas.dat \
		DD_RECHAZOS=data/salida/rechazos.dat \
		DD_REPORTE=data/salida/cierre.txt \
		./$(BIN_DIR)/REPCIERRE

# Consulta de una cuenta, en el formato que lee la API:
#   numero|tipo|estatus|saldo|tasa|fecha|titular
consulta: all
	@DD_MAESTRO=data/salida/maestro.idx ./$(BIN_DIR)/CONSCTA $(CUENTA)

# API REST sobre el núcleo COBOL (requiere: pip install -r api/requirements.txt)
api: all
	uvicorn api.main:app --reload

# Batch diario completo. RC 4 (hubo rechazos) es un día cerrado normal.
# Para reprocesar la misma fecha: make batch FORZAR=1
batch: all
	@bash scripts/batch_diario.sh -f $(FECHA_PROCESO) $(if $(FORZAR),-F); \
		rc=$$?; [ $$rc -le 4 ] || exit $$rc

clean:
	rm -f $(BIN_DIR)/* $(SRC_DIR)/*.c $(SRC_DIR)/*.c.* $(SRC_DIR)/*.i $(SRC_DIR)/*.lst
	@touch $(BIN_DIR)/.gitkeep
