"""Signatures that tell which calling / messaging app an IPDR record belongs to.

An IPDR record only says "this phone talked to IP X on port Y". Calling apps
are recognisable from that pair: each one sends call media through relay
servers on its own IP ranges, on characteristic ports. For example Telegram
calls go to its 91.108.x reflectors on ports 596-599 / 1400, and WhatsApp call
set-up goes to Meta servers on STUN port 3478.

Rules are tried in order and the first match wins, so specific rules (known
app IPs) come before generic ones (any STUN server). A record that matches no
rule is not an app record and is left out of the analysis.

category:
    CALL       the record is call traffic (set-up, relay or media)
    MESSAGING  the app was in use (chat connection), but not necessarily a call
confidence:
    HIGH       app-owned IP range and the app's call ports
    MEDIUM     strong pattern, but the IP list or the app is not certain
    LOW        looks like VoIP, app unknown

The rules become one ClickHouse expression (see classification_sql), so a
case's records are classified inside the database in a single pass.
"""

import ipaddress
from dataclasses import dataclass
from typing import List, Tuple

PortRange = Tuple[int, int]


@dataclass(frozen=True)
class Signature:
    id: str
    app: str
    category: str  # CALL | MESSAGING
    confidence: str  # HIGH | MEDIUM | LOW
    # Destination networks (IPv4 or IPv6 CIDR). Empty: any destination.
    networks: Tuple[str, ...] = ()
    # Text found in the destination IPv6 address (Meta writes "face:b00c" in
    # its server addresses, also in caches hosted inside Indian operators).
    ipv6_markers: Tuple[str, ...] = ()
    # Destination port ranges, inclusive. Empty: any port.
    ports: Tuple[PortRange, ...] = ()
    evidence: str = ""
    # For addresses that are each too common to count alone (shared cloud
    # servers): a record matches only when the same number reached at least
    # this many different addresses of the rule in the same 10-minute block.
    min_distinct: int = 0


# ---- Networks --------------------------------------------------------------

# Meta (WhatsApp, Facebook, Instagram, Messenger share these ranges)
META = (
    "31.13.24.0/21", "31.13.64.0/18", "45.64.40.0/22", "57.144.0.0/14",
    "66.220.144.0/20", "69.63.176.0/20", "69.171.224.0/19", "74.119.76.0/22",
    "102.132.96.0/20", "103.4.96.0/22", "129.134.0.0/16", "157.240.0.0/16",
    "163.70.128.0/17", "173.252.64.0/18", "179.60.192.0/22", "185.60.216.0/22",
    "204.15.20.0/22", "2a03:2880::/32",
)
META_MARKERS = (":face:b00c:",)

# Telegram (published address list)
TELEGRAM = (
    "91.105.192.0/23", "91.108.4.0/22", "91.108.8.0/22", "91.108.12.0/22",
    "91.108.16.0/22", "91.108.20.0/22", "91.108.56.0/22", "95.161.64.0/20",
    "149.154.160.0/20", "185.76.151.0/24",
    "2001:67c:4e8::/48", "2001:b28:f23c::/48", "2001:b28:f23d::/48",
    "2001:b28:f23f::/48", "2a0a:f280::/32",
)

# Signal. Its servers run on cloud providers and move, so these are single
# addresses seen in case data, not ranges. Add new ones as they are confirmed.
SIGNAL_CALL_RELAYS = ("13.214.105.6/32",)  # TURN relay: Airtel "Signal dump" sample
SIGNAL_SERVICE = (
    "76.223.92.165/32",  # chat.signal.org
    "13.248.212.111/32",  # chat.signal.org
    "76.223.66.180/32",  # grpc.chat.signal.org (officer's test, Dec 2026)
)

# Cloudflare's call relay service (turn.cloudflare.com / stun.cloudflare.com).
# Signal calls were seen on it in the officer's test calls (Dec 2026), but
# Cloudflare sells the same service to other apps, so the address alone does
# not name the app. GET /ipdr/relay-evidence lists what the number used nearby.
CLOUDFLARE_TURN = (
    "141.101.90.0/24", "162.159.207.0/24",
    "2a06:98c1:3200::/48", "2606:4700:49::/48",
)
# Cloudflare relay addresses that carried Signal call media on the port the
# relay assigned for the call (officer's test: 104.30.136.x-150.x, high ports)
CLOUDFLARE_RELAY_MEDIA = ("104.30.128.0/19",)

