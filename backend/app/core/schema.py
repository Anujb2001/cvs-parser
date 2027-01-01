"""Idempotent ClickHouse schema migrations, run on backend startup.

scripts/clickhouse-init.sql only runs when the ClickHouse volume is created,
so changes to it never reach an existing installation. Every step here checks
the live schema first, so it is safe to run on every start and does nothing
once the database is up to date. Keep this file and clickhouse-init.sql in step.
"""

import logging
import re

from app.core.config import settings
from app.core.database import get_clickhouse_client
from app.core.tower_locations import TOWER_DICT

logger = logging.getLogger(__name__)

DB = "forensic_logs"

# Tables holding operator records. Each holds both suspect-mobile and
# tower-dump data, told apart by source_type. The value is the column that
# source_type is placed after.
RECORD_TABLES = {
    "cdr_records": "circle",
    "ipdr_records": "operator",
    "gprs_records": "network_type",
}

SOURCE_TYPE_COLUMN = "source_type LowCardinality(String) DEFAULT 'MOBILE'"
INGESTED_AT_COLUMN = "ingested_at DateTime('Asia/Kolkata') DEFAULT now()"
# Location of the record's cell. location_source: 'FILE' | 'TOWER_DB' | ''
LOCATION_COLUMNS = [
    ("latitude", "latitude Nullable(Float64)"),
    ("longitude", "longitude Nullable(Float64)"),
    ("location_source", "location_source LowCardinality(String) DEFAULT ''"),
]
# Content columns that identify a record within a case. A record whose values
# match one already stored for the same case is a duplicate and is not
# inserted again. Upload metadata (file_id, ingested_at) and derived location
# fields are left out, so the same row from another file still matches.
# source_type is included: the same call in a tower dump and in the suspect's
# own CDR is kept in both views.
RECORD_KEY_COLUMNS = {
    "cdr_records": [
        "case_id", "source_type", "operator", "caller_id", "receiver_id",
        "call_timestamp", "duration", "call_type", "imei", "imsi", "cell_id",
        "first_cgi", "last_cgi", "circle",
    ],
    "ipdr_records": [
        "case_id", "source_type", "operator", "msisdn", "private_ip", "public_ip",
        "public_ip_v6", "public_port", "dest_ip", "dest_ip_v6", "dest_port",
        "session_start", "session_end", "upload_bytes", "download_bytes",
        "imei", "imsi", "cell_id", "event_time", "source_port",
    ],
    "gprs_records": [
        "case_id", "source_type", "operator", "msisdn", "ipv4", "ipv6",
        "translated_ip", "translated_port", "destination_ip", "destination_port",
        "session_start", "session_end", "download_bytes", "upload_bytes",
        "total_bytes", "imei", "imsi", "cgi", "roaming_circle", "network_type",
    ],
}


# IPDR columns added after the first release.
#   event_time:   time of this connection (Airtel Event_Start_Time, Jio TIME1).
#                 session_start/end are the data session's (Airtel) or the IP
#                 allocation's (Jio) times, up to 2 h away. Defaults to
#                 session_start, which is the connection's time for VI.
#   last_cell_id: cell at the end of the session (Jio)
#   pdp_ipv4/v6:  addresses assigned to the phone for the session (VI), as
#                 opposed to private_ip / public_ip_v6, the ones the connection used
#   source_port:  port the phone used (public_port is the one after NAT)
IPDR_EXTRA_COLUMNS = [
    ("event_time", "event_time DateTime('Asia/Kolkata') DEFAULT session_start"),
    ("last_cell_id", "last_cell_id String DEFAULT ''"),
    ("network_type", "network_type LowCardinality(String) DEFAULT ''"),
    ("roaming_circle", "roaming_circle LowCardinality(String) DEFAULT ''"),
    ("apn", "apn LowCardinality(String) DEFAULT ''"),
    ("pdp_ipv4", "pdp_ipv4 String DEFAULT ''"),
    ("pdp_ipv6", "pdp_ipv6 String DEFAULT ''"),
    ("source_port", "source_port UInt16 DEFAULT 0"),
]

