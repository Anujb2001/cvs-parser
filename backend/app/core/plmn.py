"""Operator from the MCC-MNC at the start of a cell ID (CGI).

Used when a tower file has no provider column (Airtel's own files). India
uses MCC 404 with 2-digit network codes and MCC 405 with 2 or 3-digit ones.
"""

import re

_MNC = {
    "AIRTEL": {
        "404": "02 03 10 16 31 40 45 49 70 90 92 93 94 95 96 97 98",
        "405": "51 52 53 54 55 56",
    },
    "VI": {
        "404": "01 04 05 07 11 12 13 14 15 19 20 22 24 27 30 43 44 46 56 60 78 82 84 86 87 88 89",
        "405": "66 67 70 750 751 752 753 754 755 756 799 845 846 847 848 849 850 851 852 853 908 909 910 911",
    },
    "JIO": {"405": "840 " + " ".join(str(n) for n in range(854, 875))},
    "BSNL": {"404": "34 38 51 53 54 55 57 58 59 62 64 66 71 72 73 74 75 76 77 80 81"},
    "MTNL": {"404": "68 69"},
}
_OPERATORS = {
    mcc + mnc: operator
    for operator, by_mcc in _MNC.items()
    for mcc, mncs in by_mcc.items()
    for mnc in mncs.split()
}


def operator_of_cgi(cgi: str) -> str:
    """'AIRTEL', 'JIO', 'VI', 'BSNL', 'MTNL', or '' when unknown."""
    dashed = re.match(r"^(40[456])-(\d{2,3})-", cgi)
    if dashed:
        return _OPERATORS.get(dashed[1] + dashed[2], "")
    # Without dashes the code length is not marked: try 3 digits first
    return _OPERATORS.get(cgi[:6], "") or _OPERATORS.get(cgi[:5], "")
