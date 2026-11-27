      *> ---------------------------------------------------------------
      *> LISTMAE - Utileria: vuelca el maestro indexado a un archivo
      *>           secuencial plano (registros CUENTA de 80 bytes),
      *>           en orden de clave.
      *>
      *>   Entrada : MAESTRO   indexado (CUENTA)
      *>   Salida  : LISTADO   secuencial (CUENTA)
      *>
      *>   El archivo indexado (Berkeley DB) no es comparable byte a
      *>   byte entre corridas; el volcado si lo es. Se usa en las
      *>   pruebas golden y para inspeccionar el maestro con:
      *>     generar_datos.py ver CUENTA <listado>
      *>
      *>   RETURN-CODE   0  correcto      12  error de E/S
      *> ---------------------------------------------------------------
       IDENTIFICATION DIVISION.
       PROGRAM-ID. LISTMAE.

       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT MAESTRO ASSIGN TO "MAESTRO"
               ORGANIZATION IS INDEXED
               ACCESS MODE IS SEQUENTIAL
               RECORD KEY IS CTA-NUMERO
               FILE STATUS IS FS-MAESTRO.
           SELECT LISTADO ASSIGN TO "LISTADO"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS FS-LISTADO.

       DATA DIVISION.
       FILE SECTION.
       FD  MAESTRO.
       COPY CUENTA.

       FD  LISTADO.
       01  REG-LISTADO                 PIC X(80).

       WORKING-STORAGE SECTION.
       01  FS-MAESTRO                  PIC XX.
           88  FS-MAESTRO-OK                   VALUE "00".
           88  FS-MAESTRO-FIN                  VALUE "10".
       01  FS-LISTADO                  PIC XX.
           88  FS-LISTADO-OK                   VALUE "00".
       01  WS-CUENTAS                  PIC 9(9) VALUE 0.

       PROCEDURE DIVISION.
       PRINCIPAL.
           OPEN INPUT MAESTRO
           IF NOT FS-MAESTRO-OK
               DISPLAY "LISTMAE ERROR: OPEN MAESTRO FILE STATUS "
                       FS-MAESTRO
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           OPEN OUTPUT LISTADO
           IF NOT FS-LISTADO-OK
               DISPLAY "LISTMAE ERROR: OPEN LISTADO FILE STATUS "
                       FS-LISTADO
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF

           READ MAESTRO NEXT
           PERFORM UNTIL FS-MAESTRO-FIN
               IF NOT FS-MAESTRO-OK
                   DISPLAY "LISTMAE ERROR: READ MAESTRO FILE STATUS "
                           FS-MAESTRO
                   MOVE 12 TO RETURN-CODE
                   STOP RUN
               END-IF
               WRITE REG-LISTADO FROM REG-CUENTA
               IF NOT FS-LISTADO-OK
                   DISPLAY "LISTMAE ERROR: WRITE LISTADO FILE STATUS "
                           FS-LISTADO
                   MOVE 12 TO RETURN-CODE
                   STOP RUN
               END-IF
               ADD 1 TO WS-CUENTAS
               READ MAESTRO NEXT
           END-PERFORM

           CLOSE MAESTRO LISTADO
           DISPLAY "LISTMAE: " WS-CUENTAS " cuentas volcadas"
           MOVE 0 TO RETURN-CODE
           STOP RUN.
