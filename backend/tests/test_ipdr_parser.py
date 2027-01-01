"""IPDR parser (app/api/parse_input_file.py): dates, ports and addresses per operator.

Each file below has the operator's column layout and made-up rows (never real
records: this repository can be public) that show one problem the parser used to have:
  - Jio dates are year first ("2026/07/08"): read as day first they swapped
    day and month whenever the day was 12 or less.
  - Jio / VI IPv6 rows have no Translated Port: the Source Port is the public one.
  - VI gives the PDP (assigned) addresses next to the Source IP the
    connection used: the Source IP is the connection's address.
  - Airtel / Jio have the connection's own time besides the session times.
No database needed: docker compose exec backend_api pytest
"""

import pandas as pd
import pytest

from app.api.parse_input_file import parse_datetime, parse_ipdr_to_dataset

AIRTEL = """BHARTI AIRTEL LTD

HARYANA

Dynamic IPDR OF CELL ID : 404-96-100-1001 from 07-Jul-2026 08:00:00 to 07-Jul-2026 12:00:00

MSISDN_userID,IMEI,IMSI,Downlink_Vol,Uplink_Vol,Event_Start_Time,Session_Start_Time,Session_End_Time,Pre_Post,Roaming_Circle,ICR_Operator_Name,Home_Circle,Source_Public_IPv4,Source_Public_IPv6,Source_Public_Port,Destination_IP4,Destination_IP6,Destination_Port,Source_Private_IPV4,Source_Handset_Port,Duration,Charging_ID,Access_Point_Name,PACO_GW_IP,2g/4g/5g,  CGI Latitude, CGI Longitude, CGI
9876500001,3500000000000011,404100000000001,1000,2000,01-Jun-2026 00:06:06,01-Jun-2026 00:02:02,01-Jun-2026 00:07:09,Pre,DELHI,,DELHI,203.0.113.10,2001:db8:1::10,40001,198.51.100.1,,443,100.64.0.10,40001,307,1000000001,airtelgprs.com,203.0.113.1,5G,28.600100,77.200100,404-10-100-1001
9876500001,3500000000000011,404100000000001,1000,2000,01-Jun-2026 00:06:24,01-Jun-2026 00:02:02,01-Jun-2026 00:07:09,Pre,DELHI,,DELHI,,2001:db8:1::10,40002,,2001:db8:ffff::2,443,,40002,307,1000000001,airtelgprs.com,203.0.113.1,5G,28.600100,77.200100,404-10-100-1001

 This is System generated report, and needs no signature.
"""

JIO = """Name of Person/Organization,Address,Contact No.,Alternate Contact No.,E-mail Address,Landline/MSISDN/MDN/Leased Circuit ID for Internet Access,User Id for internet Access based on authentication,Source IP Address,Source Port,Translated IP Address,Translated Port,Destination IP Address,Destination Port,Static/Dynamic IP Address Allocation,IST Start Time of Public IP address allocation (hh:mm:ss),IST End Time of Public IP address allocation (hh:mm:ss),Start Date of Public IP Address allocation (dd/mm/yyyy),End Date of Public IP address allocation (dd/mm/yyyy),Source MAC-ID Address/Other device Identification number,IMSI,PGW IP address,Access Point Name,First CELL ID,Last CELL ID,TIME1 (dd/MM/yyyy HH:mm:ss),Session Duration (Seconds),Data Volume Up Link,Data Volume Down Link,Roaming Circle Indicator,Roaming Circle,SIM Type
"","","","","",919876500002,919876500002,2001:db8:2::20,40003,"","",2001:db8:ffff::3,443,DYNAMIC,09:30:55,09:45:10,2026/07/08,2026/07/08,350000000000022,405850000000002,2001:db8:fe::1,jionet,4058580000a10,4058580000a20,2026/07/08 09:31:40,14.253,0,0,ROAM,Haryana,""
"","","","","",919876500003,919876500003,10.0.0.30,40004,203.0.113.30,40005,198.51.100.3,443,DYNAMIC,09:01:12,09:31:12,2026/12/05,2026/12/05,350000000000033,405850000000003,2001:db8:fe::2,jionet,4058580000a10,4058580000b20,2026/12/05 09:10:09,6,3000,4000,HOME,Haryana,""
"""

VI = """VIL Call Data Records

CELLID:-404012100500001
Report Type:-DOT Report
From Date:-2026-06-06
From Time:-00:00:00
Till Date:-2026-06-06
Till Time:-23:59:59
AuditId:-100000001_100000002_DOT
Report Date:-2026-07-11 13:36:29

SR.NO.,IMSI,IMEI,MSISDN,MAC ID,Source IP,Source Port,Destination IP,Destination Port,Translated IP,Translated Port,First Cell ID-Name/Location,Session Start date & time,Session End date & time,Duration in sec,Data Volume Uplink,Data Volume Downlink,PGW IP address,Charging ID,Access Point Name,PDP Address IPv4,PDP Address IPv6,CGI-ld,RAT,PDP-type,ESIM,IP_TYPE
1,404010000000004,3500000000000044,9876500004,"",2001:db8:4::40,40006,198.51.100.4,443,"","",404012100500001,06/06/2026 12:31:06,06/06/2026 12:33:15,129,5000,6000,203.0.113.4,1000000004,iphone,10.0.0.40,2001:db8:4::41,404012100500001,4G,IPv4v6,N,DYNAMIC
2,405750000000005,3500000000000055,9876500005,"",10.0.0.50,1050,198.51.100.5,1051,203.0.113.50,1051,404012100500001,06/06/2026 10:39:44,06/06/2026 10:41:05,92,0,1467,203.0.113.5,1000000005,www,10.0.0.50,2001:db8:5::50,404012100500001,2G,IPv4v6,N,DYNAMIC

Note :- This is a System generated Report.
"""


