CREATE DATABASE IF NOT EXISTS forensic_logs;

-- 1. CDR RECORDS (15-day TTL from upload time)
CREATE TABLE IF NOT EXISTS forensic_logs.cdr_records (
    case_id String,
    caller_id String,
    receiver_id String,
    call_timestamp DateTime('Asia/Kolkata'),
    duration UInt32,
    call_type Enum8('VOICE_IN'=1, 'VOICE_OUT'=2, 'SMS_IN'=3, 'SMS_OUT'=4, 'DATA'=5, 'ROAMING'=6),
    imei String,
    imsi String,
    cell_id String,
    first_cgi String,
    last_cgi String,
    operator LowCardinality(String),
    circle LowCardinality(String),
    source_type LowCardinality(String) DEFAULT 'MOBILE', -- MOBILE (suspect number) | DUMP (tower dump)
    file_id String,
    ingested_at DateTime('Asia/Kolkata') DEFAULT now(), -- upload time; drives the 15-day retention
    latitude Nullable(Float64),      -- location of the record's cell
    longitude Nullable(Float64),
    location_source LowCardinality(String) DEFAULT '', -- FILE | TOWER_DB | '' (not found yet)
    -- Identifies a record within a case; re-imported duplicates are skipped.
    -- Keep in step with RECORD_KEY_COLUMNS in backend/app/core/schema.py.
    record_hash UInt64 MATERIALIZED cityHash64(tuple(case_id, source_type, operator, caller_id, receiver_id, call_timestamp, duration, call_type, imei, imsi, cell_id, first_cgi, last_cgi, circle)),
    import_id String DEFAULT ''                          -- import job that stored the record
) ENGINE = MergeTree()
PARTITION BY toYYYYMM(call_timestamp)
PRIMARY KEY (case_id, caller_id, imei, call_timestamp)
ORDER BY (case_id, caller_id, imei, call_timestamp)
TTL ingested_at + INTERVAL 15 DAY DELETE;

-- 2. IPDR RECORDS (15-day TTL from upload time)
CREATE TABLE IF NOT EXISTS forensic_logs.ipdr_records (
    case_id String,
    msisdn String,
    
    -- IPv4 & IPv6 Dual-Stack Support
    private_ip String,              -- Stores both IPv4 and IPv6 strings
    public_ip IPv4,                 -- Public IPv4 for CGNAT mapping
    public_ip_v6 Nullable(IPv6),    -- Public IPv6
    public_port UInt16,
    
    dest_ip IPv4,                   -- Target Destination IPv4 (e.g., 141.101.90.1)
    dest_ip_v6 Nullable(IPv6),      -- Target Destination IPv6
    dest_port UInt16,
    
    session_start DateTime('Asia/Kolkata'),
    session_end DateTime('Asia/Kolkata'),
    upload_bytes UInt64,
    download_bytes UInt64,
    
    imei String,
    imsi String,
    cell_id String,
    operator LowCardinality(String),
    source_type LowCardinality(String) DEFAULT 'MOBILE', -- MOBILE (suspect number) | DUMP (tower dump)
    file_id String,
    ingested_at DateTime('Asia/Kolkata') DEFAULT now(), -- upload time; drives the 15-day retention
    latitude Nullable(Float64),      -- location of the record's cell
    longitude Nullable(Float64),
    location_source LowCardinality(String) DEFAULT '', -- FILE | TOWER_DB | '' (not found yet)
    -- Identifies a record within a case; re-imported duplicates are skipped.
    -- Keep in step with RECORD_KEY_COLUMNS in backend/app/core/schema.py.
    record_hash UInt64 MATERIALIZED cityHash64(tuple(case_id, source_type, operator, msisdn, private_ip, public_ip, public_ip_v6, public_port, dest_ip, dest_ip_v6, dest_port, session_start, session_end, upload_bytes, download_bytes, imei, imsi, cell_id, event_time, source_port)),
    -- See IPDR_EXTRA_COLUMNS in backend/app/core/schema.py
    event_time DateTime('Asia/Kolkata') DEFAULT session_start, -- time of this connection (Airtel Event_Start_Time, Jio TIME1)
    last_cell_id String DEFAULT '',                      -- cell at the end of the session (Jio)
    network_type LowCardinality(String) DEFAULT '',      -- 2G / 4G / 5G
    roaming_circle LowCardinality(String) DEFAULT '',
    apn LowCardinality(String) DEFAULT '',               -- e.g. airtelgprs.com, airteliot.com, jionet
    pdp_ipv4 String DEFAULT '',                          -- addresses assigned to the phone for the session (VI)
    pdp_ipv6 String DEFAULT '',
    source_port UInt16 DEFAULT 0,                        -- port the phone used (public_port: after NAT)
    import_id String DEFAULT ''                          -- import job that stored the record
) ENGINE = MergeTree()
PARTITION BY toYYYYMM(session_start)
PRIMARY KEY (case_id, dest_ip, session_start)
ORDER BY (case_id, dest_ip, session_start, public_ip, msisdn)
TTL ingested_at + INTERVAL 15 DAY DELETE;