# Zangi call relays (officer's test calls, Dec 2026). Exact addresses: the
# hosting companies (AWS Ireland, LeaseWeb) have many other customers.
ZANGI = ("52.215.160.30/32", "95.211.80.243/32", "5.79.84.142/32")

# Snapchat (officer's test, Dec 2026)
SNAPCHAT_CALL_RELAYS = ("13.200.139.224/32",)
# AWS servers the Snapchat app contacted on 443 (login, chat, AI). Each one
# is shared and rotates, so only several of them together count.
SNAPCHAT_SERVICE = (
    "35.154.120.180/32", "13.127.167.120/32", "15.206.232.201/32",
    "3.6.167.101/32", "13.235.198.147/32", "13.235.12.55/32",
    "13.200.106.188/32", "43.204.188.144/32", "43.205.152.43/32",
    "44.202.21.27/32", "3.210.25.111/32", "3.11.7.191/32",
)
# Checked and deliberately NOT used: shared front-ends that every phone
# reaches for many services, so they would tag almost everyone.
#   172.217.26.115 (given as storage.signal.org), 172.217.115.4,
#   172.217.119.4: Google front-ends
#   35.190.43.134, 35.244.195.33, 35.241.16.93: Google Cloud load balancers
#     (reached by 180 / 137 / 24 numbers in one case's tower dumps)
#   3.163.238.4: Amazon CloudFront CDN
# Listed as Snapchat but Telegram's own ranges (covered by TELEGRAM below):
#   91.108.56.152, 91.108.56.181, 91.108.23.100, 149.154.167.41,
#   149.154.175.50, 149.154.175.51

# Apple (FaceTime relays)
APPLE = ("17.0.0.0/8", "2403:300::/32", "2620:149::/32")

# Mobile subscribers of Indian operators. Phones do not run servers, so a
# record whose destination is another phone is direct (peer-to-peer) media,
# i.e. a call connected without a relay.
MOBILE_SUBSCRIBERS = (
    "2401:4900::/32",  # Airtel
    "2409:4000::/22",  # Jio
    "2402:3a80::/32",  # Vi
    "2402:8100::/32",  # Vi
    # Public IPv4 (NAT) addresses of subscribers: the /16 networks seen as
    # the phone's public / translated IP in each operator's own IPDR files
    "106.204.0.0/16", "106.208.0.0/16", "106.209.0.0/16", "106.211.0.0/16",
    "106.219.0.0/16", "106.222.0.0/16", "110.224.0.0/16", "223.184.0.0/16",
    "223.187.0.0/16",  # Airtel
    "157.33.0.0/16", "157.49.0.0/16", "47.15.0.0/16", "49.42.0.0/16",
    "49.36.0.0/16", "49.37.0.0/16", "152.59.0.0/16",  # Jio
    "42.106.0.0/16", "42.107.0.0/16", "42.108.0.0/16", "114.31.0.0/16",
    "1.187.0.0/16", "49.14.0.0/16",  # Vi
)

# ---- Ports -----------------------------------------------------------------

STUN_TURN = ((3478, 3479), (5349, 5350))
# Further Meta call ports, seen on Instagram test calls (Dec 2026)
META_CALL_PORTS = ((3478, 3481), (5349, 5350), (40000, 40010))
TELEGRAM_CALL_PORTS = ((596, 599), (1400, 1400))
FACETIME_PORTS = ((3478, 3497), (16384, 16387), (16393, 16402))
GOOGLE_STUN = ((19302, 19309),)
HIGH_PORTS = ((1024, 65535),)

# ---- Rules, in order: first match wins --------------------------------------

