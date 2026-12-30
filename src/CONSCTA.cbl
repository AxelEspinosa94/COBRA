      *> ---------------------------------------------------------------
      *> CONSCTA - Consulta de una cuenta del maestro (para la API)
      *>
      *>   Uso      : CONSCTA <numero-de-cuenta>      (10 digitos)
      *>   Entrada  : MAESTRO  indexado (CUENTA), abierto solo lectura
      *>              Asignacion: DD_MAESTRO
      *>
      *>   Salida (stdout), una sola linea si la cuenta existe:
      *>     numero|tipo|estatus|saldo|tasa|fecha|titular
      *>     0000012345|A|A|10002.36|0.0850|20261107|MARIA HERNANDEZ
      *>
      *>     - saldo: con signo solo si es negativo, punto decimal y sin
      *>       separador de miles; tasa con 4 decimales
      *>     - tipo y estatus: los codigos de CUENTA.cpy (A/C, A/B/C)
      *>     - titular va AL FINAL: aunque contuviera '|', el lector
      *>       corta solo en los primeros 6 separadores
      *>   Los mensajes de error van a stderr; stdout solo trae datos.
      *>
      *>   RETURN-CODE   0  cuenta encontrada
      *>                 4  cuenta no encontrada (stdout vacio)
      *>                 8  argumento invalido
      *>                12  error de E/S (p. ej. no existe el maestro)
      *> ---------------------------------------------------------------
       IDENTIFICATION DIVISION.
       PROGRAM-ID. CONSCTA.

       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT MAESTRO ASSIGN TO "MAESTRO"
               ORGANIZATION IS INDEXED
               ACCESS MODE IS RANDOM
               RECORD KEY IS CTA-NUMERO
               FILE STATUS IS FS-MAESTRO.

       DATA DIVISION.
       FILE SECTION.
       FD  MAESTRO.
       COPY CUENTA.

       WORKING-STORAGE SECTION.
       01  FS-MAESTRO                  PIC XX.
           88  FS-MAESTRO-OK                   VALUE "00".
           88  FS-MAESTRO-NO-EXISTE            VALUE "23".

       01  WS-ARGUMENTO                PIC X(40).
       01  WS-NUMERO                   PIC X(10).

       01  WS-SALDO-ED                 PIC -(12)9.99.
       01  WS-TASA-ED                  PIC 9.9999.

       PROCEDURE DIVISION.
       PRINCIPAL.
           PERFORM LEER-ARGUMENTO
           PERFORM ABRIR-MAESTRO

           MOVE WS-NUMERO TO CTA-NUMERO
           READ MAESTRO
           EVALUATE TRUE
               WHEN FS-MAESTRO-OK
                   PERFORM MOSTRAR-CUENTA
                   MOVE 0 TO RETURN-CODE
               WHEN FS-MAESTRO-NO-EXISTE
                   DISPLAY "CONSCTA: cuenta " WS-NUMERO " no encontrada"
                       UPON SYSERR
                   MOVE 4 TO RETURN-CODE
               WHEN OTHER
                   DISPLAY "CONSCTA ERROR: READ MAESTRO FILE STATUS "
                           FS-MAESTRO UPON SYSERR
                   MOVE 12 TO RETURN-CODE
           END-EVALUATE

           CLOSE MAESTRO
           STOP RUN.

       LEER-ARGUMENTO.
           MOVE SPACES TO WS-ARGUMENTO
           ACCEPT WS-ARGUMENTO FROM COMMAND-LINE
           IF WS-ARGUMENTO(11:) NOT = SPACES
               OR WS-ARGUMENTO(1:10) IS NOT NUMERIC
               DISPLAY "CONSCTA ERROR: se espera un numero de cuenta"
                       " de 10 digitos, se recibio '"
                       FUNCTION TRIM(WS-ARGUMENTO) "'" UPON SYSERR
               MOVE 8 TO RETURN-CODE
               STOP RUN
           END-IF
           MOVE WS-ARGUMENTO(1:10) TO WS-NUMERO.

       ABRIR-MAESTRO.
           OPEN INPUT MAESTRO
           IF NOT FS-MAESTRO-OK
               DISPLAY "CONSCTA ERROR: OPEN MAESTRO FILE STATUS "
                       FS-MAESTRO UPON SYSERR
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF.

       MOSTRAR-CUENTA.
           MOVE CTA-SALDO      TO WS-SALDO-ED
           MOVE CTA-TASA-ANUAL TO WS-TASA-ED
           DISPLAY CTA-NUMERO "|" CTA-TIPO "|" CTA-ESTATUS "|"
                   FUNCTION TRIM(WS-SALDO-ED) "|" WS-TASA-ED "|"
                   CTA-FECHA-ACT "|"
                   FUNCTION TRIM(CTA-TITULAR TRAILING).
