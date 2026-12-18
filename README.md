# cvs-parser — Analytic Intelligence Platform

An offline, air-gapped platform for analysing telecom records received from operators (Airtel, Jio, Vodafone Idea). Investigators upload raw **CDR**, **IPDR** and **GPRS** files of two kinds: **suspect mobile** data (records of one number) and **tower dumps** (every number seen on a cell ID in a time window). Both kinds go into the same tables, tagged by `source_type`. The platform:

1. detects each file's layout and normalises it into one standard schema,
2. stores the records in **ClickHouse**, which deletes them automatically 15 days after upload,
3. lets officers query the data in plain English through a **local LLM** (Ollama). The LLM writes SQL, and a guard checks that SQL before it runs.

The whole stack runs in Docker on a local machine (WSL 2 / Ubuntu). It needs no internet connection at runtime.

> Design documents in this repo: [CLAUDE.md](CLAUDE.md) (architecture rules), [BuissnessRequirment.md](BuissnessRequirment.md) (business requirements), [SSR.md](SSR.md) (system requirements), [specs/Plateform.md](specs/Plateform.md) (feature spec), [Data files.txt](<Data files.txt >) (sample operator file layouts) and [Prompt Notes.md](<Prompt Notes.md>) (data-source notes). This README describes **what the code does today**. Where the code differs from those documents, see [Current status & known issues](#current-status--known-issues).

---

## Table of contents

- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Getting started](#getting-started)
- [How it works](#how-it-works)
  - [1. File ingestion pipeline](#1-file-ingestion-pipeline)
  - [2. Parsers (format auto-detection)](#2-parsers-format-auto-detection)
  - [3. AI agent (Text-to-SQL)](#3-ai-agent-text-to-sql)
  - [4. Analytics endpoints](#4-analytics-endpoints)
- [Backend modules](#backend-modules)
- [Frontend modules](#frontend-modules)
- [Data model](#data-model)
- [REST API reference](#rest-api-reference)
- [Configuration](#configuration)
- [Development workflow](#development-workflow)
- [Current status & known issues](#current-status--known-issues)

---

## Architecture

```text
 Browser
   │  http://localhost (port 80)
   ▼
┌──────────────────────┐      /api/*  (nginx proxy)     ┌──────────────────────────┐
│ frontend             │ ─────────────────────────────► │ backend_api              │
│ React + Vite +       │   (the SPA currently calls      │ FastAPI + uvicorn :8001  │
│ Tailwind, on nginx   │    :8001 directly, see issues)  │ pandas / Polars parsing  │
└──────────────────────┘                                 │ sqlglot SQL guard        │
                                                         └───┬─────────┬────────┬───┘
                                    clickhouse-connect (HTTP)│         │asyncpg │ httpx
                                                             ▼         ▼        ▼
                                              ┌────────────────┐ ┌──────────┐ ┌──────────────────┐
                                              │ clickhouse_db  │ │postgres_db│ │ Ollama (LLM)     │
                                              │ forensic_logs  │ │ PostGIS   │ │ on the host:11434│
                                              │ CDR/IPDR/GPRS/ │ │ cases,SDR,│ │ qwen2.5-coder:7b │
                                              │ tower dumps    │ │ towers,   │ └──────────────────┘
                                              │ 15-day TTL     │ │ audit     │
                                              └────────────────┘ └──────────┘
```

| Service (compose name) | Container | Image / build | Port(s) on host | Role |
|---|---|---|---|---|
| `frontend` | `forensic_frontend` | [.docker/Dockerfile.frontend](.docker/Dockerfile.frontend): `node:20-alpine` build, then `nginx:alpine` | 80 | Serves the React SPA and proxies `/api/` to the backend |
| `backend_api` | `forensic_backend` | [backend/Dockerfile](backend/Dockerfile): `python:3.11-slim`, IST timezone | 8001 | REST API: ingestion, analytics, AI agent |
| `postgres_db` | `forensic_postgres` | [docker/postgres/Dockerfile](docker/postgres/Dockerfile): `postgis/postgis:16-3.4-alpine` | 5433 → 5432 | Cases, users, subscriber records (SDR), cell-tower GIS, audit logs |
| `clickhouse_db` | `forensic_clickhouse` | `clickhouse/clickhouse-server:latest` | 8123 (HTTP), 9000 (native) | High-volume telecom record store with a 15-day TTL |
| Ollama | *(commented out in compose)* | runs on the host | 11434 | Local LLM used by the AI agent |

All containers share the `forensic_network` bridge network. Data is kept in the named volumes `postgres_data` and `clickhouse_data`. The backend starts only after the Postgres and ClickHouse health checks pass.

---

## Repository layout

```text
cvs-parser/
├── docker-compose.yml              # The 4 services, volumes, network, health checks
├── .docker/Dockerfile.frontend     # Multi-stage build for the React app
├── docker/
│   ├── clickhouse/config.d/custom-config.xml   # Timezone Asia/Kolkata, 80% RAM limit
│   └── postgres/
│       ├── Dockerfile                          # PostGIS + IST timezone
│       └── init-scripts/01-init-postgis.sql    # Postgres schema (users, cases, SDR, towers, audit)
├── scripts/clickhouse-init.sql     # ClickHouse schema for new volumes (cdr/ipdr/gprs tables + TTL)
│
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── main.py                 # FastAPI app, CORS, router mounting, /health
│       ├── core/
│       │   ├── config.py           # Settings (pydantic-settings, env-overridable)
│       │   ├── database.py         # ClickHouse client factory + asyncpg pool
│       │   ├── schema.py           # Startup migrations that bring an existing ClickHouse volume up to date
│       │   └── security.py         # sqlglot SQL sanitizer for LLM output
│       └── api/
│           ├── ingestion.py        # POST /ingest/upload: parse → clean → insert
│           ├── parse_input_file.py # CDR / IPDR / GPRS parsers with format auto-detection
│           ├── agent.py            # POST /agent/query: English → SQL → results
│           ├── analytics.py        # Tower-dump matrix and IMEI-swap queries
│           ├── deps.py             # (empty placeholder)
│           ├── ingestion_old.py    # Legacy ingestion (not mounted, kept for reference)
│           └── old_parse_input_file.py  # Legacy parsers (not imported)
│
├── frontend/
│   ├── index.html, vite.config.ts, tsconfig.json, tailwind/postcss config
│   ├── nginx.conf                  # SPA fallback + /api/ reverse proxy
│   └── src/
│       ├── main.tsx                # React entry point
│       ├── App.tsx                 # Main screen: case selector, AI query bar, results tabs
│       ├── components/FileUploadModal.tsx  # Multi-file upload dialog
│       ├── services/api.ts         # fetch() wrappers for the backend
│       └── types/forensic.ts       # Shared TypeScript types
│
└── *.md / Data files.txt           # Requirements, specs, sample operator formats
```

---

## Getting started

### Prerequisites

- Windows with **WSL 2 (Ubuntu)** and **Docker Desktop** using the WSL 2 backend, or any Linux machine with Docker.
- Keep the project on the Linux filesystem (e.g. `/home/<user>/project/cvs-parser`), **not** under `/mnt/c/`. Windows mounts make ClickHouse and Polars I/O 10–20× slower.
- **Ollama** installed on the host, with a model pulled, if you want the AI agent:
  ```bash
  ollama pull qwen2.5-coder:7b
  ```

### Run the stack

```bash
docker compose up -d --build        # build and start everything
docker compose ps                   # check that all services are healthy
docker compose logs -f backend_api  # follow backend logs
docker compose down                 # stop (data stays in the volumes)
```

Once it is running:

| What | URL |
|---|---|
| Web app | http://localhost |
| Backend health | http://localhost:8001/health |
| Interactive API docs (Swagger) | http://localhost:8001/docs |
| ClickHouse HTTP | http://localhost:8123 |
| Postgres | `localhost:5433`, database `forensic_db` |

Database schemas are created automatically on the **first** start of each volume:
- ClickHouse runs [scripts/clickhouse-init.sql](scripts/clickhouse-init.sql)
- Postgres runs [docker/postgres/init-scripts/01-init-postgis.sql](docker/postgres/init-scripts/01-init-postgis.sql)

If you change those scripts later, they will **not** re-run on an existing volume. Apply the change by hand, or drop the volume with `docker compose down -v`, which **deletes all data**.

### Useful shells

```bash
docker compose exec clickhouse_db clickhouse-client --user clickhouse_admin --password '<password>'
docker compose exec postgres_db psql -U lea_admin -d forensic_db
```

---

## How it works

### 1. File ingestion pipeline

Entry point: `POST /api/v1/ingest/upload` in [backend/app/api/ingestion.py](backend/app/api/ingestion.py).

```text
Upload (1..N files, same type + operator + source_type)
   │
   ├─ for each file (independently; one bad file does not stop the others)
   │    1. Reject empty files
   │    2. Save to a temp file (keeping the extension)
   │    3. Parse with the matching parser   ──► pandas DataFrame in a standard schema
   │         CDR  → parse_cdr_to_dataset
   │         IPDR → parse_ipdr_to_dataset
   │         GPRS → parse_gprs_to_dataset
   │    4. Delete the temp file
   │    5. Convert to Polars; strip whitespace and stray quotes from every value
   │    6. Add metadata: case_id, file_id (= original filename), source_type
   │       (MOBILE | DUMP) and operator (always the provider chosen at upload;
   │       files have no real provider column). ingested_at defaults to now()
   │    7. Add any missing target columns as NULL and put columns in table order
   │    8. Parse timestamp strings, trying these formats in order:
   │         %Y-%m-%d %H:%M:%S%.f (what the parsers produce)
   │         %d-%m-%Y %H:%M:%S · %d/%m/%Y %H:%M:%S · %Y-%m-%d %H:%M:%S
   │         %d-%b-%Y %H:%M:%S · %d-%m-%y %H:%M     → otherwise "now"
   │       (IPDR/GPRS session_end falls back to session_start)
   │    9. Type coercion in pandas:
   │         • duration/ports/bytes → unsigned ints (bad values → 0)
   │         • CDR call_type → Enum8 code (map_call_type_enum)
   │         • IP columns validated as IPv4 / IPv6 (invalid → NULL; in the
   │           non-Nullable IPDR public_ip / dest_ip → 0.0.0.0)
   │         • remaining text columns → str, NULL → ""
   │   10. ch_client.insert_df(target_table, df)   ──► ClickHouse
   │
   └─ Response: overall status SUCCESS | PARTIAL, total rows, per-file results
      (HTTP 400 only if every file failed)
```

| `file_type` | Parser | Target table | Main timestamp |
|---|---|---|---|
| `CDR` | `parse_cdr_to_dataset` | `forensic_logs.cdr_records` | `call_timestamp` |
| `IPDR` | `parse_ipdr_to_dataset` | `forensic_logs.ipdr_records` | `session_start` |
| `GPRS` | `parse_gprs_to_dataset` | `forensic_logs.gprs_records` | `session_start` |

Helper functions in `ingestion.py`:
- `sanitize_ipv4` / `sanitize_ipv6`: return the address if it is a valid IP of that version, otherwise `None`. Placeholders such as `0.0.0.0`, `nan` and `null` count as missing.
- `map_call_type_enum`: maps free-text call types (e.g. `MOC`, `MTC`, `SMO`, `SMT`, `INCOMING`, `GPRS`) to the ClickHouse `Enum8` codes: 1 `VOICE_IN`, 2 `VOICE_OUT`, 3 `SMS_IN`, 4 `SMS_OUT`, 5 `DATA`, 6 `ROAMING`.

### 2. Parsers (format auto-detection)

[backend/app/api/parse_input_file.py](backend/app/api/parse_input_file.py) does the hard part. Each operator exports differently: there are report banners above the header ("Report Type", "MSISDN :-", "From Date"), different delimiters, different column names, and disclaimers at the bottom. All three parsers use the same approach:

1. **Read the file.**
   - **Excel (`.xls`/`.xlsx`):** use the first sheet that is not empty. Score each of the first 40 rows by how many known header keywords it contains, and treat the best-scoring row as the header.
   - **Text/CSV (`.csv`/`.txt`):** skip `---` separator lines and banner lines. For each of the first 50 lines, guess the delimiter (`,` `\t` `;` `|`, whichever appears most). Take the first line that has enough header keywords and delimiters as the header.
2. **Cut off footers.** Stop reading at the first row containing disclaimer text ("this is system generated", "disclaimer", "signature is not required", …).
3. **Map columns.** A per-type dictionary lists the known spellings of each standard column. The parser tries exact (case-insensitive) matches first, then substring matches. Examples:
   - `caller_id` ← `target no`, `calling party telephone number`, `a party`, `mobile no`, …
   - `public_ip` ← `translated ip address`, `source_public_ipv4`, …
   - `upload_bytes` ← `uplink_vol`, `data volume uplink`, …
4. **Work out derived fields.**
   - *CDR:* `call_type` is decided by scanning the whole row for keywords (SMS first, then voice in/out, then data/roaming; default `VOICE_IN`). `call_timestamp` is built from a combined date-time column, or from separate date and time columns (day-first).
   - *IPDR / GPRS:* `session_start` and `session_end` come from combined or separate date/time columns. Volume columns become unsigned integers. GPRS separates IPv4 and IPv6 addresses.
5. **Return** a DataFrame with exactly the columns that ingestion expects.

The sample layouts the parsers were built against (VI IPDR, Airtel IPDR, …) are in [Data files.txt](<Data files.txt >). **To support a new operator format**, usually you only need to add its column-name spellings to the relevant `column_mappings` dictionary, and possibly a header keyword or a banner/footer phrase.

### 3. AI agent (Text-to-SQL)

Entry point: `POST /api/v1/agent/query` in [backend/app/api/agent.py](backend/app/api/agent.py).

```text
Officer prompt + case_id
   │
   ▼
Ollama  /api/generate  (model = OLLAMA_MODEL, temperature 0, system prompt = table schemas + rules)
   │  raw text
   ▼
extract_sql_from_response   — take the contents of the ```sql … ``` block (or the raw text)
   │
   ▼
sanitize_and_validate_sql   — app/core/security.py (sqlglot, ClickHouse dialect)
   │   ✗ syntax error / not SELECT / table not allow-listed / forbidden function  → HTTP 400
   │   ✓ adds LIMIT 5000 if there is no LIMIT
   ▼
ClickHouse query  ──►  { generated_sql, columns, rows }
```

The **system prompt** describes the `cdr_records`, `ipdr_records` and `gprs_records` schemas, including `source_type` ('MOBILE' for suspect data, 'DUMP' for tower dumps). It tells the model to return only one SQL block, to use SELECT only, to always filter by `case_id`, and to use ClickHouse IP and time functions. It also lists each table's primary-key order so the generated filters can use the index.

The **SQL guard** in [backend/app/core/security.py](backend/app/core/security.py) is the main safety layer:
- The query must parse as `SELECT` or `UNION`. Anything else (INSERT, ALTER, DROP, …) is rejected.
- Every referenced table must be in `ALLOWED_TABLES`: `cdr_records`, `ipdr_records`, `gprs_records`, `tower_dump_records`, `cell_towers`, `sdr_subscribers`.
- Calls to `file`, `url`, `s3`, `remote` and `eval` are blocked, so a query cannot reach the filesystem or the network.
- A `LIMIT 5000` is added if the query has none.

### 4. Analytics endpoints

[backend/app/api/analytics.py](backend/app/api/analytics.py) has hand-written, parameterised ClickHouse queries for common investigation patterns:

- **Tower-dump matrix** (`POST /analytics/matrix`): finds mobile numbers seen on **every** one of the given cell IDs within a time window. Use it to find who was present at several incident locations. It searches `source_type = 'DUMP'` rows of all three tables (CDR `cell_id`, IPDR `cell_id`, GPRS `cgi`), comparing cell IDs case-insensitively.
- **IMEI swap** (`GET /analytics/imei-swap/{imei}`): lists every SIM (MSISDN/IMSI/operator) used in one handset, with first/last seen times and call counts from the CDRs.

All values are passed as ClickHouse query parameters (`{name:Type}`), never by string concatenation.

---

## Backend modules

| Module | Responsibility |
|---|---|
| [app/main.py](backend/app/main.py) | Creates the FastAPI app. On startup (lifespan) it opens the Postgres pool. Enables CORS for all origins. Mounts the routers under `/api/v1/ingest`, `/api/v1/analytics` and `/api/v1/agent`. Exposes `GET /health`. |
| [app/core/config.py](backend/app/core/config.py) | `Settings` class (pydantic-settings). Each field can be overridden by an environment variable of the same name. |
| [app/core/database.py](backend/app/core/database.py) | `get_clickhouse_client()` creates a new `clickhouse-connect` HTTP client on each call. `init_postgres_pool()` and `get_postgres_conn()` manage an asyncpg pool (2–10 connections). No endpoint uses Postgres yet. |
| [app/core/schema.py](backend/app/core/schema.py) | `apply_clickhouse_migrations()`, run on startup. Each step checks the live schema first (creates `ipdr_records` if missing, adds `source_type` and `ingested_at`, moves the TTL to `ingested_at`), so it runs only once per volume. |
| [app/core/security.py](backend/app/core/security.py) | `sanitize_and_validate_sql(raw_sql)` returns `(is_valid, sanitized_sql, error)`. |
| [app/api/ingestion.py](backend/app/api/ingestion.py) | Upload endpoint and the per-file `_ingest_file()` pipeline described above. |
| [app/api/parse_input_file.py](backend/app/api/parse_input_file.py) | `parse_cdr_to_dataset`, `parse_ipdr_to_dataset`, `parse_gprs_to_dataset`. |
| [app/api/agent.py](backend/app/api/agent.py) | LLM system prompt, Ollama call, SQL extraction, guard, execution. |
| [app/api/analytics.py](backend/app/api/analytics.py) | Matrix and IMEI-swap queries. |
| `ingestion_old.py`, `old_parse_input_file.py` | Earlier versions, not wired in. Safe to delete once no longer needed for reference. |

Python dependencies ([requirements.txt](backend/requirements.txt)): FastAPI, uvicorn, pandas, Polars, pyarrow, openpyxl/fastexcel (Excel), clickhouse-connect, asyncpg, sqlglot, httpx, python-multipart, pydantic(-settings).

---

## Frontend modules

React 18 + TypeScript + Vite + Tailwind CSS, with `lucide-react` icons. Cytoscape and Leaflet are installed but not used yet.

| File | Responsibility |
|---|---|
| [src/main.tsx](frontend/src/main.tsx) | Mounts `<App />` into `#root`. |
| [src/App.tsx](frontend/src/App.tsx) | The single main screen: <br>• **Header**: editable *Active Case* ID (default `CR-DELHI-2026-0089`) and the *Upload Telecom Logs* button.<br>• **AI query bar**: sends the prompt to `/agent/query` and shows the sanitised SQL that ran.<br>• **Tabs**: *Data Grid* (a table of the query result), *Link Network Graph* and *Cell Tower Map* (both placeholders for now). |
| [src/components/FileUploadModal.tsx](frontend/src/components/FileUploadModal.tsx) | Upload dialog. Pick the data source (Suspect Mobile / Tower Dump), the operator (Airtel / Jio / VI) and the category (CDR / IPDR / GPRS), then select or drag in **multiple** `.csv`/`.xlsx`/`.txt` files. Files are sent one per request in sequence, with per-file progress, row counts and errors. Failed files stay in the list so you can retry them. |
| [src/services/api.ts](frontend/src/services/api.ts) | `uploadTelecomFile(caseId, fileType, operator, sourceType, files[])` and `queryLocalAgent(caseId, prompt)`. Base URL is `http://localhost:8001/api/v1`. |
| [src/types/forensic.ts](frontend/src/types/forensic.ts) | `OperatorType`, `FileCategory`, `UploadResponse`, `UploadFileResult`, `AgentQueryResult`, `ForensicRecord`. |
| [nginx.conf](frontend/nginx.conf) | Sends unknown paths to `index.html` (SPA routing) and proxies `/api/` to `backend_api:8001`. |
| [vite.config.ts](frontend/vite.config.ts) | Dev server on port 3000, proxying `/api` to `localhost:8001`. |

---

## Data model

### ClickHouse: `forensic_logs` database ([scripts/clickhouse-init.sql](scripts/clickhouse-init.sql))

All tables use `MergeTree` and are partitioned by month (`toYYYYMM`) of their main timestamp. `cdr_records`, `ipdr_records` and `gprs_records` have **`TTL ingested_at + INTERVAL 15 DAY DELETE`**: records are deleted 15 days after **upload**, not 15 days after the event. Operator data is usually older than 15 days when it arrives.

**Suspect mobile and tower dump data share these tables.** `source_type` tells them apart: `'MOBILE'` for records requested for one suspect number, `'DUMP'` for a tower dump (all numbers on a cell ID). All fields are otherwise the same.

| Table | Key columns | Sorting key (index) |
|---|---|---|
| `cdr_records` | caller_id, receiver_id, call_timestamp, duration, call_type (Enum8), imei, imsi, cell_id, first_cgi, last_cgi, operator, circle | `(case_id, caller_id, imei, call_timestamp)` |
| `ipdr_records` | msisdn, private_ip, public_ip (IPv4), public_ip_v6, public_port, dest_ip (IPv4), dest_ip_v6, dest_port, session_start/end, upload/download_bytes, imei, imsi, cell_id | `(case_id, dest_ip, session_start, public_ip, msisdn)` |
| `gprs_records` | msisdn, ipv4, ipv6, translated_ip/port, destination_ip/port, session_start/end, download/upload/total_bytes, imei, imsi, cgi, roaming_circle, network_type | `(case_id, msisdn, session_start, imei)` |
| `tower_dump_records` | *legacy, no longer written to:* tower dumps now go to the three tables above | `(case_id, cell_id, connection_time, msisdn)` |

The three record tables also have `case_id`, `operator` (`AIRTEL` / `JIO` / `VI`), `source_type` (`MOBILE` / `DUMP`), `file_id` (the source filename) and `ingested_at` (upload time) for traceability.

Schema changes reach an existing volume through [backend/app/core/schema.py](backend/app/core/schema.py), which runs on backend startup. Keep it and `clickhouse-init.sql` in step.

### PostgreSQL + PostGIS: `forensic_db` ([01-init-postgis.sql](docker/postgres/init-scripts/01-init-postgis.sql))

| Table | Purpose |
|---|---|
| `users` | Officers, with role `ADMIN` / `INVESTIGATOR` / `ANALYST` and a password hash |
| `cases` | Case register (status `ACTIVE` / `CLOSED` / `ARCHIVED`, investigating officer) |
| `sdr_subscribers` | Subscriber details (name, address, ID proof, activation date), indexed by name and ID number |
| `cell_towers` | Tower master list with lat/long, azimuth and a PostGIS `geom` point (GIST index) |
| `audit_logs` | Who ran what query, on which case, and when, for court compliance |

The schema exists, but the backend does not read or write these tables yet.

---

## REST API reference

Base path: `/api/v1`. Full interactive docs are at `/docs` while the backend is running.

### `POST /ingest/upload` (multipart/form-data)

| Field | Required | Notes |
|---|---|---|
| `case_id` | yes | Case to attach the records to |
| `file_type` | yes | `CDR`, `IPDR` or `GPRS` (case-insensitive) |
| `operator` | no | Default `UNKNOWN`. Stored as the provider of every record (`AIRTEL`, `JIO`, `VI`) |
| `source_type` | no | `MOBILE` (default, suspect number) or `DUMP` (tower dump) |
| `files` | yes* | One or more files (repeat the field) |
| `file` | yes* | Older single-file field, still accepted |

```bash
curl -X POST http://localhost:8001/api/v1/ingest/upload \
  -F case_id=CR-DELHI-2026-0089 -F file_type=CDR -F operator=AIRTEL -F source_type=DUMP \
  -F files=@airtel_cdr_1.csv -F files=@airtel_cdr_2.xlsx
```

```json
{
  "status": "PARTIAL",
  "case_id": "CR-DELHI-2026-0089",
  "file_type": "CDR",
  "filename": "airtel_cdr_1.csv",
  "rows_ingested": 15234,
  "files": [
    { "filename": "airtel_cdr_1.csv",  "status": "SUCCESS", "rows_ingested": 15234 },
    { "filename": "airtel_cdr_2.xlsx", "status": "FAILED",  "error": "Failed to parse file: ..." }
  ]
}
```

### `POST /agent/query` (JSON)

```json
{ "case_id": "CR-DELHI-2026-0089", "prompt": "Top 10 numbers called by 9876543210 last week" }
```
Returns `{ status, generated_sql, columns[], rows[][] }`. Errors: 400 (unsafe or invalid SQL), 503 (Ollama unreachable), 504 (Ollama timeout), 500 (ClickHouse error).

### `POST /analytics/matrix` (JSON)

```json
{ "case_id": "...", "cell_ids": ["CELL_A", "CELL_B"],
  "time_start": "2026-07-15 20:00:00", "time_end": "2026-07-15 23:00:00" }
```
Returns `{ status, matched_count, data: [{ msisdn, towers_matched, towers[] }] }`.

### `GET /analytics/imei-swap/{imei}?case_id=...`

Returns `{ target_imei, sims_found: [{ msisdn, imsi, operator, first_seen, last_seen, call_count }] }`.

### `GET /health`

Returns `{ "status": "HEALTHY", "air_gap_mode": true }`.

---

## Configuration

Backend settings live in [backend/app/core/config.py](backend/app/core/config.py). Each one can be overridden with an environment variable of the same name, e.g. in `docker-compose.yml` under `backend_api.environment`.

| Variable | Default | Meaning |
|---|---|---|
| `CLICKHOUSE_HOST` / `_PORT` | `clickhouse_db` / `8123` | ClickHouse HTTP endpoint |
| `CLICKHOUSE_USER` / `_PASSWORD` / `_DB` | `clickhouse_admin` / *(see file)* / `forensic_logs` | ClickHouse credentials |
| `POSTGRES_HOST` / `_PORT` | `postgres_db` / `5432` | Postgres endpoint |
| `POSTGRES_USER` / `_PASSWORD` / `_DB` | `lea_admin` / *(see file)* / `forensic_db` | Postgres credentials |
| `OLLAMA_HOST` | `http://host.docker.internal:11434` | Ollama base URL |
| `OLLAMA_MODEL` | `qwen2.5-coder:7b` | Model used for Text-to-SQL |

Default passwords are committed in `config.py` and `docker-compose.yml` for local development only. **Change them before any real deployment.** A `.env` file is git-ignored and is the right place for them.

Timezone: every container is set to `Asia/Kolkata` (IST), and so are the ClickHouse server and its DateTime columns.

---

## Development workflow

**Backend without Docker** (databases still in Docker):
```bash
cd backend
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
CLICKHOUSE_HOST=localhost POSTGRES_HOST=localhost POSTGRES_PORT=5433 \
OLLAMA_HOST=http://localhost:11434 \
uvicorn app.main:app --reload --port 8001
```

**Frontend dev server** (hot reload on http://localhost:3000):
```bash
cd frontend
npm install
npm run dev
```

**Type-check / production build:**
```bash
cd frontend && npx tsc --noEmit && npm run build
```

**Coding standards** (from [CLAUDE.md](CLAUDE.md)): Python follows PEP 8 (`black`, `ruff`). TypeScript uses `strict` mode with functional components. Git history stays local during air-gapped operations.

**Tests:** there is no automated test suite yet (`backend/tests/` does not exist).

---

## Current status & known issues

The design documents describe the finished platform. These items are where the code differs today, or are bugs worth knowing about:

**Bugs**
- **`caller_id` means different things per operator.** Airtel and VI CDRs put the target (the number the report is about) in `caller_id`, whatever the call direction. Jio puts the calling party there, so for incoming Jio calls the target is in `receiver_id`. The tower-dump matrix reads `caller_id`, so it can miss Jio numbers that only received calls.
- **Phone numbers are not normalised.** The same number can appear as `9896846104`, `919896846104` or `09718268559`, depending on operator and file type.
- **Large IPDR files are slow.** A 59,000-row VI IPDR file took 1–4 minutes in testing, because the parsers loop over rows in Python (`iterrows`, per-row `.at`).
- Older installs may still have an empty table named `forensic_logsipdr_records` (from an old typo in the init script). It is unused and safe to drop.
- **Ollama env var name.** `docker-compose.yml` sets `OLLAMA_BASE_URL`, but the code reads `OLLAMA_HOST`. It works only because the default value happens to be the same.

**Not implemented yet**
- Postgres tables (cases, users, SDR, towers, audit) are created but unused: no login/RBAC, case management, SDR lookup or audit logging.
- Link graph (Cytoscape) and GIS map (Leaflet) tabs are placeholders. The data grid is a plain table, not virtualised.
- No PDF/Excel export, no LangGraph multi-step agent, and no separate read-only (`analyst_readonly`) ClickHouse user for the agent.

**Different from the air-gap / deployment rules in CLAUDE.md**
- The Ollama container is commented out. The backend calls Ollama on the host instead.
- Database and backend ports are published to the host, and the network is not `internal: true`.
- ClickHouse uses the `:latest` image instead of the pinned `24.3-alpine`.
- The frontend calls `http://localhost:8001` directly instead of the nginx `/api/` proxy, so it only works when the browser runs on the same machine as the backend.
- Ingestion parsing is CPU-bound but runs inside an `async` endpoint, so a large upload blocks other API requests until it finishes.