# The import job that stored the record (Postgres import_jobs.job_id). Lets a
# failed or cancelled import be removed completely.
# '' marks records stored before import jobs existed. Their IPDR record_hash
# left out event_time, so it cannot be compared with today's: see
# legacy_ipdr_count().
IMPORT_ID_COLUMN = "import_id String DEFAULT ''"


def record_hash_column(table: str) -> str:
    """Column computed by ClickHouse on insert. A tuple is hashed because
    cityHash64 of separate arguments is NULL when any of them is NULL."""
    return (
        "record_hash UInt64 MATERIALIZED cityHash64(tuple("
        + ", ".join(RECORD_KEY_COLUMNS[table])
        + "))"
    )


# Retention counts from upload, not from the event: operator data is usually
# older than 15 days when it arrives and would otherwise be deleted at once.
RETENTION_TTL = "ingested_at + INTERVAL 15 DAY DELETE"

# Older init scripts created "forensic_logsipdr_records" (missing dot), so
# IPDR uploads had no table to go to. Create the correct one if missing.
CREATE_IPDR_TABLE = f"""
    CREATE TABLE IF NOT EXISTS {DB}.ipdr_records (
        case_id String,
        msisdn String,
        private_ip String,
        public_ip IPv4,
        public_ip_v6 Nullable(IPv6),
        public_port UInt16,
        dest_ip IPv4,
        dest_ip_v6 Nullable(IPv6),
        dest_port UInt16,
        session_start DateTime('Asia/Kolkata'),
        session_end DateTime('Asia/Kolkata'),
        upload_bytes UInt64,
        download_bytes UInt64,
        imei String,
        imsi String,
        cell_id String,
        operator LowCardinality(String),
        {SOURCE_TYPE_COLUMN},
        file_id String,
        {INGESTED_AT_COLUMN},
        latitude Nullable(Float64),
        longitude Nullable(Float64),
        location_source LowCardinality(String) DEFAULT '',
        {record_hash_column("ipdr_records")},
        {", ".join(definition for _, definition in IPDR_EXTRA_COLUMNS)},
        {IMPORT_ID_COLUMN}
    ) ENGINE = MergeTree()
    PARTITION BY toYYYYMM(session_start)
    PRIMARY KEY (case_id, dest_ip, session_start)
    ORDER BY (case_id, dest_ip, session_start, public_ip, msisdn)
    TTL {RETENTION_TTL}
"""


# IPDR records recognised as calling / messaging app traffic (see
# app/core/voip_signatures.py). Rebuilt per case by POST /ipdr/analyse.
# ingested_at is copied from the IPDR record, so a result expires with the
# record it came from.
# Time of the connection (ipdr_records.event_time). Added after the first
# release; results stored before it read session_start.
APP_EVENT_TIME_COLUMN = "event_time DateTime('Asia/Kolkata') DEFAULT session_start"

CREATE_IPDR_APP_EVENTS_TABLE = f"""
    CREATE TABLE IF NOT EXISTS {DB}.ipdr_app_events (
        case_id String,
        source_type LowCardinality(String),
        operator LowCardinality(String),
        msisdn String,
        imei String,
        imsi String,
        app LowCardinality(String),
        category LowCardinality(String),
        confidence LowCardinality(String),
        rule_id LowCardinality(String),
        dest_ip String,
        dest_port UInt16,
        public_ip String,
        public_port UInt16,
        session_start DateTime('Asia/Kolkata'),
        session_end DateTime('Asia/Kolkata'),
        {APP_EVENT_TIME_COLUMN},
        upload_bytes UInt64,
        download_bytes UInt64,
        cell_id String,
        latitude Nullable(Float64),
        longitude Nullable(Float64),
        file_id String,
        record_hash UInt64,
        ingested_at DateTime('Asia/Kolkata'),
        analysed_at DateTime('Asia/Kolkata') DEFAULT now()
    ) ENGINE = MergeTree()
    PARTITION BY toYYYYMM(session_start)
    ORDER BY (case_id, msisdn, app, session_start)
    TTL {RETENTION_TTL}
"""


def _columns(client, table: str) -> set:
    rows = client.query(
        "SELECT name FROM system.columns WHERE database = {db:String} AND table = {t:String}",
        parameters={"db": DB, "t": table},
    ).result_rows
    return {r[0] for r in rows}


