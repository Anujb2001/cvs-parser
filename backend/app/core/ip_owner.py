"""Who owns an IP address: operator, ISP, cloud, CDN or app company. Offline.

The data is the IPtoASN database (https://iptoasn.com, public domain, PDDL
v1.0): every routed IPv4/IPv6 range with the number (ASN), name and country
of the network that announces it. The station is air-gapped, so the file is
copied into ip_data/ (see ip_data/README.md) and loaded into ClickHouse:

    file (ranges) -> forensic_logs.ip_owners (CIDR prefixes)
                  -> dictionary forensic_logs.ip_owner_dict (IP_TRIE layout)

Queries then look an address up with owner_sql(). The load runs on backend
startup when the file is new or changed; it takes about a minute.
"""

import gzip
import hashlib
import ipaddress
import logging
import os
from typing import Optional

from app.core.config import settings
from app.core.database import get_clickhouse_client

logger = logging.getLogger(__name__)

DB = "forensic_logs"
TABLE = f"{DB}.ip_owners"
DICT = f"{DB}.ip_owner_dict"
SOURCE_TABLE = f"{DB}.ip_owner_source"  # one row: which file is loaded
BATCH = 100_000

# Readable names and a type for the networks seen most in Indian IPDR.
# Others show the registry name, e.g. "LEASEWEB-NL-AMS-01 LeaseWeb Netherlands B.V.".
MOBILE, ISP, CLOUD, CDN, APP = "Mobile operator", "ISP", "Cloud / hosting", "CDN", "App / service company"
PHONE_MAKER = "Phone maker"
PRIVATE = "Private network"

# Not in any public database: addresses inside the operator's own network
# (its DNS servers, gateways, CGNAT). Included as rows with ASN 0.
PRIVATE_PREFIXES = [
    ("10.0.0.0/8", "Private address (operator internal)"),
    ("172.16.0.0/12", "Private address (operator internal)"),
    ("192.168.0.0/16", "Private address (operator internal)"),
    ("100.64.0.0/10", "Carrier-grade NAT address (operator internal)"),
    ("fc00::/7", "Private address (operator internal)"),
]
KNOWN_ASNS = {
    55836: ("Reliance Jio", MOBILE), 64049: ("Reliance Jio", MOBILE),
    45609: ("Bharti Airtel (mobile)", MOBILE), 9498: ("Bharti Airtel", ISP),
    24560: ("Bharti Airtel (broadband)", ISP),
    38266: ("Vodafone Idea (Vi)", MOBILE), 55410: ("Vodafone Idea (Vi)", MOBILE),
    45271: ("Vodafone Idea (Vi)", MOBILE),
    9829: ("BSNL", ISP), 17813: ("MTNL", ISP), 24309: ("ACT Fibernet", ISP),
    17488: ("Hathway", ISP), 133982: ("Excitel", ISP), 4755: ("Tata Communications", ISP),
    9583: ("Sify", ISP), 18101: ("Reliance Communications", ISP),
    16509: ("Amazon AWS", CLOUD), 14618: ("Amazon AWS", CLOUD),
    396982: ("Google Cloud", CLOUD), 8075: ("Microsoft (Azure / Teams / Skype)", CLOUD),
    8069: ("Microsoft (Azure / Teams / Skype)", CLOUD),
    31898: ("Oracle Cloud", CLOUD), 14061: ("DigitalOcean", CLOUD), 63949: ("Akamai Linode", CLOUD),
    24940: ("Hetzner", CLOUD), 16276: ("OVH", CLOUD), 60781: ("LeaseWeb", CLOUD),
    28753: ("LeaseWeb", CLOUD), 20473: ("Vultr", CLOUD), 45102: ("Alibaba Cloud", CLOUD),
    132203: ("Tencent Cloud", CLOUD),
    13335: ("Cloudflare", CDN), 20940: ("Akamai", CDN), 16625: ("Akamai", CDN),
    54113: ("Fastly", CDN),
    32934: ("Meta (WhatsApp / Facebook / Instagram)", APP), 15169: ("Google", APP),
    714: ("Apple", APP), 6185: ("Apple", APP),
    62041: ("Telegram", APP), 62014: ("Telegram", APP), 59930: ("Telegram", APP),
    44907: ("Telegram", APP), 211157: ("Telegram", APP),
    13414: ("X (Twitter)", APP), 2906: ("Netflix", APP),
    63593: ("OPPO / Realme / OnePlus (HeyTap)", PHONE_MAKER),
}


