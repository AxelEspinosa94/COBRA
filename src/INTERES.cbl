      *> ---------------------------------------------------------------
      *> INTERES - Paso 3 del batch diario: interes diario
      *>
      *>   E/S     : MAESTRO     indexado (CUENTA), se recorre completo
      *>                         y se actualiza con REWRITE
      *>   Salida  : APLICADAS   secuencial (TRANSACCION): cada abono se
      *>                         AGREGA como movimiento tipo "I"
      *>                         (OPEN EXTEND) para auditoria
      *>
      *>   Asignacion: DD_MAESTRO, DD_APLICADAS.
      *>   Fecha de proceso: COBRA_FECHA_PROCESO.
      *>
      *>   Convencion: actual/360 (la usual en banca mexicana)
      *>     interes = saldo * tasa_anual / 360
      *>   redondeado a 2 decimales con ROUNDED (mitad hacia arriba,
      *>   alejandose de cero). El calculo lo hace el subprograma
      *>   CALCINT.
      *>
      *>   Solo generan interes las cuentas de AHORRO, ACTIVAS y con
      *>   saldo positivo. Si el interes redondeado es 0.00 no se abona
      *>   ni se registra movimiento.
      *>
      *>   ATENCION: correr dos veces el mismo dia abona dos veces. El
      *>   orquestador debe garantizar una sola ejecucion por fecha
      *>   (respaldo del maestro antes del batch).
      *>
      *>   RETURN-CODE   0  proceso correcto
      *>                 4  hubo cuentas cuyo saldo desbordaria
      *>                12  error de E/S o de CALCINT
      *> ---------------------------------------------------------------
       IDENTIFICATION DIVISION.
       PROGRAM-ID. INTERES.

       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT MAESTRO ASSIGN TO "MAESTRO"
               ORGANIZATION IS INDEXED
               ACCESS MODE IS SEQUENTIAL
               RECORD KEY IS CTA-NUMERO
               FILE STATUS IS FS-MAESTRO.
           SELECT OPTIONAL APLICADAS ASSIGN TO "APLICADAS"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-APLICADAS.

       DATA DIVISION.
       FILE SECTION.
       FD  MAESTRO.
       COPY CUENTA.

       FD  APLICADAS.
       COPY TRANSACCION.

       WORKING-STORAGE SECTION.
       01  FS-MAESTRO                  PIC XX.
           88  FS-MAESTRO-OK                   VALUE "00" "02".
           88  FS-MAESTRO-FIN                  VALUE "10".
       01  FS-APLICADAS                PIC XX.
           88  FS-APLICADAS-OK                 VALUE "00" "05".

       01  WS-FECHA-PROCESO            PIC X(8).
       01  WS-FECHA-NUM REDEFINES WS-FECHA-PROCESO
                                       PIC 9(8).

       COPY PARAMINT.

       01  WS-SALDO-NUEVO              PIC S9(11)V99 COMP-3.

       01  WS-CONTROL.
           05  WS-LEIDAS               PIC 9(9)      COMP-3.
           05  WS-CON-INTERES          PIC 9(9)      COMP-3.
           05  WS-NO-AHORRO            PIC 9(9)      COMP-3.
           05  WS-NO-ACTIVA            PIC 9(9)      COMP-3.
           05  WS-SIN-SALDO            PIC 9(9)      COMP-3.
           05  WS-INTERES-CERO         PIC 9(9)      COMP-3.
           05  WS-DESBORDE             PIC 9(9)      COMP-3.
           05  WS-TOTAL-INTERES        PIC S9(15)V99 COMP-3.

       01  WS-ID-MOV.
           05  FILLER                  PIC X VALUE "I".
           05  WS-ID-FECHA             PIC 9(6).
           05  WS-ID-SECUENCIA         PIC 9(5).

       01  WS-ERROR.
           05  WS-ERR-OPERACION        PIC X(8).
           05  WS-ERR-ARCHIVO          PIC X(9).
           05  WS-ERR-STATUS           PIC XX.

       01  WS-NUM-ED                   PIC ZZZ,ZZZ,ZZ9.
       01  WS-IMP-ED                   PIC -ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99.

       PROCEDURE DIVISION.
       PRINCIPAL.
           DISPLAY "INTERES - Interes diario (actual/360)"
           PERFORM OBTENER-FECHA-PROCESO
           INITIALIZE WS-CONTROL
           MOVE WS-FECHA-PROCESO(3:6) TO WS-ID-FECHA
           PERFORM ABRIR-ARCHIVOS
           PERFORM LEER-CUENTA
           PERFORM UNTIL FS-MAESTRO-FIN
               ADD 1 TO WS-LEIDAS
               EVALUATE TRUE
                   WHEN NOT CTA-AHORRO
                       ADD 1 TO WS-NO-AHORRO
                   WHEN NOT CTA-ACTIVA
                       ADD 1 TO WS-NO-ACTIVA
                   WHEN CTA-SALDO NOT > ZERO
                       ADD 1 TO WS-SIN-SALDO
                   WHEN OTHER
                       PERFORM CALCULAR-Y-ABONAR
               END-EVALUATE
               PERFORM LEER-CUENTA
           END-PERFORM
           PERFORM CERRAR-ARCHIVOS
           PERFORM MOSTRAR-TOTALES
           IF WS-DESBORDE > ZERO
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
               DISPLAY "INTERES ERROR: fecha de proceso invalida: "
                       WS-FECHA-PROCESO
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           DISPLAY "  Fecha de proceso: " WS-FECHA-PROCESO.

       CALCULAR-Y-ABONAR.
           MOVE CTA-SALDO      TO PI-SALDO
           MOVE CTA-TASA-ANUAL TO PI-TASA-ANUAL
           CALL "CALCINT" USING PARAM-INTERES
               ON EXCEPTION
                   DISPLAY "INTERES ERROR: no se encontro CALCINT"
                           " (revisar COB_LIBRARY_PATH)"
                   MOVE 12 TO RETURN-CODE
                   STOP RUN
           END-CALL
           IF NOT PI-OK
               DISPLAY "INTERES ERROR: CALCINT regreso " PI-RETORNO
                       " para la cuenta " CTA-NUMERO
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF

           IF PI-INTERES = ZERO
               ADD 1 TO WS-INTERES-CERO
               EXIT PARAGRAPH
           END-IF

           ADD PI-INTERES TO CTA-SALDO GIVING WS-SALDO-NUEVO
               ON SIZE ERROR
                   ADD 1 TO WS-DESBORDE
                   DISPLAY "  AVISO cuenta " CTA-NUMERO
                           ": el saldo desbordaria, no se abona"
                   EXIT PARAGRAPH
           END-ADD

           MOVE WS-SALDO-NUEVO TO CTA-SALDO
           MOVE WS-FECHA-NUM   TO CTA-FECHA-ACT
           REWRITE REG-CUENTA
           IF NOT FS-MAESTRO-OK
               MOVE "REWRITE" TO WS-ERR-OPERACION
               MOVE "MAESTRO" TO WS-ERR-ARCHIVO
               MOVE FS-MAESTRO TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF

           ADD 1          TO WS-CON-INTERES
           ADD PI-INTERES TO WS-TOTAL-INTERES
           PERFORM REGISTRAR-MOVIMIENTO.

      *> Movimiento de auditoria: tipo "I", al cierre del dia
       REGISTRAR-MOVIMIENTO.
           MOVE SPACES             TO REG-TRANSACCION
           MOVE WS-CON-INTERES     TO WS-ID-SECUENCIA
           MOVE WS-ID-MOV          TO TRN-ID
           MOVE CTA-NUMERO         TO TRN-CUENTA
           SET TRN-INTERES         TO TRUE
           MOVE PI-INTERES         TO TRN-IMPORTE
           MOVE WS-FECHA-NUM       TO TRN-FECHA
           MOVE 235959             TO TRN-HORA
           WRITE REG-TRANSACCION
           IF NOT FS-APLICADAS-OK
               MOVE "WRITE"     TO WS-ERR-OPERACION
               MOVE "APLICADAS" TO WS-ERR-ARCHIVO
               MOVE FS-APLICADAS TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF.

      *> ---------------------------------------------------------------
      *> E/S
      *> ---------------------------------------------------------------
       ABRIR-ARCHIVOS.
           OPEN I-O MAESTRO
           IF NOT FS-MAESTRO-OK
               MOVE "OPEN"    TO WS-ERR-OPERACION
               MOVE "MAESTRO" TO WS-ERR-ARCHIVO
               MOVE FS-MAESTRO TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF
           OPEN EXTEND APLICADAS
           IF NOT FS-APLICADAS-OK
               MOVE "OPEN"      TO WS-ERR-OPERACION
               MOVE "APLICADAS" TO WS-ERR-ARCHIVO
               MOVE FS-APLICADAS TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF.

       LEER-CUENTA.
           READ MAESTRO NEXT
           IF NOT FS-MAESTRO-OK AND NOT FS-MAESTRO-FIN
               MOVE "READNEXT" TO WS-ERR-OPERACION
               MOVE "MAESTRO"  TO WS-ERR-ARCHIVO
               MOVE FS-MAESTRO TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF.

       CERRAR-ARCHIVOS.
           CLOSE MAESTRO APLICADAS
           IF NOT FS-MAESTRO-OK OR NOT FS-APLICADAS-OK
               MOVE "CLOSE"  TO WS-ERR-OPERACION
               MOVE "VARIOS" TO WS-ERR-ARCHIVO
               MOVE SPACES   TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF.

       MOSTRAR-TOTALES.
           MOVE WS-LEIDAS TO WS-NUM-ED
           DISPLAY "  Cuentas leidas       : " WS-NUM-ED
           MOVE WS-CON-INTERES TO WS-NUM-ED
           DISPLAY "  Con interes abonado  : " WS-NUM-ED
           DISPLAY "  Excluidas:"
           MOVE WS-NO-AHORRO TO WS-NUM-ED
           DISPLAY "    No son de ahorro   : " WS-NUM-ED
           MOVE WS-NO-ACTIVA TO WS-NUM-ED
           DISPLAY "    No activas         : " WS-NUM-ED
           MOVE WS-SIN-SALDO TO WS-NUM-ED
           DISPLAY "    Saldo <= 0         : " WS-NUM-ED
           MOVE WS-INTERES-CERO TO WS-NUM-ED
           DISPLAY "    Interes de 0.00    : " WS-NUM-ED
           MOVE WS-DESBORDE TO WS-NUM-ED
           DISPLAY "    Desbordarian       : " WS-NUM-ED
           MOVE WS-TOTAL-INTERES TO WS-IMP-ED
           DISPLAY "  Total de intereses   : " WS-IMP-ED.

       ERROR-FATAL.
           DISPLAY "INTERES ERROR: " WS-ERR-OPERACION " "
                   WS-ERR-ARCHIVO " FILE STATUS " WS-ERR-STATUS
           CLOSE MAESTRO APLICADAS
           MOVE 12 TO RETURN-CODE
           STOP RUN.
