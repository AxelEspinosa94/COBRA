      *> ---------------------------------------------------------------
      *> PROCTRAN - Paso 2 del batch diario: aplicación de movimientos
      *>
      *>   Entrada : VALIDAS     secuencial (TRANSACCION), salida de
      *>                         VALTRAN
      *>   E/S     : MAESTRO     indexado (CUENTA), se actualiza con
      *>                         REWRITE
      *>   Salida  : APLICADAS   secuencial (TRANSACCION): movimientos
      *>                         que sí se aplicaron, para el reporte
      *>             RECHAZOS    secuencial (RECHAZO): se AGREGAN al
      *>                         archivo que dejó VALTRAN (OPEN EXTEND)
      *>
      *>   Asignación: DD_VALIDAS, DD_MAESTRO, DD_APLICADAS,
      *>   DD_RECHAZOS. Fecha de proceso: COBRA_FECHA_PROCESO.
      *>
      *>   Reglas
      *>     - Sin sobregiros: retiro, comision o transferencia mayor al
      *>       saldo -> R04.
      *>     - Transferencia: se leen y calculan ambas cuentas ANTES de
      *>       grabar. Si la segunda grabación falla, se restaura la
      *>       primera (ambas o ninguna).
      *>     - Desbordamiento del saldo (ON SIZE ERROR) -> R03.
      *>     - Sumas y restas entre campos con 2 decimales son exactas:
      *>       no hay nada que redondear, así que no se usa ROUNDED. Un
      *>       ON SIZE ERROR protege contra desbordamientos.
      *>
      *>   Control de cuadre: se suman los saldos del maestro antes y
      *>   después. Debe cumplirse
      *>     final = inicial + depositos - retiros - comisiones
      *>   (las transferencias se netean). Si no cuadra -> RC 16.
      *>
      *>   RETURN-CODE   0  todo aplicado
      *>                 4  hubo rechazos
      *>                12  error de E/S
      *>                16  el maestro no cuadra
      *> ---------------------------------------------------------------
       IDENTIFICATION DIVISION.
       PROGRAM-ID. PROCTRAN.

       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT VALIDAS ASSIGN TO "VALIDAS"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-VALIDAS.
           SELECT MAESTRO ASSIGN TO "MAESTRO"
               ORGANIZATION IS INDEXED
               ACCESS MODE IS DYNAMIC
               RECORD KEY IS CTA-NUMERO
               FILE STATUS IS FS-MAESTRO.
           SELECT APLICADAS ASSIGN TO "APLICADAS"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-APLICADAS.
           SELECT OPTIONAL RECHAZOS ASSIGN TO "RECHAZOS"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-RECHAZOS.

       DATA DIVISION.
       FILE SECTION.
       FD  VALIDAS.
       COPY TRANSACCION.

       FD  MAESTRO.
       COPY CUENTA.

       FD  APLICADAS.
       01  REG-APLICADA                PIC X(80).

       FD  RECHAZOS.
       COPY RECHAZO.

       WORKING-STORAGE SECTION.
       01  FS-VALIDAS                  PIC XX.
           88  FS-VALIDAS-OK                   VALUE "00".
           88  FS-VALIDAS-FIN                  VALUE "10".
       01  FS-MAESTRO                  PIC XX.
           88  FS-MAESTRO-OK                   VALUE "00" "02".
           88  FS-MAESTRO-FIN                  VALUE "10".
           88  FS-MAESTRO-NO-EXISTE            VALUE "23".
       01  FS-APLICADAS                PIC XX.
           88  FS-APLICADAS-OK                 VALUE "00".
       01  FS-RECHAZOS                 PIC XX.
           88  FS-RECHAZOS-OK                  VALUE "00" "05".

       01  WS-FECHA-PROCESO            PIC X(8).
       01  WS-FECHA-NUM REDEFINES WS-FECHA-PROCESO
                                       PIC 9(8).

      *> Copias de trabajo de las cuentas (el FD tiene un solo buffer)
       01  WS-ORIGEN                   PIC X(80).
       01  WS-ORIGEN-ANTES             PIC X(80).
       01  WS-DESTINO                  PIC X(80).
       01  WS-SALDO-NUEVO              PIC S9(11)V99 COMP-3.
       01  WS-SALDO-DESTINO            PIC S9(11)V99 COMP-3.

       01  WS-CUENTA-BUSCADA           PIC X(10).
       01  WS-ENCONTRADA-SW            PIC X.
           88  WS-ENCONTRADA                   VALUE "S".
           88  WS-NO-ENCONTRADA                VALUE "N".

       01  WS-RESULTADO.
           05  WS-CODIGO               PIC X(3).
               88  WS-APLICABLE                VALUE SPACES.
           05  WS-DESCRIPCION          PIC X(50).

      *> Contadores de control
       01  WS-CONTROL.
           05  WS-LEIDAS               PIC 9(9) COMP-3 VALUE 0.
           05  WS-APLICADAS            PIC 9(9) COMP-3 VALUE 0.
           05  WS-RECHAZADAS           PIC 9(9) COMP-3 VALUE 0.
           05  WS-POR-TIPO OCCURS 4 TIMES.
               10  WS-TIPO-CANT        PIC 9(9)       COMP-3.
               10  WS-TIPO-IMPORTE     PIC S9(15)V99  COMP-3.
       01  WS-IX                       PIC 9.
      *> Tabla de tipos: 1=D 2=R 3=T 4=C (el cuadre usa estos indices)
       01  WS-NOMBRES-TIPO.
           05  FILLER                  PIC X(15) VALUE "DDepositos".
           05  FILLER                  PIC X(15) VALUE "RRetiros".
           05  FILLER              PIC X(15) VALUE "TTransferencias".
           05  FILLER                  PIC X(15) VALUE "CComisiones".
       01  WS-NOMBRES-R REDEFINES WS-NOMBRES-TIPO.
           05  WS-NOMBRE-TIPO OCCURS 4 TIMES.
               10  WS-NT-CODIGO        PIC X.
               10  WS-NT-NOMBRE        PIC X(14).

      *> Cuadre del maestro
       01  WS-CUADRE.
           05  WS-SUMA-SALDOS          PIC S9(15)V99 COMP-3.
           05  WS-SALDOS-INICIAL       PIC S9(15)V99 COMP-3.
           05  WS-SALDOS-FINAL         PIC S9(15)V99 COMP-3.
           05  WS-SALDOS-ESPERADO      PIC S9(15)V99 COMP-3.

       01  WS-ERROR.
           05  WS-ERR-OPERACION        PIC X(8).
           05  WS-ERR-ARCHIVO          PIC X(9).
           05  WS-ERR-STATUS           PIC XX.

       01  WS-NUM-ED                   PIC ZZZ,ZZZ,ZZ9.
       01  WS-IMP-ED                   PIC -ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99.

       PROCEDURE DIVISION.
       PRINCIPAL.
           DISPLAY "PROCTRAN - Aplicacion de movimientos"
           PERFORM OBTENER-FECHA-PROCESO
           INITIALIZE WS-CONTROL
           PERFORM ABRIR-ARCHIVOS
           PERFORM SUMAR-SALDOS
           MOVE WS-SUMA-SALDOS TO WS-SALDOS-INICIAL

           PERFORM LEER-VALIDA
           PERFORM UNTIL FS-VALIDAS-FIN
               ADD 1 TO WS-LEIDAS
               MOVE SPACES TO WS-RESULTADO
               EVALUATE TRUE
                   WHEN TRN-DEPOSITO
                       PERFORM APLICAR-DEPOSITO
                   WHEN TRN-RETIRO
                   WHEN TRN-COMISION
                       PERFORM APLICAR-CARGO
                   WHEN TRN-TRANSFERENCIA
                       PERFORM APLICAR-TRANSFERENCIA
                   WHEN OTHER
      *>               VALTRAN no debió dejarla pasar
                       MOVE "R05" TO WS-CODIGO
                       MOVE "TIPO DE TRANSACCION NO RECONOCIDO"
                           TO WS-DESCRIPCION
               END-EVALUATE
               IF WS-APLICABLE
                   PERFORM REGISTRAR-APLICADA
               ELSE
                   PERFORM GRABAR-RECHAZO
               END-IF
               PERFORM LEER-VALIDA
           END-PERFORM

           PERFORM SUMAR-SALDOS
           MOVE WS-SUMA-SALDOS TO WS-SALDOS-FINAL
           PERFORM CERRAR-ARCHIVOS
           PERFORM MOSTRAR-TOTALES
           PERFORM VERIFICAR-CUADRE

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
               DISPLAY "PROCTRAN ERROR: fecha de proceso invalida: "
                       WS-FECHA-PROCESO
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           DISPLAY "  Fecha de proceso: " WS-FECHA-PROCESO.

      *> ---------------------------------------------------------------
      *> Movimientos
      *> ---------------------------------------------------------------
       APLICAR-DEPOSITO.
           MOVE TRN-CUENTA TO WS-CUENTA-BUSCADA
           PERFORM BUSCAR-CUENTA
           IF WS-NO-ENCONTRADA
               MOVE "R01" TO WS-CODIGO
               MOVE "CUENTA ORIGEN INEXISTENTE" TO WS-DESCRIPCION
           ELSE
               ADD TRN-IMPORTE TO CTA-SALDO GIVING WS-SALDO-NUEVO
                   ON SIZE ERROR
                       MOVE "R03" TO WS-CODIGO
                       MOVE "IMPORTE EXCEDE LA CAPACIDAD DEL SALDO"
                           TO WS-DESCRIPCION
               END-ADD
               IF WS-APLICABLE
                   MOVE WS-SALDO-NUEVO   TO CTA-SALDO
                   MOVE WS-FECHA-NUM     TO CTA-FECHA-ACT
                   PERFORM REGRABAR-CUENTA
               END-IF
           END-IF.

      *> Retiros y comisiones: mismo tratamiento, sin sobregiro
       APLICAR-CARGO.
           MOVE TRN-CUENTA TO WS-CUENTA-BUSCADA
           PERFORM BUSCAR-CUENTA
           EVALUATE TRUE
               WHEN WS-NO-ENCONTRADA
                   MOVE "R01" TO WS-CODIGO
                   MOVE "CUENTA ORIGEN INEXISTENTE" TO WS-DESCRIPCION
               WHEN TRN-IMPORTE > CTA-SALDO
                   MOVE "R04" TO WS-CODIGO
                   MOVE "SALDO INSUFICIENTE" TO WS-DESCRIPCION
               WHEN OTHER
                   SUBTRACT TRN-IMPORTE FROM CTA-SALDO
                       GIVING WS-SALDO-NUEVO
                   MOVE WS-SALDO-NUEVO   TO CTA-SALDO
                   MOVE WS-FECHA-NUM     TO CTA-FECHA-ACT
                   PERFORM REGRABAR-CUENTA
           END-EVALUATE.

      *> Ambas cuentas o ninguna: primero se leen y calculan las dos;
      *> solo si todo es válido se graban. Si la segunda grabación
      *> falla, se restaura la primera antes de detener el proceso.
       APLICAR-TRANSFERENCIA.
           MOVE TRN-CUENTA TO WS-CUENTA-BUSCADA
           PERFORM BUSCAR-CUENTA
           IF WS-NO-ENCONTRADA
               MOVE "R01" TO WS-CODIGO
               MOVE "CUENTA ORIGEN INEXISTENTE" TO WS-DESCRIPCION
           ELSE
               MOVE REG-CUENTA TO WS-ORIGEN WS-ORIGEN-ANTES
               IF TRN-IMPORTE > CTA-SALDO
                   MOVE "R04" TO WS-CODIGO
                   MOVE "SALDO INSUFICIENTE" TO WS-DESCRIPCION
               ELSE
                   SUBTRACT TRN-IMPORTE FROM CTA-SALDO
                       GIVING WS-SALDO-NUEVO
               END-IF
           END-IF

      *>   Defensa: con origen = destino el abono pisaría el cargo
           IF WS-APLICABLE AND TRN-CTA-DESTINO = TRN-CUENTA
               MOVE "R06" TO WS-CODIGO
               MOVE "CUENTA DESTINO IGUAL A LA ORIGEN" TO WS-DESCRIPCION
           END-IF

           IF WS-APLICABLE
               MOVE TRN-CTA-DESTINO TO WS-CUENTA-BUSCADA
               PERFORM BUSCAR-CUENTA
               IF WS-NO-ENCONTRADA
                   MOVE "R06" TO WS-CODIGO
                   MOVE "CUENTA DESTINO INEXISTENTE" TO WS-DESCRIPCION
               ELSE
                   MOVE REG-CUENTA TO WS-DESTINO
                   ADD TRN-IMPORTE TO CTA-SALDO
                       GIVING WS-SALDO-DESTINO
                       ON SIZE ERROR
                           MOVE "R03" TO WS-CODIGO
                           MOVE "IMPORTE EXCEDE EL SALDO DEL DESTINO"
                               TO WS-DESCRIPCION
                   END-ADD
               END-IF
           END-IF

           IF WS-APLICABLE
      *>       1) origen
               MOVE WS-ORIGEN      TO REG-CUENTA
               MOVE WS-SALDO-NUEVO TO CTA-SALDO
               MOVE WS-FECHA-NUM   TO CTA-FECHA-ACT
               PERFORM REGRABAR-CUENTA
      *>       2) destino; si falla, se deshace el origen
               MOVE WS-DESTINO       TO REG-CUENTA
               MOVE WS-SALDO-DESTINO TO CTA-SALDO
               MOVE WS-FECHA-NUM     TO CTA-FECHA-ACT
               REWRITE REG-CUENTA
               IF NOT FS-MAESTRO-OK
                   MOVE FS-MAESTRO TO WS-ERR-STATUS
                   MOVE WS-ORIGEN-ANTES TO REG-CUENTA
                   REWRITE REG-CUENTA
                   DISPLAY "PROCTRAN: transferencia " TRN-ID
                           " revertida en el origen"
                   MOVE "REWRITE" TO WS-ERR-OPERACION
                   MOVE "MAESTRO" TO WS-ERR-ARCHIVO
                   PERFORM ERROR-FATAL
               END-IF
           END-IF.

       REGISTRAR-APLICADA.
           WRITE REG-APLICADA FROM REG-TRANSACCION
           IF NOT FS-APLICADAS-OK
               MOVE "WRITE"     TO WS-ERR-OPERACION
               MOVE "APLICADAS" TO WS-ERR-ARCHIVO
               MOVE FS-APLICADAS TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF
           ADD 1 TO WS-APLICADAS
           PERFORM VARYING WS-IX FROM 1 BY 1 UNTIL WS-IX > 4
               IF WS-NT-CODIGO(WS-IX) = TRN-TIPO
                   ADD 1           TO WS-TIPO-CANT(WS-IX)
                   ADD TRN-IMPORTE TO WS-TIPO-IMPORTE(WS-IX)
               END-IF
           END-PERFORM.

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
           ADD 1 TO WS-RECHAZADAS.

      *> ---------------------------------------------------------------
      *> Cuadre: recorre el maestro completo sumando saldos
      *> ---------------------------------------------------------------
       SUMAR-SALDOS.
           MOVE ZERO TO WS-SUMA-SALDOS
           MOVE LOW-VALUES TO CTA-NUMERO
           START MAESTRO KEY IS NOT LESS THAN CTA-NUMERO
           IF FS-MAESTRO-NO-EXISTE
      *>       Maestro vacío
               EXIT PARAGRAPH
           END-IF
           IF NOT FS-MAESTRO-OK
               MOVE "START"   TO WS-ERR-OPERACION
               MOVE "MAESTRO" TO WS-ERR-ARCHIVO
               MOVE FS-MAESTRO TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF
           READ MAESTRO NEXT
           PERFORM UNTIL FS-MAESTRO-FIN
               IF NOT FS-MAESTRO-OK
                   MOVE "READNEXT" TO WS-ERR-OPERACION
                   MOVE "MAESTRO"  TO WS-ERR-ARCHIVO
                   MOVE FS-MAESTRO TO WS-ERR-STATUS
                   PERFORM ERROR-FATAL
               END-IF
               ADD CTA-SALDO TO WS-SUMA-SALDOS
               READ MAESTRO NEXT
           END-PERFORM.

       VERIFICAR-CUADRE.
           COMPUTE WS-SALDOS-ESPERADO = WS-SALDOS-INICIAL
                                      + WS-TIPO-IMPORTE(1)
                                      - WS-TIPO-IMPORTE(2)
                                      - WS-TIPO-IMPORTE(4)
           MOVE WS-SALDOS-INICIAL TO WS-IMP-ED
           DISPLAY "  Saldos inicial    : " WS-IMP-ED
           MOVE WS-SALDOS-FINAL TO WS-IMP-ED
           DISPLAY "  Saldos final      : " WS-IMP-ED
           IF WS-SALDOS-FINAL = WS-SALDOS-ESPERADO
               DISPLAY "  Cuadre            : OK"
           ELSE
               MOVE WS-SALDOS-ESPERADO TO WS-IMP-ED
               DISPLAY "  Cuadre            : NO CUADRA, se esperaba "
                       WS-IMP-ED
               MOVE 16 TO RETURN-CODE
               STOP RUN
           END-IF.

      *> ---------------------------------------------------------------
      *> E/S
      *> ---------------------------------------------------------------
       BUSCAR-CUENTA.
           MOVE WS-CUENTA-BUSCADA TO CTA-NUMERO
           READ MAESTRO KEY IS CTA-NUMERO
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

       REGRABAR-CUENTA.
           REWRITE REG-CUENTA
           IF NOT FS-MAESTRO-OK
               MOVE "REWRITE" TO WS-ERR-OPERACION
               MOVE "MAESTRO" TO WS-ERR-ARCHIVO
               MOVE FS-MAESTRO TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF.

       ABRIR-ARCHIVOS.
           OPEN INPUT VALIDAS
           IF NOT FS-VALIDAS-OK
               MOVE "VALIDAS" TO WS-ERR-ARCHIVO
               MOVE FS-VALIDAS TO WS-ERR-STATUS
               PERFORM ERROR-EN-OPEN
           END-IF
           OPEN I-O MAESTRO
           IF NOT FS-MAESTRO-OK
               MOVE "MAESTRO" TO WS-ERR-ARCHIVO
               MOVE FS-MAESTRO TO WS-ERR-STATUS
               PERFORM ERROR-EN-OPEN
           END-IF
           OPEN OUTPUT APLICADAS
           IF NOT FS-APLICADAS-OK
               MOVE "APLICADAS" TO WS-ERR-ARCHIVO
               MOVE FS-APLICADAS TO WS-ERR-STATUS
               PERFORM ERROR-EN-OPEN
           END-IF
           OPEN EXTEND RECHAZOS
           IF NOT FS-RECHAZOS-OK
               MOVE "RECHAZOS" TO WS-ERR-ARCHIVO
               MOVE FS-RECHAZOS TO WS-ERR-STATUS
               PERFORM ERROR-EN-OPEN
           END-IF.

       LEER-VALIDA.
           READ VALIDAS
           IF NOT FS-VALIDAS-OK AND NOT FS-VALIDAS-FIN
               MOVE "READ"    TO WS-ERR-OPERACION
               MOVE "VALIDAS" TO WS-ERR-ARCHIVO
               MOVE FS-VALIDAS TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF.

       CERRAR-ARCHIVOS.
           CLOSE VALIDAS MAESTRO APLICADAS RECHAZOS
           IF NOT FS-VALIDAS-OK OR NOT FS-MAESTRO-OK
               OR NOT FS-APLICADAS-OK OR NOT FS-RECHAZOS-OK
               MOVE "CLOSE"  TO WS-ERR-OPERACION
               MOVE "VARIOS" TO WS-ERR-ARCHIVO
               MOVE SPACES   TO WS-ERR-STATUS
               PERFORM ERROR-FATAL
           END-IF.

       MOSTRAR-TOTALES.
           MOVE WS-LEIDAS TO WS-NUM-ED
           DISPLAY "  Leidas            : " WS-NUM-ED
           MOVE WS-APLICADAS TO WS-NUM-ED
           DISPLAY "  Aplicadas         : " WS-NUM-ED
           MOVE WS-RECHAZADAS TO WS-NUM-ED
           DISPLAY "  Rechazadas        : " WS-NUM-ED
           DISPLAY "  Por tipo (aplicadas):"
           PERFORM VARYING WS-IX FROM 1 BY 1 UNTIL WS-IX > 4
               MOVE WS-TIPO-CANT(WS-IX) TO WS-NUM-ED
               MOVE WS-TIPO-IMPORTE(WS-IX) TO WS-IMP-ED
               DISPLAY "    " WS-NT-NOMBRE(WS-IX) " " WS-NUM-ED
                       "  " WS-IMP-ED
           END-PERFORM.

       ERROR-EN-OPEN.
           MOVE "OPEN" TO WS-ERR-OPERACION
           PERFORM ERROR-FATAL.

       ERROR-FATAL.
           DISPLAY "PROCTRAN ERROR: " WS-ERR-OPERACION " "
                   WS-ERR-ARCHIVO " FILE STATUS " WS-ERR-STATUS
           MOVE WS-LEIDAS TO WS-NUM-ED
           DISPLAY "  Transacciones leidas antes del error: "
                   WS-NUM-ED
           CLOSE VALIDAS MAESTRO APLICADAS RECHAZOS
           MOVE 12 TO RETURN-CODE
           STOP RUN.
