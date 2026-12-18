"""Idempotent ClickHouse schema migrations, run on backend startup.

scripts/clickhouse-init.sql only runs when the ClickHouse volume is created,
so changes to it never reach an existing installation. Every step here checks
the live schema first, so it is safe to run on every start and does nothing
once the database is up to date. Keep this file and clickhouse-init.sql in step.
"""

import logging

from app.core.database import get_clickhouse_client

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
        {INGESTED_AT_COLUMN}
    ) ENGINE = MergeTree()
    PARTITION BY toYYYYMM(session_start)
    PRIMARY KEY (case_id, dest_ip, session_start)
    ORDER BY (case_id, dest_ip, session_start, public_ip, msisdn)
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

    if "TTL ingested_at" not in _create_query(client, table):
        client.command(f"ALTER TABLE {DB}.{table} MODIFY TTL {RETENTION_TTL}")
        logger.info("%s: retention now counts from ingested_at", table)


def apply_clickhouse_migrations() -> None:
    """Bring the ClickHouse schema up to date. Logs failures, never raises."""
    try:
        client = get_clickhouse_client()
        client.command(CREATE_IPDR_TABLE)
        for table, source_type_after in RECORD_TABLES.items():
            _migrate_table(client, table, source_type_after)
    except Exception as e:
        logger.error("ClickHouse migration failed (%s): %s", type(e).__name__, e)
        return
    logger.info("ClickHouse schema is up to date")
