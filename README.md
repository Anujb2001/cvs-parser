# cvs-parser — Analytic Intelligence Platform

An offline, air-gapped platform for analysing telecom records received from operators (Airtel, Jio, Vodafone Idea). Investigators upload raw **CDR**, **IPDR** and **GPRS** files of two kinds: **suspect mobile** data (records of one number) and **tower dumps** (every number seen on a cell ID in a time window). Both kinds go into the same tables, tagged by `source_type`. The platform:

1. detects each file's layout and normalises it into one standard schema,
2. stores the records in **ClickHouse**, which deletes them automatically 15 days after upload,
3. lets officers query the data in plain English through a **local LLM** (Ollama). The LLM writes SQL, and a guard checks that SQL before it runs.

The whole stack runs in Docker on a local machine (WSL 2 / Ubuntu). It needs no internet connection at runtime.

> Design documents in this repo: [CLAUDE.md](CLAUDE.md) (architecture rules), [BuissnessRequirment.md](BuissnessRequirment.md) (business requirements), [SSR.md](SSR.md) (system requirements), [specs/Plateform.md](specs/Plateform.md) (feature spec) and [Prompt Notes.md](<Prompt Notes.md>) (data-source notes). This README describes **what the code does today**. Where the code differs from those documents, see [Current status & known issues](#current-status--known-issues).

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
  - [5. Cell-tower master](#5-cell-tower-master-cell-id--latitudelongitude)
  - [6. Locating a number (Cell Tower Map)](#6-locating-a-number-cell-tower-map)
  - [7. IPDR calling-app analysis](#7-ipdr-calling-app-analysis)
  - [8. Area search](#8-area-search)
  - [9. Numbers & IMEI](#9-numbers--imei)
  - [10. Cases](#10-cases)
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
├── scripts/mbtiles_to_folder.py    # Unpack a raster .mbtiles into map_tiles/ for the offline map
├── map_tiles/                      # Offline base map: base.pmtiles or {z}/{x}/{y}.png (not in git, see its README)
├── ip_data/                        # Offline IP owner database ip2asn-combined.tsv.gz (not in git, see its README)
│
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── main.py                 # FastAPI app, CORS, router mounting, /health
│       ├── core/
│       │   ├── config.py           # Settings (pydantic-settings, env-overridable)
│       │   ├── database.py         # ClickHouse client factory + asyncpg pool
│       │   ├── schema.py           # Startup migrations that bring existing ClickHouse / Postgres volumes up to date
│       │   ├── tower_locations.py  # Latitude/longitude of records from the cell-tower master
│       │   ├── location_intent.py  # Recognises location questions in the AI query bar
│       │   └── security.py         # sqlglot SQL sanitizer for LLM output
│       └── api/
│           ├── ingestion.py        # Uploads and import jobs
│           ├── area.py             # Towers and numbers within a radius
│           ├── cases.py            # Cases, and the suspect numbers of a case
│           ├── identity.py         # Number / IMEI profile, shared phones and SIMs
│           ├── parse_input_file.py # CDR / IPDR / GPRS parsers with format auto-detection
│           ├── agent.py            # POST /agent/query: English → SQL → results
│           ├── analytics.py        # Tower-dump matrix and IMEI-swap queries
│           ├── towers.py           # Cell-tower master: import, summary, lookup
│           ├── locations.py        # Where a number was: trail, towers, night stay, companions
│           ├── parse_tower_file.py # Parser for operator cell-tower files (repairs damaged rows)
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
│       ├── components/TowerImportModal.tsx # Cell-tower master: import, summary, lookup
│       ├── components/LocationPanel.tsx    # Cell Tower Map tab: locate a number, views, lists
│       ├── components/LocationMap.tsx      # Leaflet map on offline tiles
│       ├── services/api.ts         # fetch() wrappers for the backend
│       └── types/forensic.ts       # Shared TypeScript types
│
└── *.md                            # Requirements and specs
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

Uploading and importing are separate, so that a 2 GB file does not hold up the website:

```text
Browser ── POST /ingest/jobs (file as the request body) ──► backend: streams it to the
   │                                                        import_files volume, compares the
   │                                                        choice with the file (file_detect.py)
   │         NEEDS_CONFIRM when operator, type or source look wrong: nothing is imported yet
   ▼
import_jobs (Postgres) ──► import_worker container (python -m app.worker), one file at a time
   1. Read the file in batches of 200,000 rows (telecom_reader.py), parse (parse_input_file.py)
   2. Clean the types, add case / operator / source / file / import_id (importer.py)
   3. Fill missing coordinates from the tower master
   4. Insert into a staging table sorted by the record's fingerprint
   5. Copy what the case does not have yet into the record table; drop the staging table
```

States: `NEEDS_CONFIRM`, `WAITING`, `READING`, `SAVING`, `DONE`, `FAILED` (can be tried again; the file is kept 3 days), `CANCELLED`. Nothing of a failed or cancelled file stays in the record tables. If the worker is stopped in the middle, it removes the half import and starts it again. A 2 GB IPDR CSV (7 million rows) took 9 minutes and under 1 GB of memory on an 8 GB laptop. Excel files are read whole: use CSV for very large files.

An import warns when a whole column is empty, e.g. *No row has a public IP address*.

#### Duplicate records

Uploading the same file twice, or two files that overlap, does not store a record twice within one case. Each record table has a `record_hash` column (`MATERIALIZED cityHash64(tuple(...))`, see `RECORD_KEY_COLUMNS` in [schema.py](backend/app/core/schema.py)). It is a fingerprint of the record's content: `case_id`, `source_type`, `operator` and every data column. It leaves out `file_id`, `ingested_at` and the location columns. On upload, records whose fingerprint already exists **for the same case** are ignored and counted in `duplicates_ignored`.

- Records already stored are kept as they are; they are not updated.
- The same file in a **different case** is imported in full.
- The same call in a **tower dump** and in the **suspect's own CDR** is stored once for each, because `source_type` is part of the fingerprint.
- Identical rows **inside one file** are stored once and counted in `repeats_in_file`. Airtel, Vi and Jio IPDR connections differ in their own time and ports, so they are not affected. Jio CDR files repeat the parts of one company SMS as identical rows.
- IPDR records imported **before** the connection time and source port were stored have another fingerprint. A case with such records refuses new IPDR files (409) until they are deleted in the upload window, or have expired.
- Applies to CDR, IPDR and GPRS.

| `file_type` | Parser | Target table | Main timestamp |
|---|---|---|---|
| `CDR` | `parse_cdr_to_dataset` | `forensic_logs.cdr_records` | `call_timestamp` |
| `IPDR` | `parse_ipdr_to_dataset` | `forensic_logs.ipdr_records` | `session_start` |
| `GPRS` | `parse_gprs_to_dataset` | `forensic_logs.gprs_records` | `session_start` |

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
   - *IPDR only:*
     - `event_time` is the connection's own time (Airtel `Event_Start_Time`, Jio `TIME1`); without one it is `session_start`. Airtel's session times are the data session's, and Jio's are the IP allocation's, up to 2 hours away from the connection.
     - `public_port` is the *Translated Port*, or the *Source Port* when there is no NAT (IPv6 rows, where the operator leaves the translated columns empty).
     - `private_ip` / `public_ip_v6` are the address the connection used (*Source IP*). Vi's *PDP Address IPv4/IPv6* (the addresses assigned to the phone for the session) go to `pdp_ipv4` / `pdp_ipv6`.
     - Also kept: `last_cell_id` (Jio), `network_type` (2G/4G/5G), `roaming_circle`, `apn`.
   - **Dates** are read by `parse_datetime()`, which tries explicit layouts: year-first ones (Jio: `2026/07/08`, `2025-04-01`) and day-first ones (`06/06/2026`, `07-Jul-2026`). Never use `pd.to_datetime(..., dayfirst=True)` on operator dates. It reads year-first dates as year-*day*-month, swapping day and month whenever the day is 12 or less, and it guesses one layout from the column's first value only.
5. **Return** a DataFrame with exactly the columns that ingestion expects.

Operator sample files hold real subscribers' records: keep them in `sampledata/` (git-ignored) and never commit them. The tests show each operator's layout with made-up rows. **To support a new operator format**, usually you only need to add its column-name spellings to the relevant `column_mappings` dictionary, and possibly a header keyword or a banner/footer phrase.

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

**Location questions skip the LLM.** If the prompt names a mobile number and asks where it was, `detect_location_intent` ([location_intent.py](backend/app/core/location_intent.py)) recognises it and the fixed location queries answer it (see [6. Locating a number](#6-locating-a-number-cell-tower-map)). Examples: *"where was 9876543210 on 07-07-2026"*, *"night stay of +91 98765 43210"*, *"who travelled with 9876543210"*. The response has `kind: "LOCATION"` and the UI opens the map. Everything else goes to the LLM as before (`kind: "SQL"`). The system prompt also asks the LLM to return `latitude`/`longitude` for location-type questions, so those results can be plotted too.

The **SQL guard** in [backend/app/core/security.py](backend/app/core/security.py) is the main safety layer:
- The query must parse as `SELECT` or `UNION`. Anything else (INSERT, ALTER, DROP, …) is rejected.
- Every referenced table must be in `ALLOWED_TABLES`: `cdr_records`, `ipdr_records`, `gprs_records`, `tower_dump_records`, `cell_towers`, `sdr_subscribers`.
- Calls to `file`, `url`, `s3`, `remote` and `eval` are blocked, so a query cannot reach the filesystem or the network.
- A `LIMIT 5000` is added if the query has none.

### 4. Analytics endpoints

[backend/app/api/analytics.py](backend/app/api/analytics.py) has hand-written, parameterised ClickHouse queries for common investigation patterns:

- **Tower-dump matrix** (`POST /analytics/matrix`): finds mobile numbers seen on **every** one of the given cell IDs (or on at least `min_towers` of them) within a time window. Use it to find who was present at several incident locations. It searches `source_type = 'DUMP'` rows of all three tables (CDR `cell_id`, IPDR `cell_id`, GPRS `cgi`), comparing cell IDs case-insensitively.
- **IMEI swap** (`GET /analytics/imei-swap/{imei}`): lists every SIM (MSISDN/IMSI/operator) used in one handset, with first/last seen times and counts, from CDR, IPDR and GPRS.

All values are passed as ClickHouse query parameters (`{name:Type}`), never by string concatenation.

### 5. Cell-tower master (cell ID → latitude/longitude)

Operators send a tower list for each state (circle) every month: CGI, provider, circle, town, site name and address, latitude, longitude, azimuth and status. It is **not tied to a case**. Upload it from **Cell Tower Master** in the header ([TowerImportModal.tsx](frontend/src/components/TowerImportModal.tsx)), or with `POST /towers/import`.

```text
Tower file (.xlsx / .xls / .csv)
   │  parse_tower_file: find the header row, read every row as text
   │    • a record starts at a row whose first cell is a CGI (Indian MCC 404/405/406)
   │    • damaged records are repaired: rows split by a tab/newline in the address,
   │      whole records joined with "^" in one cell, swapped lat/long, lost decimal
   │      points (2859599663 → 28.59599663)
   │    • rejected: coordinates outside India's bounding box
   ▼
Postgres cell_towers   upsert by CGI (lower case): new towers added, existing ones
   │                   updated (location, status, site); towers missing from a newer
   │                   file are kept, because older records still point at them
   ▼
ClickHouse dictionary cell_towers_dict  reloaded
   ▼
CDR / IPDR / GPRS records with no location, or located from an older version of the
master, get latitude/longitude (ALTER TABLE … UPDATE, runs in the background)
```

Every record has `latitude`, `longitude` and `location_source`:

| `location_source` | Meaning |
|---|---|
| `FILE` | The operator file had the coordinates (Airtel *First CGI Lat/Long*, *CGI Latitude/Longitude*). Never overwritten. |
| `TOWER_DB` | Looked up in the tower master by cell ID (CDR/IPDR `cell_id`, GPRS `cgi`), at upload or after a tower import. |
| *(empty)* | The cell is not in the master yet. Filled in when a tower file containing it is imported. |

Cell IDs are matched exactly, ignoring case. Tested with the Delhi Jio file: 332,256 rows gave 326,516 towers; 7,279 damaged records were repaired and 7 rejected. On a machine with free memory an import of that size should take well under a minute; on the 8 GB dev laptop with the LLM loaded it took about 3 minutes.

### 6. Locating a number (Cell Tower Map)

The **Cell Tower Map** tab shows where a mobile number was. Enter the number (any form: `9876543210`, `+91 98765 43210`, `09876543210`) and optional From/To, or ask in the AI query bar. Views:

| View | Shows |
|---|---|
| Movement trail | Records in time order. Consecutive records on the same cell are merged into numbered stops joined by a line (green = first, red = last). |
| Last location | The tower of the latest located record, and the latest 15 records |
| Most used towers | Every tower, sized by number of records |
| Night stay (11 PM–6 AM) | Towers used at night. The likely home is the tower seen on the most different nights. |
| Day location (9 AM–6 PM) | The same for working hours (likely workplace) |
| Companions | Other numbers seen on the same tower within ±5/15/30/60 minutes, ranked by towers shared. Useful for co-movement / shadow phones. *Show trail* opens that number's trail. |

How records are matched ([locations.py](backend/app/api/locations.py)):
- **Numbers** are compared on their last 10 digits, so `919876543210` and `9876543210` match.
- **Whose location a CDR row gives:** the cell belongs to the number the row is about. For Airtel and VI that is `caller_id`. For **Jio** incoming calls/SMS (`VOICE_IN`, `SMS_IN`) it is `receiver_id`, because Jio puts the calling party in `caller_id`. IPDR/GPRS rows use `msisdn`. Both suspect (`MOBILE`) and tower-dump (`DUMP`) records count.
- **Coordinates** come from the record, or from the tower master at query time if the background update has not reached the record yet. Cells not in the master are listed under the map, so the officer knows which tower file to import.
- At most 5,000 records are drawn on the trail. Tower counts, night stay and day location always use all records.

**Offline base map:** the street map `map_tiles/base.pmtiles` (or PNG tiles) is served by the frontend nginx from `map_tiles/` (mounted read-only). Without it the map still works on a blank background and says so. See [map_tiles/README.md](map_tiles/README.md) for how to install tiles. Leaflet, its CSS and the markers are bundled, and the page makes no request outside the station.

### 7. IPDR calling-app analysis

The **IPDR Apps** tab shows which numbers of the case made WhatsApp, Telegram, Signal, FaceTime and other internet calls. Upload IPDR files as usual, open the tab and click **Analyse IPDR**. Run it again after uploading more files: the tab warns when the result is out of date.

An IPDR record only says "this phone talked to IP X on port Y", but calling apps are recognisable from that pair. Each one sends calls through its own relay servers on characteristic ports. The rules are in [voip_signatures.py](backend/app/core/voip_signatures.py). They are tried in order and the first match wins:

| Rule | App | Recognised by |
|---|---|---|
| `TELEGRAM_CALL` | Telegram (call) | Telegram IP ranges, ports 596–599 / 1400 (call reflectors) |
| `META_CALL` / `META_CALL_8080` | WhatsApp / Instagram / Messenger (call) | Meta IP ranges or an IPv6 address containing `face:b00c`, on ports 3478–3481, 5349–5350, 40000–40010 (HIGH) or 8080 (MEDIUM). The three apps use the same servers and cannot be told apart. |
| `SIGNAL_CALL` | Signal (call) | Known Signal TURN relay addresses, any port |
| `SIGNAL_CF_TURN` / `SIGNAL_CF_MEDIA` | Signal (likely), via Cloudflare relay | Cloudflare's relay service (turn/stun.cloudflare.com: `141.101.90.0/24`, `162.159.207.0/24`, `2a06:98c1:3200::/48`, `2606:4700:49::/48`) on 3478/5349/80, and `104.30.128.0/19` on high ports. Seen on Signal test calls, but other apps can buy the same service: MEDIUM. |
| `ZANGI_CALL`, `SNAPCHAT_CALL` | Zangi, Snapchat (call) | Exact relay addresses from test calls (MEDIUM) |
| `FACETIME_CALL` / `FACETIME_P2P` | FaceTime (call) | Apple ranges, or another phone's IP, on FaceTime ports 3478–3497 / 16384–16387 / 16393–16402 |
| `GOOGLE_CALL` | Google Meet / Duo | Google STUN ports 19302–19309 |
| `P2P_CALL` | Unknown app (direct) | The destination is another phone's address on a high port, i.e. call media sent directly between two phones. Subscriber IPv6 ranges, plus the operators' public IPv4 /16 networks seen in their own IPDR files (e.g. Jio `157.49.x`). |
| `STUN_TURN_OTHER` | Unknown VoIP app | A STUN/TURN port to any other server (LOW confidence) |
| `WHATSAPP_CHAT`, `TELEGRAM_CHAT`, `SIGNAL_CHAT` | (messaging) | The app's chat connection: the app was in use, but not necessarily a call |
| `SNAPCHAT_IN_USE` | Snapchat (messaging, LOW) | 3 or more of the AWS servers the Snapchat app contacts, from the same number within the same 10 minutes. Each server alone is shared, so a single one does not count (`min_distinct`). |

Some addresses are checked and deliberately left out, because they are shared front-ends that every phone reaches: Google `172.217.x`, Google Cloud load balancers, CloudFront. They are listed with the reason in `voip_signatures.py`.

Each result records the rule that matched and a confidence: **HIGH** means app-owned IPs on the app's call ports, **MEDIUM** a strong pattern, **LOW** VoIP with the app unknown. The rules are listed in the tab under *How apps are recognised*. Records that match no rule (ordinary web traffic, push notifications on 5223/5228) are left out.

The analysis is one `INSERT … SELECT` inside ClickHouse into `ipdr_app_events`, replacing the case's previous result. The tab shows totals, a per-app table and a per-number table. Clicking a row lists its records in the grid below.

Limits:
- **No byte totals per app.** Airtel repeats the whole data session's volume on every flow row of the session, so sums would count it many times over. Per-record bytes are shown in the grid.
- **Times** shown are `event_time`, the connection's own time. Records imported before `event_time` existed have the session start instead; re-import them (delete, then upload again) to get the connection time.
- **App servers move.** Signal, Zangi and Snapchat run on cloud providers, so their rules list single addresses confirmed in test calls. Add new ones in `voip_signatures.py` with where and when they were seen, rebuild the backend and re-analyse.
- **No protocol.** No operator IPDR records UDP vs TCP, so rules can use only IP, port and time.

**Who owns a destination IP.** The record grid shows the network that owns each destination (`dest_owner`, `dest_owner_type`, `dest_asn`, `dest_country`). The *Destinations by owner* table, below the records, groups **all** of the case's IPDR records by owner: mobile operator, ISP, cloud / hosting, CDN, app company, phone maker or private (operator-internal) address. It also has a single-IP lookup. A mobile-operator owner means the other end was a phone on that operator, so that is the operator to ask for the subscriber, with IP, port and time.

The data comes from the offline IPtoASN database in `ip_data/` (public domain; install and update it as described in [ip_data/README.md](ip_data/README.md)). On startup the backend loads it in the background, in about a minute when the file or the name list has changed. It goes into the `ip_owners` table and the `ip_owner_dict` dictionary (`IP_TRIE`, about 1 million address blocks, 150 MB). Readable names for common networks are in `KNOWN_ASNS` in [ip_owner.py](backend/app/core/ip_owner.py). The owner is the network, not its customer: "Amazon AWS" alone does not say which app.

**IP address questions** (bottom of the same tab):
- *Which number had this IP address?* needs address, port and time. Only a public IPv6 address, or a public IPv4 address **with** its port, that fits one number is shown as certain. Everything else is a list of candidates.
- *The other party of direct calls*: when two phones talk directly, the destination is the other person's address. It is matched with the numbers of the case; the rest becomes a request list (owner, IP, port, time) for the operators, as CSV.
- *Cloudflare relay*: several apps use 141.101.90.x, so the address alone does not prove Signal. The list shows which apps the number used within 10 minutes.

### 8. Area search

The **Area Search** tab finds the towers and phone numbers within a radius of a place, plus a buffer around it. The place is typed, clicked on the map, or taken from a cell ID or a number at a time. Filters: time, record type, source, operator, app, calls or messages, destination port. Each number shows whether it was inside or in the buffer, its IMEIs, and its apps with public IP, port and time. Records without a known location, and hidden service numbers, are counted above the list. Apps need an IPDR analysis first.

A tower's location is not the phone's location: a number in the list used a tower in the area.

### 9. Numbers & IMEI

Everything about one or more numbers or IMEIs: tick the case's suspect numbers in the dropdown, or type others. Also: phones with several SIMs; SIMs in several phones; numbers on the same cell within some minutes; numbers on several towers. Numbers are compared without `+91` / `0`, IMEIs on their first 14 digits ([numbers.py](backend/app/core/numbers.py)). Stored values are not changed.

The dropdown lists the numbers in the case's own CDR, IPDR and GPRS records ("Suspect Mobile" files). Numbers that only appear in tower or app dumps are not listed.

### 10. Cases

*Active Case* in the header switches the whole screen to another case, or adds a new one. Cases that only exist through their uploaded files are listed too. The last case is remembered in the browser. Two case numbers that differ only in capital letters are refused.

---

## Backend modules

| Module | Responsibility |
|---|---|
| [app/main.py](backend/app/main.py) | Creates the FastAPI app. On startup (lifespan) it opens the Postgres pool. Enables CORS for all origins. Mounts the routers under `/api/v1/ingest`, `/api/v1/analytics` and `/api/v1/agent`. Exposes `GET /health`. |
| [app/core/config.py](backend/app/core/config.py) | `Settings` class (pydantic-settings). Each field can be overridden by an environment variable of the same name. |
| [app/core/database.py](backend/app/core/database.py) | `get_clickhouse_client()` creates a new `clickhouse-connect` HTTP client on each call. `init_postgres_pool()` and `get_postgres_conn()` manage an asyncpg pool (2–10 connections). |
| [app/api/towers.py](backend/app/api/towers.py) | Cell-tower master endpoints: import (parse, upsert into Postgres, reload the dictionary, locate records), summary, lookup. |
| [app/api/parse_tower_file.py](backend/app/api/parse_tower_file.py) | `parse_tower_file(path)`: reads a tower file and repairs damaged rows. |
| [app/core/tower_locations.py](backend/app/core/tower_locations.py) | `fill_locations()` at upload and `update_record_locations()` after a tower import. |
| [app/core/schema.py](backend/app/core/schema.py) | `apply_postgres_migrations()` (new `cell_towers` columns) and `apply_clickhouse_migrations()`, run on startup. Each step checks the live schema first (creates `ipdr_records` if missing, adds `source_type` and `ingested_at`, moves the TTL to `ingested_at`, adds the location columns and `record_hash`, (re)creates the tower dictionary), so it runs only once per volume. |
| [app/core/security.py](backend/app/core/security.py) | `sanitize_and_validate_sql(raw_sql)` returns `(is_valid, sanitized_sql, error)`. |
| [app/api/ingestion.py](backend/app/api/ingestion.py) | Receives files and queues them: create, list, confirm, retry and cancel jobs; old IPDR records of a case; `/upload` for scripts. |
| [app/worker.py](backend/app/worker.py), [app/core/import_jobs.py](backend/app/core/import_jobs.py), [app/core/importer.py](backend/app/core/importer.py) | The import worker, its queue in Postgres, and the import of one file. |
| [app/core/telecom_reader.py](backend/app/core/telecom_reader.py), [app/core/file_detect.py](backend/app/core/file_detect.py) | Reads operator files in batches; recognises operator, type and source of a file. |
| [app/core/records.py](backend/app/core/records.py) | One SQL view over CDR, IPDR and GPRS, used by all searches. |
| [app/api/area.py](backend/app/api/area.py), [app/api/identity.py](backend/app/api/identity.py) | Area search; number and IMEI searches. |
| [app/api/cases.py](backend/app/api/cases.py) | List and add cases; suspect numbers of a case. |
| [app/api/parse_input_file.py](backend/app/api/parse_input_file.py) | `parse_cdr_to_dataset`, `parse_ipdr_to_dataset`, `parse_gprs_to_dataset`. |
| [app/api/agent.py](backend/app/api/agent.py) | LLM system prompt, Ollama call, SQL extraction, guard, execution. |
| [app/api/analytics.py](backend/app/api/analytics.py) | Matrix and IMEI-swap queries. |
| [app/api/ipdr.py](backend/app/api/ipdr.py) | IPDR calling-app analysis: `POST /analyse` (re-classify a case's IPDR records into `ipdr_app_events`), summary, records for the grid, signature list. One analysis per case at a time (409 otherwise). |
| [app/core/ip_owner.py](backend/app/core/ip_owner.py) | Offline IP owner database: loads `ip_data/ip2asn-combined.tsv.gz` into ClickHouse (`ip_owners` + `IP_TRIE` dictionary `ip_owner_dict`) when the file or `KNOWN_ASNS` changed. `owner_sql()` gives the owner / type / ASN / country of an address inside a query. |
| [app/core/voip_signatures.py](backend/app/core/voip_signatures.py) | Calling/messaging app signatures (IP ranges + ports), validated at import and turned into one ClickHouse `multiIf` expression. Tests: [tests/test_voip_signatures.py](backend/tests/test_voip_signatures.py). |
| [app/api/locations.py](backend/app/api/locations.py) | Location profile (trail, towers, last location, night stay, day location) and companions of a number. |
| [app/core/location_intent.py](backend/app/core/location_intent.py) | `detect_location_intent(prompt)`: number, view and date range of a location question, or `None`. Reads dates like `07-07-2026`, `2026-07-07`, `7 July 2026` and times like `10 pm`, `22:30`. Relative dates ("yesterday") are not applied, and the UI says so. |
| `ingestion_old.py`, `old_parse_input_file.py` | Earlier versions, not wired in. Safe to delete once no longer needed for reference. |

Python dependencies ([requirements.txt](backend/requirements.txt)): FastAPI, uvicorn, pandas, Polars, pyarrow, openpyxl/fastexcel (Excel), clickhouse-connect, asyncpg, sqlglot, httpx, python-multipart, pydantic(-settings).

---

## Frontend modules

React 18 + TypeScript + Vite + Tailwind CSS, with `lucide-react` icons. Leaflet draws the Cell Tower Map. Cytoscape is installed but not used yet.

| File | Responsibility |
|---|---|
| [src/main.tsx](frontend/src/main.tsx) | Mounts `<App />` into `#root`. |
| [src/App.tsx](frontend/src/App.tsx) | The single main screen: <br>• **Header**: *Active Case* dropdown (`CaseSelector`) and the *Upload Telecom Logs* button.<br>• **AI query bar**: sends the prompt to `/agent/query` and shows the sanitised SQL that ran.<br>• **Tabs**: *Data Grid* (a table of the query result), *Link Network Graph* (placeholder) and *Cell Tower Map* (`LocationPanel`). Location answers from the query bar open the map. |
| [src/components/DataGrid.tsx](frontend/src/components/DataGrid.tsx) | Data Grid tab. Fixed height with both scrollbars always visible, a sticky header and pinned row numbers. Only the rows in view are rendered (`@tanstack/react-virtual`). Columns are sized from their contents and can be resized by dragging the header edge. Infinite scroll: the next page is fetched from `/agent/results/{query_id}` about 300 rows before the end of what is loaded. Loaded pages are kept, so scrolling back does not refetch. |
| [src/components/LocationPanel.tsx](frontend/src/components/LocationPanel.tsx) | Cell Tower Map tab: number/date search, summary cards (records, towers, last location, night stay, day location), the six views and their side lists, unlocated-cell warning. Also plots any AI query result that has latitude/longitude columns. |
| [src/components/DestinationOwners.tsx](frontend/src/components/DestinationOwners.tsx) | *Destinations by owner* in the IPDR Apps tab: all IPDR records of the case per owning network (filter by type), the single-IP lookup, and which IP owner database is loaded. |
| [src/components/IpdrAnalysisPanel.tsx](frontend/src/components/IpdrAnalysisPanel.tsx) | IPDR Apps tab: *Analyse IPDR* button, out-of-date warning, totals, Calls / Messaging / All filter, per-app and per-number tables (click to filter the records grid), and the list of recognition rules. |
| [src/components/LocationMap.tsx](frontend/src/components/LocationMap.tsx) | Leaflet map on offline tiles (`VITE_TILE_URL`, default `/tiles/{z}/{x}/{y}.png`). Popups are built from text nodes, never HTML. |
| [src/components/TowerImportModal.tsx](frontend/src/components/TowerImportModal.tsx) | **Cell Tower Master** dialog (header button, not tied to the active case): import tower files with per-file results (new / updated / moved / status changed / rejected, records given a location), towers per provider and circle, and a CGI lookup. |
| [src/components/FileUploadModal.tsx](frontend/src/components/FileUploadModal.tsx) | Upload window: data source (Suspect Mobile / Tower Dump / App Dump), operator, file type, files. Shows the case's imports with progress, questions, counts and warnings. It can be closed while files are sent and imported. |
| [src/components/AreaSearchPanel.tsx](frontend/src/components/AreaSearchPanel.tsx), [SearchFilters.tsx](frontend/src/components/SearchFilters.tsx) | Area Search tab and its filters. |
| [src/components/IdentityPanel.tsx](frontend/src/components/IdentityPanel.tsx) | Numbers & IMEI tab. |
| [src/components/CaseSelector.tsx](frontend/src/components/CaseSelector.tsx), [SuspectPicker.tsx](frontend/src/components/SuspectPicker.tsx) | Case dropdown in the header; tick-box dropdown of suspect numbers. |
| [src/components/IpInvestigation.tsx](frontend/src/components/IpInvestigation.tsx) | IP address questions in the IPDR Apps tab. |
| [src/services/api.ts](frontend/src/services/api.ts) | Typed functions for all endpoints. Base URL is `http://localhost:8001/api/v1`. |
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

The three record tables also have `case_id`, `operator` (`AIRTEL` / `JIO` / `VI`), `source_type` (`MOBILE` / `DUMP` / `APPDUMP`), `file_id` (the source filename) and `ingested_at` (upload time) for traceability, plus `latitude`, `longitude` and `location_source` for the record's cell (see [Cell-tower master](#5-cell-tower-master-cell-id--latitudelongitude)).

`forensic_logs.cell_towers_dict` is a ClickHouse dictionary over the Postgres `cell_towers` table (CGI → latitude, longitude). The backend creates it on startup because it needs the Postgres credentials, and reloads it after each tower import.

Schema changes reach an existing volume through [backend/app/core/schema.py](backend/app/core/schema.py), which runs on backend startup. Keep it and `clickhouse-init.sql` in step.

### PostgreSQL + PostGIS: `forensic_db` ([01-init-postgis.sql](docker/postgres/init-scripts/01-init-postgis.sql))

| Table | Purpose |
|---|---|
| `users` | Officers, with role `ADMIN` / `INVESTIGATOR` / `ANALYST` and a password hash |
| `cases` | Case register (status `ACTIVE` / `CLOSED` / `ARCHIVED`, investigating officer) |
| `sdr_subscribers` | Subscriber details (name, address, ID proof, activation date), indexed by name and ID number |
| `cell_towers` | Cell-tower master, independent of cases: CGI (lower case), provider, circle, town, site, address, lat/long, azimuth, status, PostGIS `geom` point (GIST index), source file and first/last import time |
| `audit_logs` | Who ran what query, on which case, and when, for court compliance |

Only `cell_towers` is used so far. Its new columns reach existing volumes through [backend/app/core/schema.py](backend/app/core/schema.py).

---

## REST API reference

Base path: `/api/v1`. Full interactive docs are at `/docs` while the backend is running.

### Import jobs (used by the website)

| Endpoint | |
|---|---|
| `POST /ingest/jobs?case_id&filename&file_type&operator&source_type` | The file is the request body. Returns the job |
| `GET /ingest/jobs?case_id` | Jobs of a case with progress and results |
| `POST /ingest/jobs/{id}/confirm`, `/retry`, `/cancel` | `confirm` takes operator, file_type and source_type |
| `GET` / `DELETE /ingest/legacy?case_id` | IPDR records of an older version; deleting needs `expected_records` |

### Cases

`GET /cases`, `POST /cases` (`case_id`, optional `title`), `GET /cases/suspects?case_id`.

### Searches

`POST /area/centre`, `/area/towers`, `/area/numbers`, `/area/events`; `GET /area/filter-options`, `/identity/profile` (`value` can be repeated), `/identity/shared-imeis`, `/identity/shared-numbers`, `/ipdr/resolve`, `/ipdr/counterparts`, `/ipdr/relay-evidence`; `POST /locations/common`. Fields: see `/docs`.

### `POST /ingest/upload` (multipart/form-data)

For scripts: waits until the files are imported, and does not check for a wrong operator.


| Field | Required | Notes |
|---|---|---|
| `case_id` | yes | Case to attach the records to |
| `file_type` | yes | `CDR`, `IPDR` or `GPRS` (case-insensitive) |
| `operator` | no | Default `UNKNOWN`. Stored as the provider of every record (`AIRTEL`, `JIO`, `VI`) |
| `source_type` | no | `MOBILE` (default, suspect number), `DUMP` (tower dump) or `APPDUMP` (all numbers that contacted one app IP) |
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
  "rows_ingested": 15004,
  "duplicates_ignored": 230,
  "files": [
    { "filename": "airtel_cdr_1.csv",  "status": "SUCCESS",
      "rows_in_file": 15234, "rows_ingested": 15004, "duplicates_ignored": 230,
      "located": { "from_file": 0, "from_tower_db": 14120, "missing": 884 } },
    { "filename": "airtel_cdr_2.xlsx", "status": "FAILED",  "error": "Failed to parse file: ..." }
  ]
}
```

`rows_ingested` counts new records only. `duplicates_ignored` counts records already stored for this case (see [Duplicate records](#duplicate-records)).

### `POST /agent/query` (JSON)

```json
{ "case_id": "CR-DELHI-2026-0089", "prompt": "Top 10 numbers called by 9876543210 last week" }
```
Returns `{ status, kind, generated_sql, columns[], rows[][], query_id, total_rows, truncated }`. The query runs once and returns at most `AGENT_MAX_RESULT_ROWS` rows (`truncated: true` if it hit that cap). `rows` holds the first `AGENT_PAGE_SIZE` rows. When there are more, the whole result is kept in backend memory under `query_id` for paging. Errors: 400 (unsafe or invalid SQL), 503 (Ollama unreachable), 504 (Ollama timeout), 500 (ClickHouse error).

### `GET /agent/results/{query_id}?offset=1000&limit=1000`

The next page of a large AI query result, used by the Data Grid while scrolling. Returns `{ query_id, offset, rows[][], total_rows }`. The server keeps the last `AGENT_RESULT_CACHE_SIZE` results for `AGENT_RESULT_TTL_SECONDS`. After that it returns 404 and the officer runs the query again. Pages are cut from the stored result, not by re-running the SQL with OFFSET: without an ORDER BY, ClickHouse may return rows in a different order each run.

### `POST /analytics/matrix` (JSON)

```json
{ "case_id": "...", "cell_ids": ["CELL_A", "CELL_B"],
  "time_start": "2026-07-15 20:00:00", "time_end": "2026-07-15 23:00:00" }
```
Returns `{ status, matched_count, data: [{ msisdn, towers_matched, towers[] }] }`.

### `GET /analytics/imei-swap/{imei}?case_id=...`

Returns `{ target_imei, sims_found: [{ msisdn, imsi, operator, first_seen, last_seen, call_count }] }`.

### `POST /towers/import` (multipart/form-data)

`files`: one or more tower files (`.xlsx`, `.xls`, `.csv`). Not linked to a case.

```json
{
  "status": "SUCCESS",
  "files": [{ "filename": "Delhi Tower Cell ID info.xlsx", "status": "SUCCESS", "rows_read": 332256,
              "towers": 326516, "added": 326516, "updated": 0, "relocated": 0, "status_changed": 0,
              "kept_not_in_file": 0, "recovered": 7279, "rejected": { "no valid latitude/longitude": 7 },
              "operators": ["JIO"], "circles": ["Delhi"] }],
  "records_located": { "cdr": 7, "ipdr": 0, "gprs": 0 },
  "location_error": null
}
```
`records_located` counts stored records being given a location; the update runs in the background.

### `GET /towers/summary`

Towers per provider and circle: `{ total, groups: [{ operator, circle, towers, decommissioned, last_imported_at, last_file }] }`.

### `GET /towers/lookup/{cell_id}`

One tower by CGI (case-insensitive), or 404.

### `GET /locations/profile?case_id=…&number=…&from=…&to=…`

`from`/`to` are optional (`YYYY-MM-DD` or `YYYY-MM-DD HH:MM`). Returns `{ number, time_from, time_to, summary: { events, events_located, towers, towers_unlocated, first_seen, last_seen, last_location, night_stay, day_location, operators }, towers: [{ cell, lat, lon, events, night_events, nights, day_events, days, first_seen, last_seen, address, … }], unlocated_cells, events: [...], events_truncated }`.

### `GET /locations/companions?case_id=…&number=…&window_minutes=15`

Returns `{ number, window_minutes, companions: [{ number, shared_towers, meetings, first_seen, last_seen, cells, operators }] }`.

### `POST /ipdr/analyse` (JSON)

`{ "case_id": "..." }`. Classifies the case's IPDR records, replacing the previous result, and returns the summary below. 404 if the case has no IPDR records, 409 if an analysis of the case is already running.

### `GET /ipdr/summary?case_id=…`

The last result: `{ analysed, analysed_at, stale, totals: { ipdr_records, app_records, call_records, messaging_records, numbers_with_calls, numbers_with_apps }, apps: [{ app, category, records, numbers, first_seen, last_seen, source_types, confidence }], numbers: [{ msisdn, app, category, records, destinations, first_seen, last_seen, imeis, source_type }], numbers_truncated }`. `stale` is true when IPDR files were uploaded after the analysis.

### `GET /ipdr/events?case_id=…&app=…&category=CALL|MESSAGING&msisdn=…`

App records in time order, in the same shape as `/agent/query` (first page plus `query_id` for `/agent/results/{query_id}`).

### `GET /ipdr/destinations?case_id=…&owner_type=…`

All IPDR records of the case grouped by the owner of the destination IP: `{ database: {loaded, installed, file, prefixes, loaded_at}, owners: [{ owner, owner_type, asns, country, records, numbers, addresses, top_addresses, top_ports }] }`. `owner_type` filters, e.g. `Mobile operator`.

### `GET /ipdr/ip-owner?ip=…` and `GET /ipdr/ip-owner/status`

The owner of one address: `{ ip, owner, kind, asn, country }`, with `owner` = `''` when it is not in the database (400 when `ip` is not an address). The status gives which file is loaded and when.

### `GET /ipdr/signatures`

The recognition rules in the order they are tried.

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
| `AGENT_MAX_RESULT_ROWS` | `50000` | LIMIT added to AI SQL that has none, and the hard cap on rows per result |
| `AGENT_PAGE_SIZE` | `1000` | Rows sent with the answer; the grid fetches the rest page by page |
| `AGENT_RESULT_CACHE_SIZE` / `AGENT_RESULT_TTL_SECONDS` | `4` / `1800` | Recent results kept in memory for paging, and for how long |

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

**Tests:** `docker compose exec backend_api pytest` runs [backend/tests/](backend/tests/): the IPDR parser per operator, date parsing, and the calling-app signatures. The signature tests need the ClickHouse service and are skipped without it.

---

## Current status & known issues

The design documents describe the finished platform. These items are where the code differs today, or are bugs worth knowing about:

**Bugs**
- **`caller_id` means different things per operator.** Airtel and VI CDRs put the target in `caller_id`, whatever the call direction; for incoming Jio calls it is in `receiver_id`. The searches handle this (`CDR_SUBJECT` in records.py); SQL written by the AI agent may not.
- **Phone numbers are stored as the operator wrote them.** The searches compare the clean form (numbers.py); SQL written by the AI agent may miss a spelling.
- **Cell IDs are matched to the tower master exactly (ignoring case), with no format conversion.** Jio IPDR files give 15-character cell IDs (`405858000000001`), while Jio CDRs and the Jio tower file use 13 (`4058580000001`). Whether they can be mapped is unverified: it needs a tower file for the same circle. Airtel uses `404-10-100-1001`; its Delhi and Haryana tower files import. No VI tower file has been tested yet.
- **Searches over one very large case take seconds.** With 7 million records in one case on a laptop: area search about 10 s, phones with several SIMs about 15 s.
- Older installs may still have an empty table named `forensic_logsipdr_records` (from an old typo in the init script). It is unused and safe to drop.
- **Ollama env var name.** `docker-compose.yml` sets `OLLAMA_BASE_URL`, but the code reads `OLLAMA_HOST`. It works only because the default value happens to be the same.

**Not implemented yet**
- Postgres tables (cases, users, SDR, audit) are created but unused: no login/RBAC, case management, SDR lookup or audit logging.
- The link graph (Cytoscape) tab is a placeholder.
- The map plots only the AI result rows already loaded in the grid (the first 1,000 until you scroll).
- The map needs the offline base map installed in `map_tiles/` (not shipped). Heatmaps, geofences and azimuth sectors are not drawn yet.
- No PDF/Excel export, no LangGraph multi-step agent, and no separate read-only (`analyst_readonly`) ClickHouse user for the agent.

**Different from the air-gap / deployment rules in CLAUDE.md**
- The Ollama container is commented out. The backend calls Ollama on the host instead.
- Database and backend ports are published to the host, and the network is not `internal: true`.
- ClickHouse uses the `:latest` image instead of the pinned `24.3-alpine`.
- The frontend calls `http://localhost:8001` directly instead of the nginx `/api/` proxy, so it only works when the browser runs on the same machine as the backend.
