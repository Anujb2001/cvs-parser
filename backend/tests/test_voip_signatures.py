"""Calling-app signatures (app/core/voip_signatures.py).

The classification runs in ClickHouse, so the cases are evaluated there: the
tests need the clickhouse_db service and are skipped without it. Run inside
the backend container: docker compose exec backend_api pytest
"""

import pytest

from app.core.voip_signatures import SIGNATURES, as_dicts, classification_sql, distinct_columns

# (destination address, destination port, expected signature id or '')
# Most are taken from the sample operator files in sampledata/.
CASES = [
    ("91.108.9.21", 1400, "TELEGRAM_CALL"),  # Telegram reflector
    ("91.108.17.49", 599, "TELEGRAM_CALL"),
    ("91.108.56.187", 443, "TELEGRAM_CHAT"),  # Telegram, not a call port
    ("91.108.56.152", 443, "TELEGRAM_CHAT"),  # listed as Snapchat: Telegram's range
    ("57.144.87.54", 3478, "META_CALL"),  # Meta IPv4 (Vi sample)
    ("2a03:2880:f315:121:face:b00c:0:7260", 3478, "META_CALL"),
    ("2405:200:1630:ff91:face:b00c:3333:a3f", 3478, "META_CALL"),  # Meta cache inside Jio
    ("57.144.147.135", 40003, "META_CALL"),  # Instagram test call
    ("163.70.146.51", 8080, "META_CALL_8080"),  # Instagram test call
    ("2a03:2880:f315:121:face:b00c:0:7260", 5222, "WHATSAPP_CHAT"),
    ("2a03:2880:f315:121:face:b00c:0:7260", 443, ""),  # Meta web traffic: not attributed
    ("13.214.105.6", 5349, "SIGNAL_CALL"),  # Airtel "Signal dump" target
    ("13.214.105.6", 443, "SIGNAL_CALL"),
    ("76.223.92.165", 443, "SIGNAL_CHAT"),
    ("76.223.66.180", 443, "SIGNAL_CHAT"),  # grpc.chat.signal.org
    ("141.101.90.1", 3478, "CLOUDFLARE_TURN"),  # turn.cloudflare.com
    ("141.101.90.1", 80, "CLOUDFLARE_TURN"),
    ("162.159.207.0", 3478, "CLOUDFLARE_TURN"),  # stun.cloudflare.com
    ("2a06:98c1:3200::1", 3478, "CLOUDFLARE_TURN"),
    ("104.30.146.230", 39229, "CLOUDFLARE_MEDIA"),
    ("52.215.160.30", 3478, "ZANGI_CALL"),
    ("95.211.80.243", 57087, "ZANGI_CALL"),
    ("13.200.139.224", 3478, "SNAPCHAT_CALL"),
    ("13.200.139.231", 3478, "STUN_TURN_OTHER"),  # same /24, not confirmed
    ("17.253.1.1", 16393, "FACETIME_CALL"),
    ("2401:4900:a063:30e:1540:5f04:f28d:8487", 16394, "FACETIME_P2P"),  # Vi iPhone sample
    ("2401:4900:81e1:a554:2459:3e95:3187:c8da", 56825, "P2P_CALL"),
    ("2401:4900:81e1:a554:2459:3e95:3187:c8da", 443, ""),  # below the high-port range
    ("157.49.10.121", 44698, "P2P_CALL"),  # Jio subscriber's public IPv4
    ("157.49.10.121", 443, ""),
    ("74.125.250.129", 19305, "GOOGLE_CALL"),
    ("151.101.65.44", 443, ""),
    ("2404:6800:4003:c0f::bc", 5228, ""),  # Google push
    ("172.217.26.115", 443, ""),  # Google front-end: deliberately not Signal
    ("35.190.43.134", 443, ""),  # Google Cloud LB: deliberately not Snapchat
    ("43.204.188.144", 443, ""),  # one Snapchat server alone does not count
    ("", 3478, ""),  # no destination address
]

# One number reaching 3 Snapchat servers within 10 minutes, another only 1
SNAPCHAT_SESSION = [
    ("A", "2026-07-07 09:00:00", "35.154.120.180", 443, "SNAPCHAT_IN_USE"),
    ("A", "2026-07-07 09:03:00", "3.6.167.101", 443, "SNAPCHAT_IN_USE"),
    ("A", "2026-07-07 09:06:00", "13.235.198.147", 443, "SNAPCHAT_IN_USE"),
    ("B", "2026-07-07 09:00:00", "35.154.120.180", 443, ""),
    ("B", "2026-07-07 09:30:00", "3.6.167.101", 443, ""),  # another 10-minute block
    ("B", "2026-07-07 09:31:00", "", 443, ""),  # no destination address: must not fail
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


def _classify(client, rows):
    """rows: (msisdn, time, dst, port) -> signature id, run as in POST /ipdr/analyse."""
    # The row index is passed in: the window functions reorder rows
    values = ", ".join(f"({i}, '{m}', '{t}', '{d}', {p})" for i, (m, t, d, p) in enumerate(rows))
    distinct = "".join(
        f", {expr} AS {alias}" for alias, expr in distinct_columns("dst", "dest_port", "event_time")
    )
    sql = f"""
        SELECT n, {classification_sql('dst', 'dest_port')}
        FROM (
            SELECT *{distinct}
            FROM (
                SELECT 'case' AS case_id, *
                FROM values('n UInt32, msisdn String, event_time DateTime, dst String, dest_port UInt16', {values})
            )
        )
        ORDER BY n
    """
    return [r[1] for r in client.query(sql).result_rows]


def _check(rows, got, expected):
    mismatches = [
        f"{row} -> {g!r}, expected {e!r}" for row, g, e in zip(rows, got, expected) if g != e
    ]
    assert not mismatches, "\n".join(mismatches)


def test_classification(clickhouse):
    # Each case its own number and hour, so no 10-minute rule links them
    rows = [(f"n{i}", f"2026-07-07 {i % 24:02d}:00:00", d, p) for i, (d, p, _) in enumerate(CASES)]
    _check(rows, _classify(clickhouse, rows), [c[2] for c in CASES])


def test_several_servers_within_ten_minutes(clickhouse):
    rows = [r[:4] for r in SNAPCHAT_SESSION]
    _check(rows, _classify(clickhouse, rows), [r[4] for r in SNAPCHAT_SESSION])