def _create_query(client, table: str) -> str:
    rows = client.query(
        "SELECT create_table_query FROM system.tables WHERE database = {db:String} AND name = {t:String}",
        parameters={"db": DB, "t": table},
    ).result_rows
    return rows[0][0] if rows else ""


def _hash_is_outdated(client, table: str) -> bool:
    """The stored record_hash expression lacks a column of RECORD_KEY_COLUMNS."""
    rows = client.query(
        "SELECT default_expression FROM system.columns "
        "WHERE database = {db:String} AND table = {t:String} AND name = 'record_hash'",
        parameters={"db": DB, "t": table},
    ).result_rows
    used = set(re.findall(r"\w+", rows[0][0])) if rows else set()
    return not set(RECORD_KEY_COLUMNS[table]) <= used


def legacy_ipdr_count(client, case_id: str) -> int:
    """IPDR records of the case stored before import jobs existed. Uploading
    more IPDR next to them could store the same record twice, because their
    record_hash was computed without the connection time."""
    return client.query(
        f"SELECT count() FROM {DB}.ipdr_records WHERE case_id = {{case_id:String}} AND import_id = ''",
        parameters={"case_id": case_id},
    ).result_rows[0][0]


def _migrate_table(client, table: str, source_type_after: str) -> None:
    columns = _columns(client, table)
    if not columns:
        logger.warning("ClickHouse table %s.%s is missing; skipped", DB, table)
        return

    if "source_type" not in columns:
        client.command(
            f"ALTER TABLE {DB}.{table} ADD COLUMN {SOURCE_TYPE_COLUMN} AFTER {source_type_after}"
        )
        logger.info("%s: added source_type", table)

    if "ingested_at" not in columns:
        client.command(f"ALTER TABLE {DB}.{table} ADD COLUMN {INGESTED_AT_COLUMN}")
        # Store the value for rows that already exist; otherwise their default
        # now() would be re-evaluated on every read and they would never expire.
        client.command(f"ALTER TABLE {DB}.{table} MATERIALIZE COLUMN ingested_at")
        logger.info("%s: added ingested_at", table)

    for name, definition in LOCATION_COLUMNS:
        if name not in columns:
            client.command(f"ALTER TABLE {DB}.{table} ADD COLUMN {definition}")
            logger.info("%s: added %s", table, name)

    if table == "ipdr_records":
        for name, definition in IPDR_EXTRA_COLUMNS:
            if name not in columns:
                client.command(f"ALTER TABLE {DB}.{table} ADD COLUMN {definition}")
                logger.info("%s: added %s", table, name)
        if "event_time" not in columns:
            # Store session_start for existing rows (their best available time)
            client.command(f"ALTER TABLE {DB}.{table} MATERIALIZE COLUMN event_time")

    if "import_id" not in columns:
        client.command(f"ALTER TABLE {DB}.{table} ADD COLUMN {IMPORT_ID_COLUMN}")
        logger.info("%s: added import_id", table)

    if "record_hash" not in columns:
        client.command(f"ALTER TABLE {DB}.{table} ADD COLUMN {record_hash_column(table)}")
        # Store it for existing rows, so duplicate checks don't recompute it
        client.command(f"ALTER TABLE {DB}.{table} MATERIALIZE COLUMN record_hash")
        logger.info("%s: added record_hash", table)
    elif _hash_is_outdated(client, table):
        # Applies to records stored from now on; existing ones keep their hash
        client.command(f"ALTER TABLE {DB}.{table} MODIFY COLUMN {record_hash_column(table)}")
        logger.info("%s: record_hash now covers %s", table, ", ".join(RECORD_KEY_COLUMNS[table]))

    if "TTL ingested_at" not in _create_query(client, table):
        client.command(f"ALTER TABLE {DB}.{table} MODIFY TTL {RETENTION_TTL}")
        logger.info("%s: retention now counts from ingested_at", table)


