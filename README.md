# COBRA

[![CI](https://github.com/AxelEspinosa94/COBRA/actions/workflows/ci.yml/badge.svg)](https://github.com/AxelEspinosa94/COBRA/actions/workflows/ci.yml)
![COBOL](https://img.shields.io/badge/COBOL-GnuCOBOL%203.1-00629B)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![pytest](https://img.shields.io/badge/tested%20with-pytest-0A9EDC?logo=pytest&logoColor=white)
![Top language](https://img.shields.io/github/languages/top/AxelEspinosa94/COBRA)
![License](https://img.shields.io/badge/license-MIT-green)

**COBOL Batch + REST API**: a COBOL banking batch-processing core, exposed through a modern Python API (FastAPI).

> 🚧 **Work in progress.** The COBOL batch core is complete; the API layer is next. Progress is tracked on the [project board](../../projects) and in the [milestones](../../milestones).

---

## Why this project?

A large share of the world's financial systems still runs on COBOL. Rewriting them is expensive and risky, so the most common strategy is to **modernize without rewriting**: keep the proven core and wrap it with modern interfaces.

COBRA is a use case for that strategy:

- The **COBOL core** does what COBOL does best: process batches of transactions over indexed files with exact decimal arithmetic.
- The **Python layer** exposes that core as a REST API without touching the business logic.

The design can be extended to other domains that rely on batch processing, such as payroll, insurance or inventory.

---

## Architecture

```mermaid
flowchart LR
    C[HTTP client] -->|JSON| API[FastAPI<br/>api/]
    API -->|subprocess| CONS[CONSCTA<br/>account lookup]
    API -->|writes record| TIN[(Pending<br/>transactions)]
    API -->|triggers| BATCH[batch_diario.sh]

    subgraph COBOL core
        BATCH --> VAL[VALTRAN<br/>validation]
        VAL --> PROC[PROCTRAN<br/>posting]
        PROC --> INT[INTERES<br/>interest]
        INT --> REP[REPCIERRE<br/>report]
    end

    TIN --> VAL
    VAL -->|invalid| RECH[(Rejections)]
    PROC <--> MAE[(Account master<br/>indexed)]
    INT <--> MAE
    CONS --> MAE
    REP --> OUT[/End-of-day report<br/>132 columns/]
```

### Daily batch flow

| Step | Program | Description |
|------|---------|-------------|
| 0 | `CARGACTA` | Initial load: converts the sequential accounts file into the indexed master file (first run only) |
| 1 | `VALTRAN` | Checks each transaction against the master and sends invalid ones to the rejections file |
| 2 | `PROCTRAN` | Posts deposits, withdrawals, transfers and fees to the master |
| 3 | `INTERES` | Calculates and credits daily interest on savings accounts (actual/360), using the `CALCINT` subprogram |
| 4 | `REPCIERRE` | Generates the end-of-day report with control breaks, totals and balance reconciliation |

`scripts/batch_diario.sh` chains steps 1–4 the way a JCL job would. It follows the usual JCL return-code convention: `0` = OK, `4` = warning (e.g. some transactions were rejected), `8` or more = error. If a step returns more than 4, the chain stops and the master is restored from the backup taken at the start of the day.

---

## Repository structure

```
COBRA/
├── src/                 # COBOL programs (.cbl)
├── copybooks/           # Shared record definitions (.cpy)
├── data/
│   ├── entrada/         # Sample input files (versioned)
│   └── salida/          # Batch output (not versioned)
├── docs/                # Cheatsheets and a sample end-of-day report
├── tests/
│   ├── python/          # pytest suite (data tools + end-to-end COBOL tests)
│   ├── fixtures/        # Fixed input data for tests
│   └── golden/          # Expected outputs (regression tests)
├── api/                 # FastAPI service (M4)
├── scripts/             # Data generator, COBOL linter and batch orchestrator
├── bin/                 # Compiled executables (not versioned)
├── .github/workflows/   # CI with GitHub Actions
├── Makefile
└── README.md
```

---

## Stack

| Component | Technology |
|-----------|------------|
| Batch core | COBOL (GnuCOBOL 3.x) |
| Files | Sequential and indexed (`ORGANIZATION IS INDEXED`, Berkeley DB) |
| Data tools | Python 3.12 (standard library only): copybook parser, data generator and loader |
| API | Python 3.12 + FastAPI + Pydantic (M4) |
| Testing | `pytest` (compiles and runs the COBOL programs end to end) and `diff` against golden files |
| CI | GitHub Actions |
| Packaging | Docker / Docker Compose (M4) |

---

## Requirements

- Linux or WSL (Ubuntu 24.04 recommended; 22.04 needs Python 3.12 from another source, such as the deadsnakes PPA)
- GnuCOBOL 3.x
- Python 3.12 and `pytest`
- `make` and `flock` (`flock` is preinstalled on Ubuntu)

```bash
sudo apt update
sudo apt install -y gnucobol build-essential python3.12 python3.12-venv python3-pytest
```

`build-essential` already includes `gcc` and `make`.

### Installation check

```bash
cobc --version
cobc --info | grep -i indexed
cat > hola.cbl <<'EOF'
       IDENTIFICATION DIVISION.
       PROGRAM-ID. HOLA.
       PROCEDURE DIVISION.
           DISPLAY "Hola desde COBRA".
           STOP RUN.
EOF
cobc -x hola.cbl && ./hola && rm hola hola.cbl
```

`cobc --version` should report 3.x.x, and the second command should print something like `indexed file handler : BDB`. The last one should print `Hola desde COBRA`.

---

## Usage

### Build

```bash
make            # lint + compiles every program in src/ into bin/
make info       # shows which programs were detected as executables and which as modules
make clean      # removes binaries and generated files
```

Programs whose `PROCEDURE DIVISION` receives parameters (`USING`) are detected automatically as callable subprograms and compiled as modules (`bin/NAME.so`); everything else becomes an executable. To force a program to be built as a module, use `make MODULOS_EXTRA="NAME"`.

### Quick check

```bash
make run        # runs DEMO, which calls the CALCINT module
make test       # compares each program's output with tests/golden/
```

### Test data

`scripts/generar_datos.py` reads the record layouts directly from `copybooks/`, so it adapts automatically when a copybook changes. Data files are binary (packed decimal, fixed-length records with no line breaks), so use `ver` to inspect them rather than `cat`.

```bash
# Random accounts and transactions, including deliberately invalid ones
python3 scripts/generar_datos.py generar --cuentas 100 --transacciones 1000 --semilla 42

# Convert a CSV into the binary format COBOL reads
python3 scripts/generar_datos.py cargar CUENTA my_accounts.csv

# Decode a binary file into a readable table
python3 scripts/generar_datos.py ver CUENTA data/entrada/cuentas.dat -n 10
```

`make datos` runs the generator with a fixed seed and processing date, so the result is always the same. The date can be changed with `make datos FECHA_PROCESO=20261231`; making the account and transaction counts configurable the same way is a pending improvement.

### Run the daily batch

First, a one-time initial load of the master file (the current, canonical state of every account, which persists from day to day):

```bash
make datos      # generates data/entrada/cuentas.dat and transacciones.dat
make maestro    # CARGACTA: loads them into data/salida/maestro.idx
```

Then, the whole day in one command:

```bash
make batch
```

Or calling the orchestrator directly:

```bash
./scripts/batch_diario.sh -f 20261107
```

| Option | Description | Default |
|--------|-------------|---------|
| `-f AAAAMMDD` | Processing date | today |
| `-t FILE` | Transactions file | `data/entrada/transacciones.dat` |
| `-d DIR` | Data directory (master and daily outputs) | `data/salida` |
| `-b DIR` | Binaries directory | `bin` |
| `-F` | Reprocess a date that was already completed | |

Each date gets its own folder, `data/salida/AAAAMMDD/`, with the master backup, valid and rejected transactions, applied transactions, the report `cierre.txt` and the log `batch.log`.

Each date can only be processed once, since running `INTERES` twice would credit interest twice. To run a date again, use `-F` (or `make batch FORZAR=1`): the master is first restored to how it was at the start of that day.

### Running the steps one by one

Useful for debugging a single program. Outputs go straight to `data/salida/`:

```bash
make datos && make maestro
make respaldo   # snapshot of the master; REPCIERRE uses it as the opening balance
make validar
make aplicar
make interes
make reporte
```

**`make validar` (`VALTRAN`).** Looks up every transaction's account in the master and splits the input into `VALIDAS` (the input for `PROCTRAN`) and `RECHAZOS` (see [Rejection codes](#rejection-codes)).

**`make aplicar` (`PROCTRAN`).** Applies the valid transactions to the master with `REWRITE` and appends its own rejections (insufficient funds) to `RECHAZOS`. Overdrafts are not allowed, and a transfer updates both accounts or neither. At the end it checks that the master reconciles: final balances = opening balances + deposits − withdrawals − fees.

**`make interes` (`INTERES`).** Credits one day of interest to every active savings account with a positive balance. Each credit is also recorded as a transaction of type `I`, for auditing. The calculation is done by the `CALCINT` subprogram, invoked with `CALL`:

$$
I = \frac{S \times r}{360}
$$

where $I$ is the interest for the day, $S$ the account balance and $r$ the annual rate as a decimal (for example, `0.0850` for 8.5%). The result is rounded to 2 decimals, with halves rounded up (COBOL `ROUNDED`).

**`make reporte` (`REPCIERRE`).** Generates the end-of-day report using classic COBOL techniques:

1. A first `SORT` orders the applied transactions by account. Each transfer is split into two records: a debit to the source account and a credit to the destination.
2. A second `SORT` orders by account type and number. Its `INPUT PROCEDURE` match-merges three files sorted by account: the opening master, the closing master and the sorted transactions.
3. Its `OUTPUT PROCEDURE` prints the report, with control breaks and subtotals by account type and page breaks with repeated headers.

Every account is checked: opening balance + transactions + interest = closing balance. Accounts that do not reconcile are marked with `*`, and the program ends with return code 16. See a [sample report](docs/ejemplo-cierre.txt).

### Start the API (M4)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r api/requirements.txt
uvicorn api.main:app --reload
```

Or with Docker:

```bash
docker compose up
```

Interactive documentation will be available at `http://localhost:8000/docs`.


### Account query

To make a query to maestro from the API it has been created the file `CONSCTA.cbl` which will look up for account number and will return a single line if the account exists.

```bash
make consulta CUENTA=XXXXXX
```

### Tests

```bash
make test       # golden-file regression of the COBOL programs
make test-py    # pytest: copybook parser, data generator, and every batch program end to end
```

The pytest suite compiles the COBOL programs, runs them on generated data and compares their results against independent calculations in Python (balances, interest, rejection codes and the report).

---

## API (proposed)

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET`  | `/cuentas/{numero}` | Account balance and status lookup |
| `POST` | `/transacciones` | Queues a transaction for the next batch run |
| `POST` | `/batch/ejecutar` | Triggers the daily batch |
| `GET`  | `/batch/ultimo-reporte` | Returns the latest end-of-day report |
| `GET`  | `/health` | Service health check |

---

## Rejection codes

Rejected transactions are written to the rejections file (`RECHAZO.cpy`, 160 bytes): the original transaction byte for byte, plus a code, a description and the processing date.

| Code | Reason | Detected by |
|------|--------|-------------|
| `R01` | Source account does not exist | `VALTRAN` |
| `R02` | Source account is blocked or closed | `VALTRAN` |
| `R03` | Amount is zero, negative or not numeric | `VALTRAN` |
| `R04` | Insufficient funds | `PROCTRAN` |
| `R05` | Unrecognized transaction type | `VALTRAN` |
| `R06` | Transfer: destination does not exist, is not active, or equals the source | `VALTRAN` |
| `R07` | Invalid date or time | `VALTRAN` |

**Precedence.** When a transaction breaks several rules, `VALTRAN` reports only the first one, in this order: `R01` → `R02` → `R05` → `R03` → `R06` → `R07`.

**Why R04 is not validated up front.** Whether there are enough funds depends on the order in which transactions are applied (a deposit earlier in the day can cover a later withdrawal), so it is checked by `PROCTRAN` while posting.

---

## Roadmap

- [x] **M1 - Setup:** structure, Makefile and CI
- [x] **M2 - Batch core:** copybooks, initial load, validation, posting, interest, report and orchestrator
- [X] **M3 - Batch tests:** golden-file regression and edge cases
- [ ] **M4 - API layer:** FastAPI, account lookup subprogram and Docker
- [ ] **M5 - Documentation:** demo and design decisions

---

## License

MIT