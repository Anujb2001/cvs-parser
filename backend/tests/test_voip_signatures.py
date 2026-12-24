"""Calling-app signatures (app/core/voip_signatures.py).

The classification runs in ClickHouse, so the cases are evaluated there: the
tests need the clickhouse_db service and are skipped without it. Run inside
the backend container: docker compose exec backend_api pytest
"""

import pytest

from app.core.voip_signatures import SIGNATURES, as_dicts, classification_sql

# (destination address, destination port, expected signature id or '')
# Most are taken from the sample operator files in sampledata/.
CASES = [
    ("91.108.9.21", 1400, "TELEGRAM_CALL"),  # Telegram reflector
    ("91.108.17.49", 599, "TELEGRAM_CALL"),
    ("91.108.56.187", 443, "TELEGRAM_CHAT"),  # Telegram, not a call port
    ("57.144.87.54", 3478, "WHATSAPP_CALL"),  # Meta IPv4 (Vi sample)
    ("2a03:2880:f315:121:face:b00c:0:7260", 3478, "WHATSAPP_CALL"),
    ("2405:200:1630:ff91:face:b00c:3333:a3f", 3478, "WHATSAPP_CALL"),  # Meta cache inside Jio
    ("2a03:2880:f315:121:face:b00c:0:7260", 5222, "WHATSAPP_CHAT"),
    ("2a03:2880:f315:121:face:b00c:0:7260", 443, ""),  # Meta web traffic: not attributed
    ("13.214.105.6", 5349, "SIGNAL_CALL"),  # Airtel "Signal dump" target
    ("13.214.105.6", 443, "SIGNAL_CALL"),
    ("76.223.92.165", 443, "SIGNAL_CHAT"),
    ("17.253.1.1", 16393, "FACETIME_CALL"),
    ("2401:4900:a063:30e:1540:5f04:f28d:8487", 16394, "FACETIME_P2P"),  # Vi iPhone sample
    ("2401:4900:81e1:a554:2459:3e95:3187:c8da", 56825, "P2P_CALL"),
    ("2401:4900:81e1:a554:2459:3e95:3187:c8da", 443, ""),  # below the high-port range
    ("74.125.250.129", 19305, "GOOGLE_CALL"),
    ("141.101.90.1", 3478, "STUN_TURN_OTHER"),  # Cloudflare TURN: app unknown
    ("151.101.65.44", 443, ""),
    ("2404:6800:4003:c0f::bc", 5228, ""),  # Google push
    ("", 3478, ""),  # no destination address
]


def test_signature_ids_unique_and_described():
    ids = [s.id for s in SIGNATURES]
    assert len(ids) == len(set(ids))
    assert all(d["evidence"] for d in as_dicts())


@pytest.fixture(scope="module")
def clickhouse():
    try:
        from app.core.database import get_clickhouse_client

        client = get_clickhouse_client()
        client.query("SELECT 1")
        return client
    except Exception as e:  # pragma: no cover - environment dependent
        pytest.skip(f"ClickHouse not reachable: {e}")


def test_classification(clickhouse):
    values = ", ".join(f"('{dst}', {port})" for dst, port, _ in CASES)
    rows = clickhouse.query(
        f"SELECT dst, dest_port, {classification_sql('dst', 'dest_port')} "
        f"FROM values('dst String, dest_port UInt16', {values})"
    ).result_rows
    got = [r[2] for r in rows]
    expected = [c[2] for c in CASES]
    mismatches = [
        f"{dst}:{port} -> {g!r}, expected {e!r}"
        for (dst, port, _), g, e in zip(CASES, got, expected)
        if g != e
    ]
    assert not mismatches, "\n".join(mismatches)
