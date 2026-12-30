"""Offline IP owner database (app/core/ip_owner.py).

The file conversion is tested on a small made-up file. The lookups need the
ClickHouse dictionary loaded from ip_data/ and are skipped without it.
"""

import gzip

import pytest

from app.core import ip_owner

SAMPLE = (
    "157.49.0.0\t157.49.255.255\t55836\tIN\tRELIANCEJIO-IN - Reliance Jio Infocomm Limited\n"
    "1.0.1.0\t1.0.3.255\t0\tNone\tNot routed\n"
    "95.211.0.0\t95.211.127.255\t60781\tNL\tLEASEWEB-NL-AMS-01 LeaseWeb Netherlands B.V.\n"
    "5.6.7.0\t5.6.7.255\t64500\tNone\tSOME-NET - Some Network\n"
    "2401:4900::\t2401:4900:ffff:ffff:ffff:ffff:ffff:ffff\t45609\tIN\tBHARTI-MOBILITY-AS-AP\n"
    # A range that is not one CIDR block: 1.2.3.0 - 1.2.4.127 = /24 + /25
    "1.2.3.0\t1.2.4.127\t64501\tAU\tODD-RANGE\n"
)


def test_rows_from_file(tmp_path):
    path = tmp_path / "ip2asn.tsv.gz"
    with gzip.open(path, "wt") as f:
        f.write(SAMPLE)
    rows = list(ip_owner._rows(str(path)))
    by_prefix = {r[0]: r for r in rows}

    # Private ranges come first, as ASN 0
    assert by_prefix["10.0.0.0/8"][1:4] == (0, "Private address (operator internal)", ip_owner.PRIVATE)
    # Known networks get a readable name and a type
    assert by_prefix["157.49.0.0/16"] == ("157.49.0.0/16", 55836, "Reliance Jio", ip_owner.MOBILE, "IN")
    assert by_prefix["2401:4900::/32"][2:4] == ("Bharti Airtel (mobile)", ip_owner.MOBILE)
    assert by_prefix["95.211.0.0/17"][2] == "LeaseWeb"
    # Others keep the registry name; "None" country becomes ''
    assert by_prefix["5.6.7.0/24"][2:] == ("SOME-NET - Some Network", "", "")
    # Not routed: left out. A range is split into CIDR blocks.
    assert not any(r[0].startswith("1.0.") for r in rows)
    assert {"1.2.3.0/24", "1.2.4.0/25"} <= set(by_prefix)


@pytest.fixture(scope="module")
def loaded():
    try:
        if not ip_owner.status()["loaded"]:
            pytest.skip("IP owner database not loaded")
    except Exception as e:  # pragma: no cover - environment dependent
        pytest.skip(f"ClickHouse not reachable: {e}")


@pytest.mark.parametrize(
    "ip, owner, kind",
    [
        ("157.49.10.121", "Reliance Jio", ip_owner.MOBILE),  # Jio subscriber (direct call peer)
        ("2401:4900:81e1:a554:2459:3e95:3187:c8da", "Bharti Airtel (mobile)", ip_owner.MOBILE),
        ("42.107.1.1", "Vodafone Idea (Vi)", ip_owner.MOBILE),
        ("13.200.139.224", "Amazon AWS", ip_owner.CLOUD),
        ("141.101.90.1", "Cloudflare", ip_owner.CDN),
        ("57.144.159.132", "Meta (WhatsApp / Facebook / Instagram)", ip_owner.APP),
        ("::ffff:157.49.1.1", "Reliance Jio", ip_owner.MOBILE),  # IPv4-mapped IPv6
        ("10.172.154.72", "Private address (operator internal)", ip_owner.PRIVATE),
    ],
)
def test_lookup(loaded, ip, owner, kind):
    result = ip_owner.lookup(ip)
    assert (result["owner"], result["kind"]) == (owner, kind)


def test_lookup_rejects_text(loaded):
    assert ip_owner.lookup("not-an-ip") is None
