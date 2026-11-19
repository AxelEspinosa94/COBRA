      *> ---------------------------------------------------------------
      *> REPCIERRE - Paso 4 del batch diario: reporte de cierre
      *>
      *>   Entrada : MAESTROINI  indexado: copia del maestro ANTES del
      *>                         batch (la deja el orquestador)
      *>             MAESTRO     indexado: maestro al final del dia
      *>             APLICADAS   secuencial (TRANSACCION): movimientos
      *>                         aplicados + abonos de interes
      *>             RECHAZOS    secuencial (RECHAZO), opcional
      *>   Salida  : REPORTE     texto de 132 columnas
      *>
      *>   Asignacion: DD_MAESTROINI, DD_MAESTRO, DD_APLICADAS,
      *>   DD_RECHAZOS, DD_REPORTE. COBRA_FECHA_PROCESO.
      *>   Lineas por pagina: COBRA_LINEAS_PAGINA (default 60).
      *>
      *>   Proceso
      *>     1. SORT de los movimientos por cuenta. Una transferencia
      *>        se "explota" en dos: cargo al origen, abono al destino.
      *>        Resultado en un archivo de trabajo (se borra al final).
      *>     2. SORT por tipo de cuenta + cuenta. Su INPUT PROCEDURE
      *>        cruza maestro inicial, maestro final y movimientos (los
      *>        tres ordenados por cuenta) con un match-merge.
      *>     3. Su OUTPUT PROCEDURE imprime con cortes de control por
      *>        tipo de cuenta y salto de pagina con encabezado.
      *>
      *>   Cuadre, por cuenta y en total:
      *>     saldo inicial + movimientos + intereses = saldo final
      *>   Una cuenta que no cuadra se marca con "*".
      *>
      *>   RETURN-CODE   0  reporte generado y todo cuadra
      *>                12  error de E/S
      *>                16  hay cuentas que no cuadran
      *> ---------------------------------------------------------------
       IDENTIFICATION DIVISION.
       PROGRAM-ID. REPCIERRE.

       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT MAESTRO-INI ASSIGN TO "MAESTROINI"
               ORGANIZATION IS INDEXED
               ACCESS MODE IS SEQUENTIAL
               RECORD KEY IS INI-NUMERO
               FILE STATUS IS FS-INI.
           SELECT MAESTRO ASSIGN TO "MAESTRO"
               ORGANIZATION IS INDEXED
               ACCESS MODE IS SEQUENTIAL
               RECORD KEY IS CTA-NUMERO
               FILE STATUS IS FS-FIN.
           SELECT OPTIONAL APLICADAS ASSIGN TO "APLICADAS"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-APL.
           SELECT OPTIONAL RECHAZOS ASSIGN TO "RECHAZOS"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-RCH.
           SELECT REPORTE ASSIGN TO DYNAMIC WS-RUTA-REPORTE
               ORGANIZATION IS LINE SEQUENTIAL
               FILE STATUS IS FS-REP.
           SELECT MOVS-ORD ASSIGN TO DYNAMIC WS-RUTA-TRABAJO
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-MOV.
           SELECT SORT-MOVS ASSIGN TO "SORTMOVS".
           SELECT SORT-DET  ASSIGN TO "SORTDET".

       DATA DIVISION.
       FILE SECTION.
       FD  MAESTRO-INI.
       COPY CUENTA REPLACING ==REG-CUENTA== BY ==REG-INI==
                             LEADING ==CTA-== BY ==INI-==.

       FD  MAESTRO.
       COPY CUENTA.

       FD  APLICADAS.
       01  REG-APLICADA                PIC X(80).

       FD  RECHAZOS.
       COPY RECHAZO.

       FD  REPORTE.
       01  REG-REPORTE                 PIC X(132).

       FD  MOVS-ORD.
       01  MO-REG.
           05  MO-CUENTA               PIC X(10).
           05  MO-MOVIMIENTO           PIC S9(13)V99 COMP-3.
           05  MO-INTERES              PIC S9(13)V99 COMP-3.

      *> Un registro por cuenta afectada por un movimiento
       SD  SORT-MOVS.
       01  SM-REG.
           05  SM-CUENTA               PIC X(10).
           05  SM-MOVIMIENTO           PIC S9(13)V99 COMP-3.
           05  SM-INTERES              PIC S9(13)V99 COMP-3.

      *> Un registro por cuenta, listo para imprimir
       SD  SORT-DET.
       01  SD-REG.
           05  SD-TIPO                 PIC X.
           05  SD-CUENTA               PIC X(10).
           05  SD-TITULAR              PIC X(50).
           05  SD-INICIAL              PIC S9(13)V99 COMP-3.
           05  SD-MOVIMIENTO           PIC S9(13)V99 COMP-3.
           05  SD-INTERES              PIC S9(13)V99 COMP-3.
           05  SD-FINAL                PIC S9(13)V99 COMP-3.

       WORKING-STORAGE SECTION.
       COPY TRANSACCION.

       01  FS-INI                      PIC XX.
       01  FS-FIN                      PIC XX.
       01  FS-APL                      PIC XX.
       01  FS-RCH                      PIC XX.
       01  FS-REP                      PIC XX.
       01  FS-MOV                      PIC XX.

       01  WS-RUTA-REPORTE             PIC X(250).
       01  WS-RUTA-TRABAJO             PIC X(260).

       01  WS-FECHA-PROCESO            PIC X(8).
       01  WS-FECHA-NUM REDEFINES WS-FECHA-PROCESO
                                       PIC 9(8).
       01  WS-LINEAS-TXT               PIC X(4).
       01  WS-MAX-LINEAS               PIC 9(4) VALUE 60.

      *> Claves del match-merge (HIGH-VALUES = fin de archivo)
       01  WS-CLAVES.
           05  WS-K-INI                PIC X(10).
           05  WS-K-FIN                PIC X(10).
           05  WS-K-MOV                PIC X(10).
           05  WS-K-ACTUAL             PIC X(10).

       01  WS-FIN-SORT                 PIC X.
           88  WS-HAY-DETALLE                  VALUE "N".
           88  WS-SIN-DETALLE                  VALUE "S".
       01  WS-FIN-ARCHIVO              PIC X.
           88  WS-EOF                          VALUE "S".

       01  WS-TIPO-ACTUAL              PIC X.
       01  WS-PRIMER-GRUPO             PIC X VALUE "S".
       01  WS-EN-GRUPO                 PIC X VALUE "N".

      *> Acumuladores
       01  WS-SUBTOTAL.
           05  WS-SUB-CUENTAS          PIC 9(9)      COMP-3.
           05  WS-SUB-INICIAL          PIC S9(15)V99 COMP-3.
           05  WS-SUB-MOVIMIENTO       PIC S9(15)V99 COMP-3.
           05  WS-SUB-INTERES          PIC S9(15)V99 COMP-3.
           05  WS-SUB-FINAL            PIC S9(15)V99 COMP-3.
       01  WS-TOTAL.
           05  WS-TOT-CUENTAS          PIC 9(9)      COMP-3.
           05  WS-TOT-INICIAL          PIC S9(15)V99 COMP-3.
           05  WS-TOT-MOVIMIENTO       PIC S9(15)V99 COMP-3.
           05  WS-TOT-INTERES          PIC S9(15)V99 COMP-3.
           05  WS-TOT-FINAL            PIC S9(15)V99 COMP-3.

       01  WS-CONTROL.
           05  WS-MOVS-APLICADOS       PIC 9(9) COMP-3.
           05  WS-ABONOS-INTERES       PIC 9(9) COMP-3.
           05  WS-TIPOS-DESCONOCIDOS   PIC 9(9) COMP-3.
           05  WS-NO-CUADRAN           PIC 9(9) COMP-3.
           05  WS-SIN-MAESTRO-FINAL    PIC 9(9) COMP-3.
           05  WS-PAGINA               PIC 9(4) COMP-3.
           05  WS-LINEAS               PIC 9(4) COMP-3.

       01  WS-ESPERADO                 PIC S9(15)V99 COMP-3.

      *> Rechazos por código R01..R07
       01  WS-RECHAZOS.
           05  WS-RCH OCCURS 7 TIMES.
               10  WS-RCH-CANT         PIC 9(9)      COMP-3.
               10  WS-RCH-IMPORTE      PIC S9(15)V99 COMP-3.
       01  WS-RCH-TOT-CANT             PIC 9(9)      COMP-3.
       01  WS-RCH-TOT-IMPORTE          PIC S9(15)V99 COMP-3.
       01  WS-IX                       PIC 9.

       01  WS-MOTIVOS.
           05  FILLER                  PIC X(34)
                   VALUE "CUENTA ORIGEN INEXISTENTE".
           05  FILLER                  PIC X(34)
                   VALUE "CUENTA ORIGEN BLOQUEADA O CERRADA".
           05  FILLER                  PIC X(34)
                   VALUE "IMPORTE INVALIDO".
           05  FILLER                  PIC X(34)
                   VALUE "SALDO INSUFICIENTE".
           05  FILLER                  PIC X(34)
                   VALUE "TIPO DE TRANSACCION NO RECONOCIDO".
           05  FILLER                  PIC X(34)
                   VALUE "CUENTA DESTINO INVALIDA".
           05  FILLER                  PIC X(34)
                   VALUE "FECHA U HORA INVALIDA".
       01  WS-MOTIVOS-R REDEFINES WS-MOTIVOS.
           05  WS-MOTIVO               PIC X(34) OCCURS 7 TIMES.

       01  WS-NOMBRE-TIPO              PIC X(12).

      *> ---------------------------------------------------------------
      *> Líneas del reporte (132 columnas)
      *> ---------------------------------------------------------------
       01  WS-LINEA                    PIC X(132).
       01  WS-SALTO-PAGINA             PIC X VALUE X"0C".

       01  WS-ENC-1.
           05  FILLER                  PIC X(20)
                                       VALUE "COBRA - BANCO DEMO".
           05  FILLER                  PIC X(34) VALUE SPACES.
           05  FILLER                  PIC X(24)
                                       VALUE "REPORTE DE CIERRE DIARIO".
           05  FILLER                  PIC X(42) VALUE SPACES.
           05  FILLER                  PIC X(8)  VALUE "PAGINA: ".
           05  ENC-PAGINA              PIC ZZZ9.
       01  WS-ENC-2.
           05  FILLER                  PIC X(18)
                                       VALUE "FECHA DE PROCESO: ".
           05  ENC-FECHA               PIC X(10).
           05  FILLER                  PIC X(95) VALUE SPACES.
           05  FILLER                  PIC X(9)  VALUE "REPCIERRE".
       01  WS-ENC-3.
           05  FILLER                  PIC X(10) VALUE "CUENTA".
           05  FILLER                  PIC X(1)  VALUE SPACES.
           05  FILLER                  PIC X(20) VALUE "TITULAR".
           05  FILLER                  PIC X(25)
                   VALUE "           SALDO INICIAL".
           05  FILLER                  PIC X(25)
                   VALUE "             MOVIMIENTOS".
           05  FILLER                  PIC X(25)
                   VALUE "               INTERESES".
           05  FILLER                  PIC X(25)
                   VALUE "             SALDO FINAL".
       01  WS-ENC-4                    PIC X(132) VALUE ALL "=".

       01  WS-DETALLE.
           05  DET-CUENTA              PIC X(10).
           05  FILLER                  PIC X(1)  VALUE SPACES.
           05  DET-TITULAR             PIC X(20).
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  DET-INICIAL             PIC ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99-.
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  DET-MOVIMIENTO          PIC ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99-.
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  DET-INTERES             PIC ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99-.
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  DET-FINAL               PIC ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99-.
           05  DET-MARCA               PIC X.

       01  WS-SEPARADOR.
           05  FILLER                  PIC X(31) VALUE SPACES.
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  FILLER                  PIC X(23) VALUE ALL "-".
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  FILLER                  PIC X(23) VALUE ALL "-".
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  FILLER                  PIC X(23) VALUE ALL "-".
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  FILLER                  PIC X(23) VALUE ALL "-".

       01  WS-RENGLON-TOTAL.
           05  TOT-ETIQUETA            PIC X(31).
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  TOT-INICIAL             PIC ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99-.
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  TOT-MOVIMIENTO          PIC ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99-.
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  TOT-INTERES             PIC ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99-.
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  TOT-FINAL               PIC ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99-.

       01  WS-RENGLON-RECHAZO.
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  RR-CODIGO               PIC X(5).
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  RR-MOTIVO               PIC X(34).
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  RR-CANTIDAD             PIC ZZZ,ZZZ,ZZ9.
           05  FILLER                  PIC X(2)  VALUE SPACES.
           05  RR-IMPORTE              PIC ZZZ,ZZZ,ZZZ,ZZZ,ZZ9.99-.

       01  WS-CANT-ED                  PIC ZZZ,ZZZ,ZZ9.

       PROCEDURE DIVISION.
       PRINCIPAL.
           PERFORM INICIAR
           SORT SORT-MOVS ON ASCENDING KEY SM-CUENTA
               INPUT PROCEDURE EXPLOTAR-MOVIMIENTOS
               GIVING MOVS-ORD
           SORT SORT-DET ON ASCENDING KEY SD-TIPO SD-CUENTA
               INPUT PROCEDURE CRUZAR-ARCHIVOS
               OUTPUT PROCEDURE IMPRIMIR-REPORTE
           CALL "CBL_DELETE_FILE" USING WS-RUTA-TRABAJO
           DISPLAY "REPCIERRE - Reporte de cierre: "
                   FUNCTION TRIM(WS-RUTA-REPORTE)
           MOVE WS-TOT-CUENTAS TO WS-CANT-ED
           DISPLAY "  Cuentas        : " WS-CANT-ED
           MOVE WS-PAGINA TO WS-CANT-ED
           DISPLAY "  Paginas        : " WS-CANT-ED
           IF WS-NO-CUADRAN > ZERO
               MOVE WS-NO-CUADRAN TO WS-CANT-ED
               DISPLAY "  NO CUADRAN     : " WS-CANT-ED
               MOVE 16 TO RETURN-CODE
           ELSE
               DISPLAY "  Cuadre         : OK"
               MOVE 0 TO RETURN-CODE
           END-IF
           STOP RUN.

       INICIAR.
           MOVE SPACES TO WS-FECHA-PROCESO
           ACCEPT WS-FECHA-PROCESO FROM ENVIRONMENT
               "COBRA_FECHA_PROCESO"
           IF WS-FECHA-PROCESO = SPACES
               MOVE FUNCTION CURRENT-DATE(1:8) TO WS-FECHA-PROCESO
           END-IF
           IF WS-FECHA-PROCESO IS NOT NUMERIC
               OR FUNCTION TEST-DATE-YYYYMMDD(WS-FECHA-NUM) NOT = 0
               DISPLAY "REPCIERRE ERROR: fecha de proceso invalida: "
                       WS-FECHA-PROCESO
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           STRING WS-FECHA-PROCESO(1:4) "-" WS-FECHA-PROCESO(5:2) "-"
                  WS-FECHA-PROCESO(7:2) DELIMITED BY SIZE
                  INTO ENC-FECHA

           MOVE SPACES TO WS-LINEAS-TXT
           ACCEPT WS-LINEAS-TXT FROM ENVIRONMENT "COBRA_LINEAS_PAGINA"
           IF WS-LINEAS-TXT NOT = SPACES
               AND FUNCTION TEST-NUMVAL(WS-LINEAS-TXT) = 0
               MOVE FUNCTION NUMVAL(WS-LINEAS-TXT) TO WS-MAX-LINEAS
           END-IF
           IF WS-MAX-LINEAS < 10
               MOVE 10 TO WS-MAX-LINEAS
           END-IF

           MOVE SPACES TO WS-RUTA-REPORTE
           ACCEPT WS-RUTA-REPORTE FROM ENVIRONMENT "DD_REPORTE"
           IF WS-RUTA-REPORTE = SPACES
               MOVE "REPORTE" TO WS-RUTA-REPORTE
           END-IF
           MOVE SPACES TO WS-RUTA-TRABAJO
           STRING FUNCTION TRIM(WS-RUTA-REPORTE) ".movs.tmp"
                  DELIMITED BY SIZE INTO WS-RUTA-TRABAJO

           INITIALIZE WS-TOTAL WS-CONTROL WS-RECHAZOS
                      WS-RCH-TOT-CANT WS-RCH-TOT-IMPORTE.

      *> ---------------------------------------------------------------
      *> SORT 1 - INPUT: un registro por cuenta afectada
      *> ---------------------------------------------------------------
       EXPLOTAR-MOVIMIENTOS.
           OPEN INPUT APLICADAS
           IF FS-APL NOT = "00" AND FS-APL NOT = "05"
               DISPLAY "REPCIERRE ERROR: OPEN APLICADAS FILE STATUS "
                       FS-APL
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           MOVE "N" TO WS-FIN-ARCHIVO
           PERFORM UNTIL WS-EOF
               READ APLICADAS INTO REG-TRANSACCION
                   AT END
                       SET WS-EOF TO TRUE
                   NOT AT END
                       PERFORM EXPLOTAR-UNO
               END-READ
               IF FS-APL NOT = "00" AND FS-APL NOT = "10"
                   DISPLAY "REPCIERRE ERROR: READ APLICADAS "
                           "FILE STATUS " FS-APL
                   MOVE 12 TO RETURN-CODE
                   STOP RUN
               END-IF
           END-PERFORM
           CLOSE APLICADAS.

       EXPLOTAR-UNO.
           MOVE TRN-CUENTA TO SM-CUENTA
           MOVE ZERO       TO SM-MOVIMIENTO SM-INTERES
           EVALUATE TRUE
               WHEN TRN-DEPOSITO
                   MOVE TRN-IMPORTE TO SM-MOVIMIENTO
                   ADD 1 TO WS-MOVS-APLICADOS
                   RELEASE SM-REG
               WHEN TRN-RETIRO
               WHEN TRN-COMISION
                   COMPUTE SM-MOVIMIENTO = - TRN-IMPORTE
                   ADD 1 TO WS-MOVS-APLICADOS
                   RELEASE SM-REG
               WHEN TRN-TRANSFERENCIA
                   COMPUTE SM-MOVIMIENTO = - TRN-IMPORTE
                   RELEASE SM-REG
                   MOVE TRN-CTA-DESTINO TO SM-CUENTA
                   MOVE TRN-IMPORTE     TO SM-MOVIMIENTO
                   RELEASE SM-REG
                   ADD 1 TO WS-MOVS-APLICADOS
               WHEN TRN-INTERES
                   MOVE TRN-IMPORTE TO SM-INTERES
                   ADD 1 TO WS-ABONOS-INTERES
                   RELEASE SM-REG
               WHEN OTHER
                   ADD 1 TO WS-TIPOS-DESCONOCIDOS
           END-EVALUATE.

      *> ---------------------------------------------------------------
      *> SORT 2 - INPUT: match-merge de maestro inicial, maestro final
      *> y movimientos ordenados. Toda clave que aparezca en cualquiera
      *> de los tres genera un renglón (full outer join).
      *> ---------------------------------------------------------------
       CRUZAR-ARCHIVOS.
           OPEN INPUT MAESTRO-INI
           IF FS-INI NOT = "00"
               DISPLAY "REPCIERRE ERROR: OPEN MAESTROINI FILE STATUS "
                       FS-INI
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           OPEN INPUT MAESTRO
           IF FS-FIN NOT = "00"
               DISPLAY "REPCIERRE ERROR: OPEN MAESTRO FILE STATUS "
                       FS-FIN
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           OPEN INPUT MOVS-ORD
           IF FS-MOV NOT = "00"
               DISPLAY "REPCIERRE ERROR: OPEN MOVS-ORD FILE STATUS "
                       FS-MOV
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF

           PERFORM LEER-INI
           PERFORM LEER-FIN
           PERFORM LEER-MOV
           PERFORM UNTIL WS-K-INI = HIGH-VALUES
                     AND WS-K-FIN = HIGH-VALUES
                     AND WS-K-MOV = HIGH-VALUES
               PERFORM CRUZAR-UNA-CUENTA
           END-PERFORM

           CLOSE MAESTRO-INI MAESTRO MOVS-ORD.

       CRUZAR-UNA-CUENTA.
           MOVE WS-K-INI TO WS-K-ACTUAL
           IF WS-K-FIN < WS-K-ACTUAL
               MOVE WS-K-FIN TO WS-K-ACTUAL
           END-IF
           IF WS-K-MOV < WS-K-ACTUAL
               MOVE WS-K-MOV TO WS-K-ACTUAL
           END-IF

           MOVE SPACES     TO SD-REG
           MOVE "?"        TO SD-TIPO
           MOVE WS-K-ACTUAL TO SD-CUENTA
           MOVE ZERO TO SD-INICIAL SD-MOVIMIENTO SD-INTERES SD-FINAL

           IF WS-K-INI = WS-K-ACTUAL
               MOVE INI-TIPO    TO SD-TIPO
               MOVE INI-TITULAR TO SD-TITULAR
               MOVE INI-SALDO   TO SD-INICIAL
               PERFORM LEER-INI
           END-IF
           IF WS-K-FIN = WS-K-ACTUAL
               MOVE CTA-TIPO    TO SD-TIPO
               MOVE CTA-TITULAR TO SD-TITULAR
               MOVE CTA-SALDO   TO SD-FINAL
               PERFORM LEER-FIN
           ELSE
               ADD 1 TO WS-SIN-MAESTRO-FINAL
           END-IF
           PERFORM UNTIL WS-K-MOV NOT = WS-K-ACTUAL
               ADD MO-MOVIMIENTO TO SD-MOVIMIENTO
               ADD MO-INTERES    TO SD-INTERES
               PERFORM LEER-MOV
           END-PERFORM

           RELEASE SD-REG.

       LEER-INI.
           READ MAESTRO-INI NEXT
               AT END MOVE HIGH-VALUES TO WS-K-INI
               NOT AT END MOVE INI-NUMERO TO WS-K-INI
           END-READ
           IF FS-INI NOT = "00" AND FS-INI NOT = "10"
               DISPLAY "REPCIERRE ERROR: READ MAESTROINI FILE STATUS "
                       FS-INI
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF.

       LEER-FIN.
           READ MAESTRO NEXT
               AT END MOVE HIGH-VALUES TO WS-K-FIN
               NOT AT END MOVE CTA-NUMERO TO WS-K-FIN
           END-READ
           IF FS-FIN NOT = "00" AND FS-FIN NOT = "10"
               DISPLAY "REPCIERRE ERROR: READ MAESTRO FILE STATUS "
                       FS-FIN
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF.

       LEER-MOV.
           READ MOVS-ORD
               AT END MOVE HIGH-VALUES TO WS-K-MOV
               NOT AT END MOVE MO-CUENTA TO WS-K-MOV
           END-READ
           IF FS-MOV NOT = "00" AND FS-MOV NOT = "10"
               DISPLAY "REPCIERRE ERROR: READ MOVS-ORD FILE STATUS "
                       FS-MOV
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF.

      *> ---------------------------------------------------------------
      *> SORT 2 - OUTPUT: impresión con cortes de control por tipo
      *> ---------------------------------------------------------------
       IMPRIMIR-REPORTE.
           OPEN OUTPUT REPORTE
           IF FS-REP NOT = "00"
               DISPLAY "REPCIERRE ERROR: OPEN REPORTE FILE STATUS "
                       FS-REP
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           MOVE WS-MAX-LINEAS TO WS-LINEAS

           SET WS-HAY-DETALLE TO TRUE
           PERFORM DEVOLVER-DETALLE
           PERFORM UNTIL WS-SIN-DETALLE
               IF WS-PRIMER-GRUPO = "S" OR SD-TIPO NOT = WS-TIPO-ACTUAL
                   IF WS-PRIMER-GRUPO = "N"
                       PERFORM IMPRIMIR-SUBTOTAL
                   END-IF
                   MOVE "N"     TO WS-PRIMER-GRUPO
                   MOVE SD-TIPO TO WS-TIPO-ACTUAL
                   INITIALIZE WS-SUBTOTAL
                   PERFORM IMPRIMIR-ENCABEZADO-GRUPO
               END-IF
               PERFORM IMPRIMIR-DETALLE
               PERFORM DEVOLVER-DETALLE
           END-PERFORM

           IF WS-PRIMER-GRUPO = "N"
               PERFORM IMPRIMIR-SUBTOTAL
           END-IF
           MOVE "N" TO WS-EN-GRUPO
           PERFORM IMPRIMIR-TOTAL-GENERAL
           PERFORM IMPRIMIR-RECHAZOS
           PERFORM IMPRIMIR-CUADRE
           CLOSE REPORTE.

       DEVOLVER-DETALLE.
           RETURN SORT-DET
               AT END SET WS-SIN-DETALLE TO TRUE
           END-RETURN.

       IMPRIMIR-ENCABEZADO-GRUPO.
           PERFORM NOMBRE-DEL-TIPO
           MOVE SPACES TO WS-LINEA
           PERFORM ESCRIBIR-LINEA
           MOVE SPACES TO WS-LINEA
           STRING "TIPO DE CUENTA: " WS-NOMBRE-TIPO
                  DELIMITED BY SIZE INTO WS-LINEA
           PERFORM ESCRIBIR-LINEA
      *>   A partir de aquí, un salto de página repite el tipo
           MOVE "S" TO WS-EN-GRUPO.

       NOMBRE-DEL-TIPO.
           EVALUATE WS-TIPO-ACTUAL
               WHEN "A"   MOVE "AHORRO"     TO WS-NOMBRE-TIPO
               WHEN "C"   MOVE "CHEQUES"    TO WS-NOMBRE-TIPO
               WHEN "?"   MOVE "SIN MAESTRO" TO WS-NOMBRE-TIPO
               WHEN OTHER MOVE "OTRO"       TO WS-NOMBRE-TIPO
           END-EVALUATE.

       IMPRIMIR-DETALLE.
           MOVE SD-CUENTA     TO DET-CUENTA
           MOVE SD-TITULAR    TO DET-TITULAR
           MOVE SD-INICIAL    TO DET-INICIAL
           MOVE SD-MOVIMIENTO TO DET-MOVIMIENTO
           MOVE SD-INTERES    TO DET-INTERES
           MOVE SD-FINAL      TO DET-FINAL
           MOVE SPACE         TO DET-MARCA
           COMPUTE WS-ESPERADO = SD-INICIAL + SD-MOVIMIENTO
                               + SD-INTERES
           IF WS-ESPERADO NOT = SD-FINAL
               MOVE "*" TO DET-MARCA
               ADD 1 TO WS-NO-CUADRAN
           END-IF
           MOVE WS-DETALLE TO WS-LINEA
           PERFORM ESCRIBIR-LINEA

           ADD 1             TO WS-SUB-CUENTAS    WS-TOT-CUENTAS
           ADD SD-INICIAL    TO WS-SUB-INICIAL    WS-TOT-INICIAL
           ADD SD-MOVIMIENTO TO WS-SUB-MOVIMIENTO WS-TOT-MOVIMIENTO
           ADD SD-INTERES    TO WS-SUB-INTERES    WS-TOT-INTERES
           ADD SD-FINAL      TO WS-SUB-FINAL      WS-TOT-FINAL.

       IMPRIMIR-SUBTOTAL.
           MOVE WS-SEPARADOR TO WS-LINEA
           PERFORM ESCRIBIR-LINEA
           MOVE WS-SUB-CUENTAS TO WS-CANT-ED
           MOVE SPACES TO TOT-ETIQUETA
           STRING "SUBTOTAL " FUNCTION TRIM(WS-NOMBRE-TIPO)
                  " (" FUNCTION TRIM(WS-CANT-ED) ")"
                  DELIMITED BY SIZE INTO TOT-ETIQUETA
           MOVE WS-SUB-INICIAL    TO TOT-INICIAL
           MOVE WS-SUB-MOVIMIENTO TO TOT-MOVIMIENTO
           MOVE WS-SUB-INTERES    TO TOT-INTERES
           MOVE WS-SUB-FINAL      TO TOT-FINAL
           MOVE WS-RENGLON-TOTAL TO WS-LINEA
           PERFORM ESCRIBIR-LINEA
           MOVE "N" TO WS-EN-GRUPO.

       IMPRIMIR-TOTAL-GENERAL.
           MOVE SPACES TO WS-LINEA
           PERFORM ESCRIBIR-LINEA
           MOVE WS-ENC-4 TO WS-LINEA
           PERFORM ESCRIBIR-LINEA
           MOVE WS-TOT-CUENTAS TO WS-CANT-ED
           MOVE SPACES TO TOT-ETIQUETA
           STRING "TOTAL GENERAL (" FUNCTION TRIM(WS-CANT-ED) ")"
                  DELIMITED BY SIZE INTO TOT-ETIQUETA
           MOVE WS-TOT-INICIAL    TO TOT-INICIAL
           MOVE WS-TOT-MOVIMIENTO TO TOT-MOVIMIENTO
           MOVE WS-TOT-INTERES    TO TOT-INTERES
           MOVE WS-TOT-FINAL      TO TOT-FINAL
           MOVE WS-RENGLON-TOTAL TO WS-LINEA
           PERFORM ESCRIBIR-LINEA
           MOVE WS-ENC-4 TO WS-LINEA
           PERFORM ESCRIBIR-LINEA.

       IMPRIMIR-RECHAZOS.
           OPEN INPUT RECHAZOS
           IF FS-RCH NOT = "00" AND FS-RCH NOT = "05"
               DISPLAY "REPCIERRE ERROR: OPEN RECHAZOS FILE STATUS "
                       FS-RCH
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           MOVE "N" TO WS-FIN-ARCHIVO
           PERFORM UNTIL WS-EOF
               READ RECHAZOS
                   AT END
                       SET WS-EOF TO TRUE
                   NOT AT END
                       PERFORM ACUMULAR-RECHAZO
               END-READ
           END-PERFORM
           CLOSE RECHAZOS

           MOVE SPACES TO WS-LINEA
           PERFORM ESCRIBIR-LINEA
           MOVE "RESUMEN DE RECHAZOS" TO WS-LINEA
           PERFORM ESCRIBIR-LINEA
           MOVE SPACES TO WS-LINEA
           STRING "  CODIGO   MOTIVO" DELIMITED BY SIZE
                  INTO WS-LINEA
           MOVE "   CANTIDAD                 IMPORTE"
               TO WS-LINEA(46:35)
           PERFORM ESCRIBIR-LINEA
           PERFORM VARYING WS-IX FROM 1 BY 1 UNTIL WS-IX > 7
               MOVE SPACES TO RR-CODIGO
               STRING "R0" WS-IX DELIMITED BY SIZE INTO RR-CODIGO
               MOVE WS-MOTIVO(WS-IX)      TO RR-MOTIVO
               MOVE WS-RCH-CANT(WS-IX)    TO RR-CANTIDAD
               MOVE WS-RCH-IMPORTE(WS-IX) TO RR-IMPORTE
               MOVE WS-RENGLON-RECHAZO TO WS-LINEA
               PERFORM ESCRIBIR-LINEA
           END-PERFORM
           MOVE "TOTAL"            TO RR-CODIGO
           MOVE SPACES             TO RR-MOTIVO
           MOVE WS-RCH-TOT-CANT    TO RR-CANTIDAD
           MOVE WS-RCH-TOT-IMPORTE TO RR-IMPORTE
           MOVE WS-RENGLON-RECHAZO TO WS-LINEA
           PERFORM ESCRIBIR-LINEA.

       ACUMULAR-RECHAZO.
           ADD 1 TO WS-RCH-TOT-CANT
           IF RCH-CODIGO-VALIDO
               MOVE RCH-CODIGO(3:1) TO WS-IX
               ADD 1 TO WS-RCH-CANT(WS-IX)
               MOVE RCH-TRANSACCION TO REG-TRANSACCION
               IF TRN-IMPORTE IS NUMERIC
                   ADD TRN-IMPORTE TO WS-RCH-IMPORTE(WS-IX)
                                      WS-RCH-TOT-IMPORTE
               END-IF
           END-IF.

       IMPRIMIR-CUADRE.
           MOVE SPACES TO WS-LINEA
           PERFORM ESCRIBIR-LINEA
           MOVE SPACES TO WS-LINEA
           IF WS-NO-CUADRAN = ZERO
               STRING "CUADRE: OK  (saldo inicial + movimientos + "
                      "intereses = saldo final)"
                      DELIMITED BY SIZE INTO WS-LINEA
           ELSE
               MOVE WS-NO-CUADRAN TO WS-CANT-ED
               STRING "CUADRE: NO CUADRA  ("
                      FUNCTION TRIM(WS-CANT-ED)
                      " cuenta(s) marcadas con *)"
                      DELIMITED BY SIZE INTO WS-LINEA
           END-IF
           PERFORM ESCRIBIR-LINEA

           MOVE SPACES TO WS-LINEA
           MOVE WS-MOVS-APLICADOS TO WS-CANT-ED
           STRING "Movimientos aplicados: " FUNCTION TRIM(WS-CANT-ED)
                  DELIMITED BY SIZE INTO WS-LINEA
           MOVE WS-ABONOS-INTERES TO WS-CANT-ED
           STRING "Abonos de interes: " FUNCTION TRIM(WS-CANT-ED)
                  DELIMITED BY SIZE INTO WS-LINEA(40:40)
           PERFORM ESCRIBIR-LINEA

           IF WS-TIPOS-DESCONOCIDOS > ZERO
               MOVE SPACES TO WS-LINEA
               MOVE WS-TIPOS-DESCONOCIDOS TO WS-CANT-ED
               STRING "AVISO: movimientos con tipo desconocido "
                      "ignorados: " FUNCTION TRIM(WS-CANT-ED)
                      DELIMITED BY SIZE INTO WS-LINEA
               PERFORM ESCRIBIR-LINEA
           END-IF.

      *> ---------------------------------------------------------------
      *> Paginación: toda línea pasa por aquí
      *> ---------------------------------------------------------------
       ESCRIBIR-LINEA.
           IF WS-LINEAS >= WS-MAX-LINEAS
               PERFORM NUEVA-PAGINA
           END-IF
           WRITE REG-REPORTE FROM WS-LINEA
           IF FS-REP NOT = "00"
               DISPLAY "REPCIERRE ERROR: WRITE REPORTE FILE STATUS "
                       FS-REP
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           ADD 1 TO WS-LINEAS.

       NUEVA-PAGINA.
           IF WS-PAGINA > ZERO
               WRITE REG-REPORTE FROM WS-SALTO-PAGINA
           END-IF
           ADD 1 TO WS-PAGINA
           MOVE WS-PAGINA TO ENC-PAGINA
           WRITE REG-REPORTE FROM WS-ENC-1
           WRITE REG-REPORTE FROM WS-ENC-2
           WRITE REG-REPORTE FROM WS-ENC-4
           WRITE REG-REPORTE FROM WS-ENC-3
           WRITE REG-REPORTE FROM WS-ENC-4
           MOVE 5 TO WS-LINEAS
           IF WS-EN-GRUPO = "S"
               MOVE SPACES TO REG-REPORTE
               STRING "TIPO DE CUENTA: " FUNCTION TRIM(WS-NOMBRE-TIPO)
                      " (CONTINUACION)" DELIMITED BY SIZE
                      INTO REG-REPORTE
               WRITE REG-REPORTE
               ADD 1 TO WS-LINEAS
           END-IF.