def _parse(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return parse_ipdr_to_dataset(str(path))


def ts(value):
    return pd.Timestamp(value)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("2026/07/08 09:30:55", "2026-07-08 09:30:55"),  # Jio: year first
        ("2025-04-01 06:16:11", "2025-04-01 06:16:11"),  # Jio CDR
        ("2026/12/05", "2026-12-05"),
        ("06/06/2026 12:31:06", "2026-06-06 12:31:06"),  # VI: day first
        ("07/08/2026 10:00:00", "2026-08-07 10:00:00"),
        ("07-Jul-2026 08:08:36", "2026-07-07 08:08:36"),  # Airtel
        ("2026-07-07 13:00:51.000000", "2026-07-07 13:00:51"),
        ("07/08/2026 09:30:55 PM", "2026-08-07 21:30:55"),  # falls through to per-value parsing
    ],
)
def test_parse_datetime(text, expected):
    assert parse_datetime([text])[0] == ts(expected)


def test_parse_datetime_does_not_guess_from_first_row():
    # pandas guessed one layout from the first value: "2026/07/07" is
    # ambiguous, and every later row was then read year-day-month
    got = parse_datetime(["2026/07/07 09:00:00", "2026/07/08 09:00:00", "", None, "garbage"])
    assert list(got[:2]) == [ts("2026-07-07 09:00:00"), ts("2026-07-08 09:00:00")]
    assert got[2:].isna().all()


def test_jio(tmp_path):
    df = _parse(tmp_path, "jio.csv", JIO)
    assert len(df) == 2
    v6, v4 = df.iloc[0], df.iloc[1]

    # Dates: year first, also when the day is 12 or less
    assert v6["session_start"] == ts("2026-07-08 09:30:55")
    assert v6["session_end"] == ts("2026-07-08 09:45:10")
    assert v4["session_start"] == ts("2026-12-05 09:01:12")
    assert v6["event_time"] == ts("2026-07-08 09:31:40")  # TIME1

    # IPv6, no NAT: Source Port; IPv4 behind NAT: Translated Port
    assert v6["public_port"] == 40003
    assert v4["public_port"] == 40005
    assert v6["public_ip_v6"] == "2001:db8:2::20"
    assert v4["public_ip"] == "203.0.113.30"

    assert v6["last_cell_id"] == "4058580000a20"
    assert v6["roaming_circle"] == "Haryana"
    assert v6["apn"] == "jionet"
    assert v6["imei"] == "350000000000022"


def test_vi(tmp_path):
    df = _parse(tmp_path, "vi.csv", VI)
    assert len(df) == 2  # header block and footer skipped
    v6, v4 = df.iloc[0], df.iloc[1]

    # The address the connection used, not the PDP (assigned) addresses
    assert v6["private_ip"] == "2001:db8:4::40"
    assert v6["public_ip_v6"] == "2001:db8:4::40"
    assert v4["private_ip"] == "10.0.0.50"
    assert pd.isna(v4["public_ip_v6"])  # an IPv4 connection
    # PDP addresses are kept, in their own columns
    assert v6["pdp_ipv4"] == "10.0.0.40"
    assert v6["pdp_ipv6"] == "2001:db8:4::41"

    assert v6["public_port"] == 40006  # no Translated Port: Source Port
    assert v4["public_port"] == 1051
    assert v4["public_ip"] == "203.0.113.50"

    assert v6["session_start"] == ts("2026-06-06 12:31:06")
    assert v6["event_time"] == v6["session_start"]  # VI rows are one connection each
    assert v6["network_type"] == "4G"
    assert v6["cell_id"] == "404012100500001"


def test_airtel(tmp_path):
    df = _parse(tmp_path, "airtel.csv", AIRTEL)
    assert len(df) == 2
    row, v6 = df.iloc[0], df.iloc[1]

    assert row["session_start"] == ts("2026-06-01 00:02:02")  # data session
    assert row["event_time"] == ts("2026-06-01 00:06:06")  # this connection
    assert row["public_port"] == 40001
    assert row["private_ip"] == "100.64.0.10"
    assert row["network_type"] == "5G"
    assert row["apn"] == "airtelgprs.com"
    assert row["roaming_circle"] == "DELHI"
    assert float(row["latitude"]) == pytest.approx(28.600100)
    assert v6["dest_ip_v6"] == "2001:db8:ffff::2"