def _sql_str(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def owner_sql(address: str, field: str = "owner") -> str:
    """ClickHouse expression: field (owner | kind | asn | country) of the
    network that owns address (a String holding an IPv4 or IPv6 address).
    '' (0 for asn) when unknown or when the database is not loaded."""
    default = "toUInt32(0)" if field == "asn" else "''"
    return (
        f"multiIf(isIPv4String({address}), dictGetOrDefault('{DICT}', '{field}', "
        f"tuple(toIPv4OrDefault({address})), {default}), "
        f"isIPv6String({address}), dictGetOrDefault('{DICT}', '{field}', "
        f"tuple(toIPv6OrDefault({address})), {default}), {default})"
    )


def _dictionary_ddl() -> str:
    return f"""
        CREATE OR REPLACE DICTIONARY {DICT} (
            prefix String,
            asn UInt32,
            owner String,
            kind String,
            country String
        )
        PRIMARY KEY prefix
        SOURCE(CLICKHOUSE(
            DB '{DB}' TABLE 'ip_owners'
            USER {_sql_str(settings.CLICKHOUSE_USER)} PASSWORD {_sql_str(settings.CLICKHOUSE_PASSWORD)}
        ))
        LAYOUT(IP_TRIE)
        LIFETIME(0)
    """


def _file_signature(path: str) -> str:
    """Changes with the file and with KNOWN_ASNS (applied at load time)."""
    st = os.stat(path)
    names = hashlib.sha1(repr((sorted(KNOWN_ASNS.items()), PRIVATE_PREFIXES)).encode()).hexdigest()[:12]
    return f"{os.path.basename(path)}:{st.st_size}:{int(st.st_mtime)}:{names}"


def _rows(path: str):
    """CIDR rows (prefix, asn, owner, kind, country) from the IPtoASN file."""
    for prefix, name in PRIVATE_PREFIXES:
        yield (prefix, 0, name, PRIVATE, "")
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 5 or parts[2] == "0":  # ASN 0: not routed
                continue
            start, end, asn_text, country, description = parts[:5]
            asn = int(asn_text)
            owner, kind = KNOWN_ASNS.get(asn, (description, ""))
            country = "" if country == "None" else country
            first, last = ipaddress.ip_address(start), ipaddress.ip_address(end)
            for net in ipaddress.summarize_address_range(first, last):
                yield (str(net), asn, owner, kind, country)


def load_ip_owners(force: bool = False) -> None:
    """Load the IP owner file into ClickHouse if it is new or changed.
    Logs and returns on any problem: lookups then return ''."""
    path = settings.IP_OWNER_FILE
    try:
        client = get_clickhouse_client()
        client.command(
            f"CREATE TABLE IF NOT EXISTS {TABLE} (prefix String, asn UInt32, owner String, "
            "kind LowCardinality(String), country LowCardinality(String)) "
            "ENGINE = MergeTree ORDER BY prefix"
        )
        client.command(
            f"CREATE TABLE IF NOT EXISTS {SOURCE_TABLE} (file String, prefixes UInt64, "
            "loaded_at DateTime('Asia/Kolkata') DEFAULT now()) ENGINE = TinyLog"
        )
        client.command(_dictionary_ddl())

        if not os.path.exists(path):
            logger.warning("IP owner database not installed (%s): see ip_data/README.md", path)
            return
        signature = _file_signature(path)
        loaded = client.query(f"SELECT file FROM {SOURCE_TABLE}").result_rows
        if loaded and loaded[0][0] == signature and not force:
            client.command(f"SYSTEM RELOAD DICTIONARY {DICT}")
            return

        # Fill a new table and swap it in, so lookups keep working meanwhile
        staging = f"{DB}.ip_owners_loading"
        client.command(f"DROP TABLE IF EXISTS {staging}")
        client.command(f"CREATE TABLE {staging} AS {TABLE}")
        columns = ["prefix", "asn", "owner", "kind", "country"]
        batch, total = [], 0
        for row in _rows(path):
            batch.append(row)
            if len(batch) >= BATCH:
                client.insert(staging, batch, column_names=columns)
                total += len(batch)
                batch = []
        if batch:
            client.insert(staging, batch, column_names=columns)
            total += len(batch)
        client.command(f"EXCHANGE TABLES {staging} AND {TABLE}")
        client.command(f"DROP TABLE IF EXISTS {staging}")
        client.command(f"TRUNCATE TABLE {SOURCE_TABLE}")
        client.insert(SOURCE_TABLE, [(signature, total)], column_names=["file", "prefixes"])
        client.command(f"SYSTEM RELOAD DICTIONARY {DICT}")
        logger.info("IP owner database loaded: %s prefixes from %s", total, path)
    except Exception as e:
        logger.error("IP owner database load failed (%s): %s", type(e).__name__, e)


def status() -> dict:
    """Which IP owner file is loaded, for the UI."""
    try:
        rows = get_clickhouse_client().query(
            f"SELECT file, prefixes, toString(loaded_at) FROM {SOURCE_TABLE}"
        ).result_rows
    except Exception:
        rows = []
    installed = os.path.exists(settings.IP_OWNER_FILE)
    if not rows:
        return {"loaded": False, "installed": installed, "file": None, "prefixes": 0, "loaded_at": None}
    file, prefixes, loaded_at = rows[0]
    return {
        "loaded": True,
        "installed": installed,
        "file": file.split(":")[0],
        "prefixes": prefixes,
        "loaded_at": loaded_at,
    }


def lookup(address: str) -> Optional[dict]:
    """Owner of one address, or None when it is not a valid IP address."""
    try:
        address = ipaddress.ip_address(address.strip()).compressed
    except ValueError:
        return None
    row = get_clickhouse_client().query(
        f"SELECT {owner_sql('{a:String}', 'owner')}, {owner_sql('{a:String}', 'kind')}, "
        f"{owner_sql('{a:String}', 'asn')}, {owner_sql('{a:String}', 'country')}",
        parameters={"a": address},
    ).result_rows[0]
    return {"ip": address, "owner": row[0], "kind": row[1], "asn": row[2], "country": row[3]}