SIGNATURES: List[Signature] = [
    Signature(
        "TELEGRAM_CALL", "Telegram", "CALL", "HIGH",
        networks=TELEGRAM, ports=TELEGRAM_CALL_PORTS,
        evidence="Telegram call reflectors on ports 596-599 / 1400",
    ),
    Signature(
        "META_CALL", "WhatsApp / Instagram / Messenger (Meta)", "CALL", "HIGH",
        networks=META, ipv6_markers=META_MARKERS, ports=META_CALL_PORTS,
        evidence="Meta call server on a call port (3478-3481, 5349-5350, 40000-40010). "
        "WhatsApp, Instagram and Messenger calls use the same servers and cannot be told apart",
    ),
    Signature(
        "META_CALL_8080", "WhatsApp / Instagram / Messenger (Meta)", "CALL", "MEDIUM",
        networks=META, ipv6_markers=META_MARKERS, ports=((8080, 8080),),
        evidence="Meta server on port 8080: seen next to 3479 on Instagram test calls",
    ),
    Signature(
        "SIGNAL_CALL", "Signal", "CALL", "MEDIUM",
        networks=SIGNAL_CALL_RELAYS,
        evidence="Known Signal TURN relay address (any port: TURN also runs over 443)",
    ),
    Signature(
        "CLOUDFLARE_TURN", "Cloudflare relay (app not certain)", "CALL", "MEDIUM",
        networks=CLOUDFLARE_TURN, ports=STUN_TURN + ((80, 80),),
        evidence="Cloudflare call relay (turn/stun.cloudflare.com) on 3478/5349/80. "
        "Signal calls were seen on it in test calls, but other apps use it too",
    ),
    Signature(
        "CLOUDFLARE_MEDIA", "Cloudflare relay (app not certain)", "CALL", "MEDIUM",
        networks=CLOUDFLARE_RELAY_MEDIA, ports=STUN_TURN + HIGH_PORTS,
        evidence="Cloudflare relay address on a call-assigned high port. "
        "Seen in Signal test calls, but other apps use it too",
    ),
    Signature(
        "ZANGI_CALL", "Zangi", "CALL", "MEDIUM",
        networks=ZANGI,
        evidence="Zangi call relay address (test calls)",
    ),
    Signature(
        "SNAPCHAT_CALL", "Snapchat", "CALL", "MEDIUM",
        networks=SNAPCHAT_CALL_RELAYS, ports=STUN_TURN,
        evidence="Snapchat call relay (AWS Mumbai) on STUN/TURN port (test calls)",
    ),
    Signature(
        "FACETIME_CALL", "FaceTime", "CALL", "HIGH",
        networks=APPLE, ports=FACETIME_PORTS,
        evidence="Apple server on FaceTime call ports",
    ),
    Signature(
        "FACETIME_P2P", "FaceTime", "CALL", "MEDIUM",
        networks=MOBILE_SUBSCRIBERS, ports=FACETIME_PORTS,
        evidence="Direct to another phone on FaceTime media ports (16384-16402)",
    ),
    Signature(
        "GOOGLE_CALL", "Google Meet / Duo", "CALL", "MEDIUM",
        ports=GOOGLE_STUN,
        evidence="Google STUN ports 19302-19309",
    ),
    Signature(
        "P2P_CALL", "Unknown app (direct)", "CALL", "MEDIUM",
        networks=MOBILE_SUBSCRIBERS, ports=HIGH_PORTS,
        evidence="Direct to another phone's IP: peer-to-peer call media",
    ),
    Signature(
        "STUN_TURN_OTHER", "Unknown VoIP app", "CALL", "LOW",
        ports=STUN_TURN,
        evidence="STUN/TURN port 3478/3479/5349/5350 to a server not attributed to an app",
    ),
    Signature(
        "WHATSAPP_CHAT", "WhatsApp", "MESSAGING", "HIGH",
        networks=META, ipv6_markers=META_MARKERS, ports=((5222, 5222),),
        evidence="Meta server on port 5222: WhatsApp chat connection",
    ),
    Signature(
        "TELEGRAM_CHAT", "Telegram", "MESSAGING", "HIGH",
        networks=TELEGRAM,
        evidence="Telegram server (not on call ports)",
    ),
    Signature(
        "SIGNAL_CHAT", "Signal", "MESSAGING", "MEDIUM",
        networks=SIGNAL_SERVICE,
        evidence="Signal service address (chat.signal.org, grpc.chat.signal.org)",
    ),
    Signature(
        "SNAPCHAT_IN_USE", "Snapchat", "MESSAGING", "LOW",
        networks=SNAPCHAT_SERVICE, ports=((443, 443),), min_distinct=3,
        evidence="3 or more of the AWS servers the Snapchat app contacts, "
        "from the same number within 10 minutes (each alone is shared)",
    ),
]


# Rules for direct connections: the destination is the other party's phone
DIRECT_RULES = ("P2P_CALL", "FACETIME_P2P")
# Rules for relays that several apps share
RELAY_RULES = ("CLOUDFLARE_TURN", "CLOUDFLARE_MEDIA")