def _tower_dictionary_ddl() -> str:
    """ClickHouse view of the Postgres cell-tower master, keyed by lower-case CGI.

    Recreated on every start so it follows the Postgres settings. LIFETIME(0):
    never reloaded on its own; the tower import runs SYSTEM RELOAD DICTIONARY.
    """
    def q(value) -> str:
        return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"

    return f"""
        CREATE OR REPLACE DICTIONARY {TOWER_DICT} (
            cell_id String,
            latitude Float64,
            longitude Float64
        )
        PRIMARY KEY cell_id
        SOURCE(POSTGRESQL(
            host {q(settings.POSTGRES_HOST)} port {int(settings.POSTGRES_PORT)}
            user {q(settings.POSTGRES_USER)} password {q(settings.POSTGRES_PASSWORD)}
            db {q(settings.POSTGRES_DB)} table 'cell_towers'
        ))
        LAYOUT(COMPLEX_KEY_HASHED())
        LIFETIME(0)
    """


def apply_clickhouse_migrations() -> None:
    """Bring the ClickHouse schema up to date. Logs failures, never raises."""
    try:
        client = get_clickhouse_client()
        client.command(CREATE_IPDR_TABLE)
        client.command(CREATE_IPDR_APP_EVENTS_TABLE)
        client.command(
            f"ALTER TABLE {DB}.ipdr_app_events ADD COLUMN IF NOT EXISTS "
            f"{APP_EVENT_TIME_COLUMN} AFTER session_end"
        )
        for table, source_type_after in RECORD_TABLES.items():
            _migrate_table(client, table, source_type_after)
        client.command(_tower_dictionary_ddl())
    except Exception as e:
        logger.error("ClickHouse migration failed (%s): %s", type(e).__name__, e)
        return
    logger.info("ClickHouse schema is up to date")


# Cell-tower master (PostgreSQL). Operators send one file per circle every
# month: towers are upserted by CGI and never deleted, because records from
# earlier months still point at towers that later drop out of the files.
POSTGRES_MIGRATIONS = [
    "ALTER TABLE cell_towers ALTER COLUMN circle TYPE TEXT",
    """ALTER TABLE cell_towers
        ADD COLUMN IF NOT EXISTS town TEXT,
        ADD COLUMN IF NOT EXISTS site_name TEXT,
        ADD COLUMN IF NOT EXISTS landmark TEXT,
        ADD COLUMN IF NOT EXISTS status TEXT,
        ADD COLUMN IF NOT EXISTS status_changed_at TIMESTAMP,
        ADD COLUMN IF NOT EXISTS source_file TEXT,
        ADD COLUMN IF NOT EXISTS first_imported_at TIMESTAMPTZ DEFAULT now(),
        ADD COLUMN IF NOT EXISTS last_imported_at TIMESTAMPTZ DEFAULT now()""",
    "CREATE INDEX IF NOT EXISTS idx_cell_towers_operator_circle ON cell_towers(operator, circle)",
    # Distance searches in metres (area search) compare geography, not geometry
    "CREATE INDEX IF NOT EXISTS idx_cell_towers_geog ON cell_towers USING GIST((geom::geography))",
    # File imports, run one at a time by app/worker.py
    """CREATE TABLE IF NOT EXISTS import_jobs (
        job_id TEXT PRIMARY KEY,
        case_id TEXT NOT NULL,
        filename TEXT NOT NULL,
        file_type TEXT NOT NULL,
        operator TEXT NOT NULL,
        source_type TEXT NOT NULL,
        size_bytes BIGINT NOT NULL,
        file_path TEXT,
        state TEXT NOT NULL,
        detected JSONB,
        rows_read BIGINT NOT NULL DEFAULT 0,
        percent INT NOT NULL DEFAULT 0,
        result JSONB,
        error TEXT,
        cancel_requested BOOLEAN NOT NULL DEFAULT false,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS idx_import_jobs_case ON import_jobs(case_id, created_at)",
]


async def apply_postgres_migrations(pool) -> None:
    """Bring the Postgres schema up to date. Logs failures, never raises."""
    try:
        async with pool.acquire() as conn:
            circle_type = await conn.fetchval(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_name = 'cell_towers' AND column_name = 'circle'"
            )
            for statement in POSTGRES_MIGRATIONS:
                if "ALTER COLUMN circle TYPE TEXT" in statement and circle_type == "text":
                    continue
                await conn.execute(statement)
    except Exception as e:
        logger.error("Postgres migration failed (%s): %s", type(e).__name__, e)
        return
    logger.info("Postgres schema is up to date")
