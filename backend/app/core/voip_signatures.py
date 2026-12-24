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
SIGNAL_SERVICE = ("76.223.92.165/32", "13.248.212.111/32")  # chat.signal.org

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
)

# ---- Ports -----------------------------------------------------------------

STUN_TURN = ((3478, 3479), (5349, 5350))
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
        "WHATSAPP_CALL", "WhatsApp", "CALL", "HIGH",
        networks=META, ipv6_markers=META_MARKERS, ports=STUN_TURN,
        evidence="Meta server on STUN/TURN port: WhatsApp call set-up/relay "
        "(Messenger and Instagram calls use the same servers)",
    ),
    Signature(
        "SIGNAL_CALL", "Signal", "CALL", "MEDIUM",
        networks=SIGNAL_CALL_RELAYS,
        evidence="Known Signal TURN relay address (any port: TURN also runs over 443)",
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
        evidence="Signal service address (chat.signal.org)",
    ),
]


def _validate() -> None:
    ids = [s.id for s in SIGNATURES]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate signature id")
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


_validate()


# ---- SQL -------------------------------------------------------------------
# Every value below comes from the constants above and is checked by
# _validate(), so it is safe to write into the SQL text.

def _sql_str(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _condition(s: Signature, dst: str, port: str) -> str:
    parts = []
    targets = []
    if s.networks:
        nets = ", ".join(_sql_str(n) for n in s.networks)
        targets.append(f"arrayExists(n -> isIPAddressInRange({dst}, n), [{nets}])")
    for marker in s.ipv6_markers:
        targets.append(f"position({dst}, {_sql_str(marker)}) > 0")
    if targets:
        parts.append("(" + " OR ".join(targets) + ")")
    if s.ports:
        parts.append(
            "(" + " OR ".join(
                f"{port} = {lo}" if lo == hi else f"{port} BETWEEN {lo} AND {hi}"
                for lo, hi in s.ports
            ) + ")"
        )
    return " AND ".join(parts) if parts else "1"


def classification_sql(dst: str = "dst", port: str = "dest_port") -> str:
    """ClickHouse expression giving the id of the first matching signature,
    or '' when none matches. dst: the destination address as a String."""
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
        }
        for s in SIGNATURES
    ]
