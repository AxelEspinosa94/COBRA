# Escenarios de prueba (golden)

Cada carpeta es un escenario del batch diario: `cuentas.csv`, `transacciones.csv`
y `fecha`. `make test` lo corre completo y compara sus salidas contra
`tests/golden/<escenario>/`. Para agregar uno, crea la carpeta, corre
`make golden-batch ESCENARIO=<nombre>` y **revisa** lo generado antes de commitear.

| Escenario | Qué prueba | Resultado esperado |
|-----------|------------|--------------------|
| `dia_normal` | Día típico: 30 cuentas, 250 transacciones generadas con semilla fija | Los 7 códigos de rechazo, intereses y cuadre OK |
| `retiro_exacto` | Retiro, transferencia y comisión por el saldo exacto, y luego un centavo más | Saldo 0.00; el centavo extra se rechaza con R04 |
| `transferencia_misma_cuenta` | Transferencia a sí misma y a destinos bloqueado, cerrado e inexistente | R06 en todos; la que además no tiene saldo también da R06 (precedencia sobre R04) |
| `cuenta_bloqueada_en_lote` | Transacciones de cuentas bloqueadas y cerradas intercaladas con válidas | Origen no activo → R02, destino no activo → R06; las válidas se aplican y las demás cuentas no cambian ni de fecha |
| `redondeo_limite` | Intereses que caen justo en x.xx5 y casos que redondean a cero | 0.005 → 0.01, 0.015 → 0.02; interés 0.00 no genera movimiento; se calcula sobre el saldo después de los movimientos del día |
| `archivo_vacio` | Día sin transacciones | Batch con RC 0, solo abonos de interés, reporte cuadrado |
| `saldo_maximo` | Saldos en el límite de `PIC S9(11)V99` (99,999,999,999.99) | Depósito o transferencia que desborda → R03 sin mover nada; interés que desbordaría no se abona (RC 4); el reporte muestra el máximo completo |

Nota: en el diseño actual ninguna transacción cambia el estatus de una cuenta,
así que una cuenta no puede bloquearse a mitad del lote. `cuenta_bloqueada_en_lote`
prueba lo equivalente: que las cuentas no activas se rechacen sin detener al resto.