def _validate() -> None:
    ids = [s.id for s in SIGNATURES]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate signature id")
    if not set(DIRECT_RULES + RELAY_RULES) <= set(ids):
        raise ValueError("DIRECT_RULES / RELAY_RULES name an unknown signature")
    for s in SIGNATURES:
        if s.category not in ("CALL", "MESSAGING"):
            raise ValueError(f"{s.id}: bad category {s.category}")
        if s.confidence not in ("HIGH", "MEDIUM", "LOW"):
            raise ValueError(f"{s.id}: bad confidence {s.confidence}")
        for net in s.networks:
            ipaddress.ip_network(net)  # raises on a typo
        for lo, hi in s.ports:
            if not 0 <= lo <= hi <= 65535:
                raise ValueError(f"{s.id}: bad port range {lo}-{hi}")
        for marker in s.ipv6_markers:
            if not all(c in "0123456789abcdef:" for c in marker):
                raise ValueError(f"{s.id}: bad IPv6 marker {marker}")
        if s.min_distinct and not s.networks:
            raise ValueError(f"{s.id}: min_distinct needs a list of networks")


_validate()


# ---- SQL -------------------------------------------------------------------
# Every value below comes from the constants above and is checked by
# _validate(), so it is safe to write into the SQL text.

def _sql_str(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _target_condition(s: Signature, dst: str) -> str:
    targets = []
    if s.networks:
        nets = ", ".join(_sql_str(n) for n in s.networks)
        targets.append(f"arrayExists(n -> isIPAddressInRange({dst}, n), [{nets}])")
    for marker in s.ipv6_markers:
        targets.append(f"position({dst}, {_sql_str(marker)}) > 0")
    return "(" + " OR ".join(targets) + ")" if targets else ""


def _port_condition(s: Signature, port: str) -> str:
    if not s.ports:
        return ""
    return "(" + " OR ".join(
        f"{port} = {lo}" if lo == hi else f"{port} BETWEEN {lo} AND {hi}"
        for lo, hi in s.ports
    ) + ")"


def _distinct_column(s: Signature) -> str:
    return f"distinct_{s.id.lower()}"


def distinct_columns(dst: str, port: str, time: str) -> List[Tuple[str, str]]:
    """(alias, window expression) for each signature with min_distinct: how
    many different addresses of the rule the record's number reached in the
    same 10-minute block. Select them (with these aliases) in the query that
    feeds classification_sql()."""
    columns = []
    for s in SIGNATURES:
        if s.min_distinct:
            match = " AND ".join(c for c in (_target_condition(s, dst), _port_condition(s, port)) if c)
            columns.append((
                _distinct_column(s),
                # if(): isIPAddressInRange throws on an empty address
                f"uniqExactIf({dst}, if({dst} = '', 0, {match})) OVER (PARTITION BY case_id, msisdn, "
                f"toStartOfInterval({time}, INTERVAL 10 MINUTE))",
            ))
    return columns


def _condition(s: Signature, dst: str, port: str) -> str:
    parts = [c for c in (_target_condition(s, dst), _port_condition(s, port)) if c]
    if s.min_distinct:
        parts.append(f"{_distinct_column(s)} >= {s.min_distinct}")
    return " AND ".join(parts) if parts else "1"


def classification_sql(dst: str = "dst", port: str = "dest_port") -> str:
    """ClickHouse expression giving the id of the first matching signature,
    or '' when none matches. dst: the destination address as a String. The
    columns of distinct_columns() must be available under their aliases."""
    branches = []
    for s in SIGNATURES:
        branches.append(_condition(s, dst, port))
        branches.append(_sql_str(s.id))
    return f"if({dst} = '', '', multiIf({', '.join(branches)}, ''))"


def lookup_sql(rule_id: str, field: str) -> str:
    """ClickHouse expression mapping a signature id to its app / category / confidence."""
    ids = ", ".join(_sql_str(s.id) for s in SIGNATURES)
    values = ", ".join(_sql_str(getattr(s, field)) for s in SIGNATURES)
    return f"transform({rule_id}, [{ids}], [{values}], '')"


def as_dicts() -> List[dict]:
    return [
        {
            "id": s.id,
            "app": s.app,
            "category": s.category,
            "confidence": s.confidence,
            "networks": list(s.networks) + [f"IPv6 containing '{m}'" for m in s.ipv6_markers],
            "ports": [f"{lo}" if lo == hi else f"{lo}-{hi}" for lo, hi in s.ports],
            "evidence": s.evidence,
            "min_distinct": s.min_distinct,
        }
        for s in SIGNATURES
    ]