-- 3. GPRS / MOBILE DATA RECORDS (15-day TTL from upload time)
CREATE TABLE IF NOT EXISTS forensic_logs.gprs_records (
    case_id String,
    msisdn String,
    
    -- IP Allocation (IPv4 & IPv6 Dual-Stack)
    ipv4 Nullable(IPv4),             -- Local IPv4 (e.g., 100.81.113.225)
    ipv6 Nullable(IPv6),             -- Local IPv6 (e.g., 2401:4900:5f13:1026::)
    translated_ip Nullable(IPv4),    -- CGNAT Public IPv4
    translated_port UInt16,          -- NAT Public Port
    destination_ip Nullable(IPv4),   -- External Target IPv4
    destination_port UInt16,         -- Target Port
    
    -- Session Metrics
    session_start DateTime('Asia/Kolkata'),
    session_end DateTime('Asia/Kolkata'),
    download_bytes UInt64,
    upload_bytes UInt64,
    total_bytes UInt64,
    
    -- Device & Network Metadata
    imei String,
    imsi String,
    cgi String,                      -- Cell Global Identifier / Cell ID
    roaming_circle LowCardinality(String),
    operator LowCardinality(String), -- Airtel, Jio, VI
    network_type LowCardinality(String), -- 2G, 3G, 4G, 5G
    source_type LowCardinality(String) DEFAULT 'MOBILE', -- MOBILE (suspect number) | DUMP (tower dump)
    file_id String,
    ingested_at DateTime('Asia/Kolkata') DEFAULT now(), -- upload time; drives the 15-day retention
    latitude Nullable(Float64),      -- location of the record's cell
    longitude Nullable(Float64),
    location_source LowCardinality(String) DEFAULT '', -- FILE | TOWER_DB | '' (not found yet)
    -- Identifies a record within a case; re-imported duplicates are skipped.
    -- Keep in step with RECORD_KEY_COLUMNS in backend/app/core/schema.py.
    record_hash UInt64 MATERIALIZED cityHash64(tuple(case_id, source_type, operator, msisdn, ipv4, ipv6, translated_ip, translated_port, destination_ip, destination_port, session_start, session_end, download_bytes, upload_bytes, total_bytes, imei, imsi, cgi, roaming_circle, network_type)),
    import_id String DEFAULT ''                          -- import job that stored the record
) ENGINE = MergeTree()
PARTITION BY toYYYYMM(session_start)
PRIMARY KEY (case_id, msisdn, session_start)
ORDER BY (case_id, msisdn, session_start, imei)
TTL ingested_at + INTERVAL 15 DAY DELETE;

-- 3b. IPDR APP EVENTS: IPDR records recognised as calling / messaging app
-- traffic (WhatsApp, Telegram, Signal, ...). Rebuilt per case by
-- POST /ipdr/analyse from the signatures in backend/app/core/voip_signatures.py.
-- ingested_at is copied from the IPDR record, so results expire with it.
CREATE TABLE IF NOT EXISTS forensic_logs.ipdr_app_events (
    case_id String,
    source_type LowCardinality(String),
    operator LowCardinality(String),
    msisdn String,
    imei String,
    imsi String,
    app LowCardinality(String),         -- WhatsApp, Telegram, Signal, ...
    category LowCardinality(String),    -- CALL | MESSAGING
    confidence LowCardinality(String),  -- HIGH | MEDIUM | LOW
    rule_id LowCardinality(String),     -- signature that matched
    dest_ip String,                     -- IPv4 or IPv6
    dest_port UInt16,
    public_ip String,
    public_port UInt16,
    session_start DateTime('Asia/Kolkata'),
    session_end DateTime('Asia/Kolkata'),
    event_time DateTime('Asia/Kolkata') DEFAULT session_start, -- time of the connection
    upload_bytes UInt64,
    download_bytes UInt64,
    cell_id String,
    latitude Nullable(Float64),
    longitude Nullable(Float64),
    file_id String,
    record_hash UInt64,                 -- the ipdr_records row it came from
    ingested_at DateTime('Asia/Kolkata'),
    analysed_at DateTime('Asia/Kolkata') DEFAULT now()
) ENGINE = MergeTree()
PARTITION BY toYYYYMM(session_start)
ORDER BY (case_id, msisdn, app, session_start)
TTL ingested_at + INTERVAL 15 DAY DELETE;

-- Cell locations come from the PostgreSQL cell_towers master through the
-- dictionary forensic_logs.cell_towers_dict. The backend creates it on startup
-- (backend/app/core/schema.py) because it needs the Postgres credentials.

-- 4. TOWER DUMP RECORDS (legacy: no longer written to).
-- Tower dumps are now stored in cdr_records / ipdr_records / gprs_records with
-- source_type = 'DUMP', next to the suspect-mobile records (source_type = 'MOBILE').
CREATE TABLE IF NOT EXISTS forensic_logs.tower_dump_records (
    case_id String,
    cell_id String,
    msisdn String,
    imei String,
    imsi String,
    connection_time DateTime('Asia/Kolkata'),
    duration UInt32,
    operator LowCardinality(String),
    file_id String
) ENGINE = MergeTree()
PARTITION BY toYYYYMM(connection_time)
PRIMARY KEY (case_id, cell_id, connection_time)
ORDER BY (case_id, cell_id, connection_time, msisdn)
TTL connection_time + INTERVAL 15 DAY DELETE;