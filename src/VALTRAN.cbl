      *> ---------------------------------------------------------------
      *> VALTRAN - Paso 1 del batch diario: validación de transacciones
      *>
      *>   Entrada : MOVS      secuencial (TRANSACCION, 80 bytes)
      *>             MAESTRO   indexado   (CUENTA), solo lectura
      *>   Salida  : VALIDAS   secuencial (TRANSACCION, 80 bytes)
      *>             RECHAZOS  secuencial (RECHAZO, 160 bytes)
      *>
      *>   Asignación por variable de entorno (como las DD de un JCL):
      *>     DD_MOVS, DD_MAESTRO, DD_VALIDAS, DD_RECHAZOS
      *>   Fecha de proceso: COBRA_FECHA_PROCESO=AAAAMMDD; si no viene,
      *>   se usa la fecha del sistema.
      *>
      *>   Reglas, en este orden (se reporta la primera que falla):
      *>     R01  cuenta origen inexistente
      *>     R02  cuenta origen bloqueada o cerrada
      *>     R05  tipo de transacción no reconocido
      *>     R03  importe cero, negativo o no numérico
      *>     R06  transferencia: destino inexistente, no activo o
      *>          igual al origen
      *>     R07  fecha u hora inválida
      *>   R04 (saldo insuficiente) NO se valida aqui: depende del
      *>   orden de aplicacion y lo detecta PROCTRAN.
      *>
      *>   RETURN-CODE   0  todas las transacciones fueron válidas
      *>                 4  hubo rechazos (normal en un día de proceso)
      *>                12  error de E/S; el paso se detiene
      *> ---------------------------------------------------------------
       IDENTIFICATION DIVISION.
       PROGRAM-ID. VALTRAN.

       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT MOVS ASSIGN TO "MOVS"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-MOVS.
           SELECT MAESTRO ASSIGN TO "MAESTRO"
               ORGANIZATION IS INDEXED
               ACCESS MODE IS RANDOM
               RECORD KEY IS CTA-NUMERO
               FILE STATUS IS FS-MAESTRO.
           SELECT VALIDAS ASSIGN TO "VALIDAS"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-VALIDAS.
           SELECT RECHAZOS ASSIGN TO "RECHAZOS"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-RECHAZOS.

       DATA DIVISION.
       FILE SECTION.
       FD  MOVS.
       COPY TRANSACCION.

       FD  MAESTRO.
       COPY CUENTA.

       FD  VALIDAS.
       01  REG-VALIDA                  PIC X(80).

       FD  RECHAZOS.
       COPY RECHAZO.

       WORKING-STORAGE SECTION.
       01  FS-MOVS                     PIC XX.
           88  FS-MOVS-OK                      VALUE "00".
           88  FS-MOVS-FIN                     VALUE "10".
       01  FS-MAESTRO                  PIC XX.
           88  FS-MAESTRO-OK                   VALUE "00".
           88  FS-MAESTRO-NO-EXISTE            VALUE "23".
       01  FS-VALIDAS                  PIC XX.
           88  FS-VALIDAS-OK                   VALUE "00".
       01  FS-RECHAZOS                 PIC XX.
           88  FS-RECHAZOS-OK                  VALUE "00".

       01  WS-FECHA-PROCESO            PIC X(8).
       01  WS-FECHA-NUM REDEFINES WS-FECHA-PROCESO
                                       PIC 9(8).

       01  WS-CUENTA-BUSCADA           PIC X(10).
       01  WS-CUENTA-ENCONTRADA        PIC X.
           88  WS-ENCONTRADA                   VALUE "S".
           88  WS-NO-ENCONTRADA                VALUE "N".

       01  WS-RESULTADO.
           05  WS-CODIGO               PIC X(3).
               88  WS-VALIDA                   VALUE SPACES.
           05  WS-DESCRIPCION          PIC X(50).

       01  WS-CONTADORES.
           05  WS-LEIDAS               PIC 9(9) COMP-3 VALUE 0.
           05  WS-VALIDAS              PIC 9(9) COMP-3 VALUE 0.
           05  WS-RECHAZADAS           PIC 9(9) COMP-3 VALUE 0.
           05  WS-POR-CODIGO           PIC 9(9) COMP-3 VALUE 0
                                       OCCURS 7 TIMES.
       01  WS-IX                       PIC 9.

       01  WS-ERROR.
           05  WS-ERR-OPERACION        PIC X(8).
           05  WS-ERR-ARCHIVO          PIC X(8).
           05  WS-ERR-STATUS           PIC XX.

       01  WS-NUM-ED                   PIC ZZZ,ZZZ,ZZ9.

       PROCEDURE DIVISION.
       PRINCIPAL.
           DISPLAY "VALTRAN - Validacion de transacciones"
           PERFORM OBTENER-FECHA-PROCESO
           PERFORM ABRIR-ARCHIVOS
           PERFORM LEER-TRANSACCION
           PERFORM UNTIL FS-MOVS-FIN
               ADD 1 TO WS-LEIDAS
               PERFORM VALIDAR-TRANSACCION
               IF WS-VALIDA
                   PERFORM GRABAR-VALIDA
               ELSE
                   PERFORM GRABAR-RECHAZO
               END-IF
               PERFORM LEER-TRANSACCION
           END-PERFORM
           PERFORM CERRAR-ARCHIVOS
           PERFORM MOSTRAR-TOTALES
           IF WS-RECHAZADAS > ZERO
               MOVE 4 TO RETURN-CODE
           ELSE
               MOVE 0 TO RETURN-CODE
           END-IF
           STOP RUN.

       OBTENER-FECHA-PROCESO.
           MOVE SPACES TO WS-FECHA-PROCESO
           ACCEPT WS-FECHA-PROCESO FROM ENVIRONMENT
               "COBRA_FECHA_PROCESO"
           IF WS-FECHA-PROCESO = SPACES
               MOVE FUNCTION CURRENT-DATE(1:8) TO WS-FECHA-PROCESO
           END-IF
           IF WS-FECHA-PROCESO IS NOT NUMERIC
               OR FUNCTION TEST-DATE-YYYYMMDD(WS-FECHA-NUM) NOT = 0
               DISPLAY "VALTRAN ERROR: fecha de proceso invalida: "
                       WS-FECHA-PROCESO
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           DISPLAY "  Fecha de proceso: " WS-FECHA-PROCESO.

      *> ---------------------------------------------------------------
      *> Reglas de validación. Cada regla solo se evalúa si las
      *> anteriores pasaron; la primera que falla define el código.
      *> ---------------------------------------------------------------
       VALIDAR-TRANSACCION.
           MOVE SPACES TO WS-RESULTADO

           MOVE TRN-CUENTA TO WS-CUENTA-BUSCADA
           PERFORM BUSCAR-CUENTA
           IF WS-NO-ENCONTRADA
               MOVE "R01" TO WS-CODIGO
               MOVE "CUENTA ORIGEN INEXISTENTE" TO WS-DESCRIPCION
           END-IF

           IF WS-VALIDA AND NOT CTA-ACTIVA
               MOVE "R02" TO WS-CODIGO
               IF CTA-BLOQUEADA
                   MOVE "CUENTA ORIGEN BLOQUEADA" TO WS-DESCRIPCION
               ELSE
                   MOVE "CUENTA ORIGEN CERRADA" TO WS-DESCRIPCION
               END-IF
           END-IF

           IF WS-VALIDA AND NOT TRN-TIPO-VALIDO
               MOVE "R05" TO WS-CODIGO
               MOVE "TIPO DE TRANSACCION NO RECONOCIDO"
                   TO WS-DESCRIPCION
           END-IF

           IF WS-VALIDA
               IF TRN-IMPORTE IS NOT NUMERIC
                   MOVE "R03" TO WS-CODIGO
                   MOVE "IMPORTE NO NUMERICO" TO WS-DESCRIPCION
               ELSE
                   IF TRN-IMPORTE NOT > ZERO
                       MOVE "R03" TO WS-CODIGO
                       MOVE "IMPORTE CERO O NEGATIVO"
                           TO WS-DESCRIPCION
                   END-IF
               END-IF
           END-IF

           IF WS-VALIDA AND TRN-TRANSFERENCIA
               PERFORM VALIDAR-DESTINO
           END-IF

           IF WS-VALIDA
               PERFORM VALIDAR-FECHA-HORA
           END-IF.

       VALIDAR-DESTINO.
           IF TRN-CTA-DESTINO = TRN-CUENTA
               MOVE "R06" TO WS-CODIGO
               MOVE "CUENTA DESTINO IGUAL A LA ORIGEN"
                   TO WS-DESCRIPCION
           ELSE
               MOVE TRN-CTA-DESTINO TO WS-CUENTA-BUSCADA
               PERFORM BUSCAR-CUENTA
               EVALUATE TRUE
                   WHEN WS-NO-ENCONTRADA
                       MOVE "R06" TO WS-CODIGO
                       MOVE "CUENTA DESTINO INEXISTENTE"
                           TO WS-DESCRIPCION
                   WHEN NOT CTA-ACTIVA
                       MOVE "R06" TO WS-CODIGO
                       MOVE "CUENTA DESTINO NO ACTIVA"
                           TO WS-DESCRIPCION
               END-EVALUATE
           END-IF.

       VALIDAR-FECHA-HORA.
           IF TRN-FECHA-HORA IS NOT NUMERIC
               MOVE "R07" TO WS-CODIGO
               MOVE "FECHA U HORA NO NUMERICA" TO WS-DESCRIPCION
           ELSE
               IF FUNCTION TEST-DATE-YYYYMMDD(TRN-FECHA) NOT = 0
                   MOVE "R07" TO WS-CODIGO
                   MOVE "FECHA INVALIDA" TO WS-DESCRIPCION
               ELSE
                   IF TRN-HORA-HH > 23 OR TRN-HORA-MI > 59
                       OR TRN-HORA-SS > 59
                       MOVE "R07" TO WS-CODIGO
                       MOVE "HORA INVALIDA" TO WS-DESCRIPCION
                   END-IF
               END-IF
           END-IF.

      *> ---------------------------------------------------------------
      *> E/S: cada operación verifica su FILE STATUS
      *> ---------------------------------------------------------------
       BUSCAR-CUENTA.
           MOVE WS-CUENTA-BUSCADA TO CTA-NUMERO
           READ MAESTRO
           EVALUATE TRUE
               WHEN FS-MAESTRO-OK
                   SET WS-ENCONTRADA TO TRUE
               WHEN FS-MAESTRO-NO-EXISTE
                   SET WS-NO-ENCONTRADA TO TRUE
               WHEN OTHER
                   MOVE "READ"    TO WS-ERR-OPERACION
                   MOVE "MAESTRO" TO WS-ERR-ARCHIVO
                   MOVE FS-MAESTRO TO WS-ERR-STATUS
                   PERFORM ERROR-FATAL
           END-EVALUATE.

       ABRIR-ARCHIVOS.
           OPEN INPUT MOVS
           IF NOT FS-MOVS-OK
               MOVE "MOVS" TO WS-ERR-ARCHIVO
               MOVE FS-MOVS TO WS-ERR-STATUS
               PERFORM ERROR-EN-OPEN
           END-IF
           OPEN INPUT MAESTRO
           IF NOT FS-MAESTRO-OK
               MOVE "MAESTRO" TO WS-ERR-ARCHIVO
               MOVE FS-MAESTRO TO WS-ERR-STATUS
               PERFORM ERROR-EN-OPEN
           END-IF
           OPEN OUTPUT VALIDAS
           IF NOT FS-VALIDAS-OK
               MOVE "VALIDAS" TO WS-ERR-ARCHIVO
               MOVE FS-VALIDAS TO WS-ERR-STATUS
               PERFORM ERROR-EN-OPEN
           END-IF
           OPEN OUTPUT RECHAZOS
           IF NOT FS-RECHAZOS-OK
               MOVE "RECHAZOS" TO WS-ERR-ARCHIVO
               MOVE FS-RECHAZOS TO WS-ERR-STATUS
               PERFORM ERROR-EN-OPEN
           END-IF.

       LEER-TRANSACCION.
           READ MOVS
           IF NOT FS-MOVS-OK AND NOT FS-MOVS-FIN
               MOVE "READ" TO WS-ERR-OPERACION
               MOVE "MOVS" TO WS-ERR-ARCHIVO
               MOVE FS-MOVS TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF.

       GRABAR-VALIDA.
           WRITE REG-VALIDA FROM REG-TRANSACCION
           IF NOT FS-VALIDAS-OK
               MOVE "WRITE"   TO WS-ERR-OPERACION
               MOVE "VALIDAS" TO WS-ERR-ARCHIVO
               MOVE FS-VALIDAS TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF
           ADD 1 TO WS-VALIDAS.

       GRABAR-RECHAZO.
           MOVE SPACES           TO REG-RECHAZO
           MOVE REG-TRANSACCION  TO RCH-TRANSACCION
           MOVE WS-CODIGO        TO RCH-CODIGO
           MOVE WS-DESCRIPCION   TO RCH-DESCRIPCION
           MOVE WS-FECHA-NUM     TO RCH-FECHA-PROCESO
           WRITE REG-RECHAZO
           IF NOT FS-RECHAZOS-OK
               MOVE "WRITE"    TO WS-ERR-OPERACION
               MOVE "RECHAZOS" TO WS-ERR-ARCHIVO
               MOVE FS-RECHAZOS TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF
           ADD 1 TO WS-RECHAZADAS
           MOVE WS-CODIGO(3:1) TO WS-IX
           ADD 1 TO WS-POR-CODIGO(WS-IX).

       CERRAR-ARCHIVOS.
           CLOSE MOVS MAESTRO VALIDAS RECHAZOS
           IF NOT FS-MOVS-OK OR NOT FS-MAESTRO-OK
               OR NOT FS-VALIDAS-OK OR NOT FS-RECHAZOS-OK
               MOVE "CLOSE" TO WS-ERR-OPERACION
               MOVE "VARIOS" TO WS-ERR-ARCHIVO
               MOVE SPACES TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF.

       MOSTRAR-TOTALES.
           MOVE WS-LEIDAS TO WS-NUM-ED
           DISPLAY "  Leidas     : " WS-NUM-ED
           MOVE WS-VALIDAS TO WS-NUM-ED
           DISPLAY "  Validas    : " WS-NUM-ED
           MOVE WS-RECHAZADAS TO WS-NUM-ED
           DISPLAY "  Rechazadas : " WS-NUM-ED
           PERFORM VARYING WS-IX FROM 1 BY 1 UNTIL WS-IX > 7
               IF WS-POR-CODIGO(WS-IX) > ZERO
                   MOVE WS-POR-CODIGO(WS-IX) TO WS-NUM-ED
                   DISPLAY "    R0" WS-IX "      : " WS-NUM-ED
               END-IF
           END-PERFORM.

       ERROR-EN-OPEN.
           MOVE "OPEN" TO WS-ERR-OPERACION
           PERFORM ERROR-FATAL.

       ERROR-FATAL.
           DISPLAY "VALTRAN ERROR: " WS-ERR-OPERACION " "
                   WS-ERR-ARCHIVO " FILE STATUS " WS-ERR-STATUS
           MOVE WS-LEIDAS TO WS-NUM-ED
           DISPLAY "  Transacciones leidas antes del error: "
                   WS-NUM-ED
           CLOSE MOVS MAESTRO VALIDAS RECHAZOS
           MOVE 12 TO RETURN-CODE
           STOP RUN.
