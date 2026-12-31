# COBRA API — Contract

REST layer over the COBOL batch core. This document is the contract; the
running service also publishes it as OpenAPI at `/docs` and `/openapi.json`
(`uvicorn api.main:app --reload`).

> **Status:** implemented (M4). Run it with `make api` or
> `uvicorn api.main:app --reload`, after `make` and `make maestro`.

---

## Table of Contents

1. [Design principles](#1-design-principles)
2. [Conventions](#2-conventions)
3. [Endpoints](#3-endpoints)
   - 3.1 [GET /cuentas/{numero}](#31-get-cuentasnumero)
   - 3.2 [POST /transacciones](#32-post-transacciones)
   - 3.3 [GET /transacciones/{id}](#33-get-transaccionesid)
   - 3.4 [POST /batch/ejecutar](#34-post-batchejecutar)
   - 3.5 [GET /batch/ultimo-reporte](#35-get-batchultimo-reporte)
   - 3.6 [GET /health](#36-get-health)
4. [Errors](#4-errors)
5. [COBOL ↔ API mapping](#5-cobol--api-mapping)
6. [Transaction lifecycle](#6-transaction-lifecycle)
7. [Running the service](#7-running-the-service)

---

## 1. Design principles

**The API validates shape; COBOL validates business rules.** The API rejects
malformed requests (wrong formats, amounts that do not fit the copybooks).
Everything that needs the account master — the account exists, is active,
has enough funds, the destination is valid — stays in `VALTRAN` and
`PROCTRAN`. There is a single source of truth for business rules, so the two
layers cannot drift apart.

A consequence: a transfer to the same account is **accepted** by the API (202)
and later **rejected** by the batch with `R06`.

**Writes are asynchronous; the batch is the unit of work.** `POST
/transacciones` only queues a transaction (`202 Accepted`). It is validated and
applied in the next batch run, as in a real core banking system.

**The contract follows the copybooks.** Limits come from the `PIC` clauses, and
the allowed values come from the level-88 conditions. `tests/python/test_api_contrato.py`
fails if a copybook changes and the contract does not.

---

## 2. Conventions

| Topic | Rule |
|-------|------|
| Amounts and rates | `Decimal`, sent as **strings** in JSON (`"1500.50"`), never floats |
| Amount limits | `> 0`, at most 2 decimals and 11 integer digits (`PIC S9(11)V99`): max `"99999999999.99"` |
| Rate | 4 decimals, `0.0000`–`9.9999` (`PIC 9V9(4)`); `"0.0850"` = 8.5 % |
| Account number | 10 digits, as a string (leading zeros matter) |
| Dates | ISO 8601 (`2026-11-07`, `2026-11-07T14:30:00`), except the processing date: `AAAAMMDD` |
| Codes | One-letter COBOL codes are exposed as words (`A` → `AHORRO`) |
| Unknown fields | Rejected (`422`) |
| Errors | Always the same body (see [Errors](#4-errors)) |

---

## 3. Endpoints

| Method | Path | Success | Purpose |
|--------|------|---------|---------|
| `GET`  | `/cuentas/{numero}` | 200 | Account balance and status |
| `POST` | `/transacciones` | 202 | Queue a transaction for the next batch |
| `GET`  | `/transacciones/{id}` | 200 | Status of a queued transaction |
| `POST` | `/batch/ejecutar` | 200 | Run the daily batch |
| `GET`  | `/batch/ultimo-reporte` | 200 | End-of-day report (plain text) |
| `GET`  | `/health` | 200 | Service health |

### 3.1 GET /cuentas/{numero}

Reads the account through the COBOL subprogram `CONSCTA`. The balance reflects
the close of the last batch.

```http
GET /cuentas/0000012345
```

```json
{
  "numero": "0000012345",
  "titular": "MARIA HERNANDEZ LOPEZ",
  "tipo": "AHORRO",
  "saldo": "10002.36",
  "tasa_anual": "0.0850",
  "estatus": "ACTIVA",
  "fecha_actualizacion": "2026-11-07"
}
```

Errors: `422 VALIDACION`, `404 CUENTA_NO_ENCONTRADA`, `500 ERROR_COBOL`,
`503 SERVICIO_NO_DISPONIBLE`, `504 TIMEOUT_COBOL`.

### 3.2 POST /transacciones

```http
POST /transacciones
Content-Type: application/json

{ "cuenta": "0000012345", "tipo": "TRANSFERENCIA", "importe": "250.00", "cuenta_destino": "0000067890" }
```

| Field | Type | Rule |
|-------|------|------|
| `cuenta` | string | 10 digits |
| `tipo` | enum | `DEPOSITO`, `RETIRO`, `TRANSFERENCIA`, `COMISION` (not `INTERES`: only the batch creates it) |
| `importe` | decimal string | `> 0`, ≤ 2 decimals, ≤ 11 integer digits |
| `cuenta_destino` | string | **Required** for `TRANSFERENCIA`, **forbidden** otherwise |

`202 Accepted`:

```json
{
  "id": "A26110700001",
  "cuenta": "0000012345",
  "tipo": "TRANSFERENCIA",
  "importe": "250.00",
  "cuenta_destino": "0000067890",
  "fecha_hora": "2026-11-07T14:30:00",
  "estado": "PENDIENTE",
  "fecha_proceso": null,
  "codigo_rechazo": null,
  "motivo_rechazo": null
}
```

`id` fits `TRN-ID PIC X(12)`: `A` (created by the API) + `AAMMDD` + 5-digit sequence.
The batch uses `T…` for generated transactions and `I…` for interest credits.

Errors: `422 VALIDACION`, `503 SERVICIO_NO_DISPONIBLE`.

### 3.3 GET /transacciones/{id}

Same body as above, with the outcome once the batch has run:

```json
{ "id": "A26110700002", "estado": "RECHAZADA", "fecha_proceso": "20261107",
  "codigo_rechazo": "R04", "motivo_rechazo": "SALDO INSUFICIENTE", "...": "..." }
```

Errors: `422 VALIDACION`, `404 TRANSACCION_NO_ENCONTRADA`.

> Not in the original ticket list: added because, without it, a client that
> receives `202` would never learn whether its transaction was applied or why it
> was rejected.

### 3.4 POST /batch/ejecutar

Runs `VALTRAN → PROCTRAN → INTERES → REPCIERRE` over the pending transactions,
through `scripts/batch_diario.sh`. Synchronous: a day takes seconds.

```json
{ "fecha": "20261107" }
```

Body optional; `fecha` defaults to today. Response `200`:

```json
{
  "fecha": "20261107",
  "rc": 4,
  "estado": "COMPLETADO_CON_AVISOS",
  "pasos": [
    { "programa": "VALTRAN",   "rc": 4, "duracion_s": 0.1 },
    { "programa": "PROCTRAN",  "rc": 4, "duracion_s": 0.1 },
    { "programa": "INTERES",   "rc": 0, "duracion_s": 0.0 },
    { "programa": "REPCIERRE", "rc": 0, "duracion_s": 0.1 }
  ],
  "transacciones_aplicadas": 212,
  "transacciones_rechazadas": 38,
  "reporte": "/batch/ultimo-reporte?fecha=20261107"
}
```

| Batch RC | Result |
|----------|--------|
| 0 | `200`, `COMPLETADO` |
| 4 | `200`, `COMPLETADO_CON_AVISOS` (e.g. some transactions rejected) |
| > 4 | `500 BATCH_ABORTADO`; the master was restored, `detalle` says which step failed |

Errors: `422 VALIDACION`, `409 BATCH_EN_EJECUCION`, `409 FECHA_YA_PROCESADA`,
`500 BATCH_ABORTADO`, `503 SERVICIO_NO_DISPONIBLE`, `504 TIMEOUT_COBOL`.

Reprocessing a date (`-F` in the orchestrator) is deliberately **not** exposed.

### 3.5 GET /batch/ultimo-reporte

```http
GET /batch/ultimo-reporte?fecha=20261107
```

Returns `text/plain`: the 132-column report exactly as `REPCIERRE` wrote it.
Without `fecha`, the last processed date.

Errors: `422 VALIDACION`, `404 REPORTE_NO_ENCONTRADO`.

### 3.6 GET /health

```json
{
  "estado": "ok",
  "cobol": "cobc (GnuCOBOL) 3.1.2.0",
  "maestro_disponible": true,
  "batch_en_ejecucion": false,
  "ultima_fecha_procesada": "20261107"
}
```

`503 SERVICIO_NO_DISPONIBLE` if the master or the COBOL binaries are missing.

---

## 4. Errors

Every `4xx`/`5xx` response has the same body:

```json
{
  "codigo": "VALIDACION",
  "mensaje": "La solicitud no tiene el formato esperado",
  "detalle": [
    { "campo": "importe", "error": "Decimal input should have no more than 2 decimal places" },
    { "campo": "(solicitud)", "error": "cuenta_destino es obligatoria en una TRANSFERENCIA" }
  ]
}
```

`codigo` is stable and meant for programs; `mensaje` is for people and may change.

| HTTP | `codigo` | When |
|------|----------|------|
| 422 | `VALIDACION` | Malformed body, path or query (FastAPI's default 422 format is replaced by this one) |
| 404 | `CUENTA_NO_ENCONTRADA` | `CONSCTA` did not find the account |
| 404 | `TRANSACCION_NO_ENCONTRADA` | Unknown transaction id |
| 404 | `REPORTE_NO_ENCONTRADO` | No report for that date (or no batch has run yet) |
| 409 | `BATCH_EN_EJECUCION` | Another batch holds the lock |
| 409 | `FECHA_YA_PROCESADA` | That date was already closed |
| 500 | `BATCH_ABORTADO` | A step returned RC > 4; the master was restored |
| 500 | `ERROR_COBOL` | A COBOL program failed (I/O error, RC 12) |
| 501 | `NO_IMPLEMENTADO` | Declared but not implemented yet |
| 503 | `SERVICIO_NO_DISPONIBLE` | Master file or COBOL binaries missing |
| 504 | `TIMEOUT_COBOL` | A COBOL program exceeded its time limit |

Business rejections (`R01`–`R07`) are **not** HTTP errors: they are the
outcome of an accepted transaction, visible in `GET /transacciones/{id}`.

---

## 5. COBOL ↔ API mapping

| Copybook field | COBOL | API |
|----------------|-------|-----|
| `CTA-TIPO` | `A` / `C` | `AHORRO` / `CHEQUES` |
| `CTA-ESTATUS` | `A` / `B` / `C` | `ACTIVA` / `BLOQUEADA` / `CERRADA` |
| `TRN-TIPO` | `D` / `R` / `T` / `C` | `DEPOSITO` / `RETIRO` / `TRANSFERENCIA` / `COMISION` |
| `TRN-TIPO` | `I` | not accepted from clients (interest is created by `INTERES`) |
| `CTA-FECHA-ACT` | `AAAAMMDD` | `fecha_actualizacion` (ISO date) |
| `CTA-SALDO`, `TRN-IMPORTE` | `S9(11)V99 COMP-3` | decimal string, 2 decimals |
| `CTA-TASA-ANUAL` | `9V9(4) COMP-3` | decimal string, 4 decimals |

The maps live in `api/schemas.py` (`TIPO_CUENTA_COBOL`, `ESTATUS_COBOL`,
`TIPO_TRN_A_COBOL`).

---

## 6. Transaction lifecycle

```mermaid
stateDiagram-v2
    [*] --> PENDIENTE: POST /transacciones (202)
    PENDIENTE --> RECHAZADA: VALTRAN (R01, R02, R03, R05, R06, R07)
    PENDIENTE --> APLICADA: PROCTRAN
    PENDIENTE --> RECHAZADA: PROCTRAN (R04 insufficient funds)
    APLICADA --> [*]
    RECHAZADA --> [*]
```

---

## 7. Running the service

### Configuration

| Variable | Default | Meaning |
|----------|---------|---------|
| `COBRA_RAIZ` | repo root | Where `scripts/` and `copybooks/` live |
| `COBRA_BIN` | `$COBRA_RAIZ/bin` | Compiled COBOL programs |
| `COBRA_DATOS` | `$COBRA_RAIZ/data/salida` | Master file, queue and daily outputs |
| `COBRA_TIMEOUT_CONSULTA` | `5` | Seconds allowed for `CONSCTA` |
| `COBRA_TIMEOUT_BATCH` | `600` | Seconds allowed for the whole batch |

### Files on disk

```
data/salida/
├── maestro.idx            account master (state after the last batch)
├── pendientes.dat         transactions queued by POST /transacciones
├── lotes/AAAAMMDD.dat     queue handed to a running batch
└── AAAAMMDD/              one folder per processed date
    ├── maestro_ini.idx    backup taken before the batch
    ├── aplicadas.dat      applied transactions (+ interest credits)
    ├── rechazos.dat       rejected transactions with their R-code
    ├── lote_api.dat       the API transactions of that batch (audit)
    ├── cierre.txt         end-of-day report
    └── batch.log          orchestrator log
```

Queue records are written with the same copybook (`TRANSACCION.cpy`) that
`VALTRAN` reads, through the `scripts/cobra_data` codec.

### Concurrency

- **Batch:** the API takes its own lock (`.api-batch.lock`) before touching the
  queue, and also checks the orchestrator's lock (`.batch.lock`), so a batch
  started from the terminal is respected too. Either one held → `409 BATCH_EN_EJECUCION`.
- **Transactions posted during a batch** go to a fresh queue and wait for the next run.
- **If a batch aborts or times out**, its queue goes back to `pendientes.dat`.
  On a timeout the whole process group is killed; the next run detects the
  incomplete day and restores the master from its backup.
- **Account lookups during a batch** read that day's backup (`maestro_ini.idx`),
  which is exactly the state at the previous close. The live master may be half
  processed, and `CONSCTA` has no read lock.

### Logs

One JSON object per line on stderr, logger `cobra.api`:

```json
{"ts": "2026-12-30T05:10:21.270+00:00", "nivel": "INFO", "evento": "invocacion_cobol",
 "programa": "CONSCTA", "args": ["0000012345"], "rc": 0, "duracion_ms": 3.4, "resultado": "ok"}
```

| `evento` | When |
|----------|------|
| `invocacion_cobol` | Every call to a COBOL program or the orchestrator: `programa`, `args`, `rc`, `duracion_ms`, `resultado` (`ok`, `rc_error`, `timeout`), and `stderr` when it failed |
| `transaccion_registrada` | `POST /transacciones` accepted a transaction |
| `error_api` | Any error response: `ruta`, `codigo`, `mensaje` |

