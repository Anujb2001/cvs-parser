# Offline IP owner database

The IPDR analysis shows **who owns each destination IP**: a mobile operator (Jio, Airtel, Vi), an ISP, a cloud or hosting company (Amazon AWS, Google Cloud, LeaseWeb), a CDN (Cloudflare, Akamai) or an app company (Meta, Telegram, Apple). For a direct phone-to-phone call, that tells you which operator to ask for the subscriber.

Nothing is looked up on the internet. The data is a file in this folder, loaded into ClickHouse when the backend starts. The backend mounts the folder read-only at `/app/ip_data` (see `docker-compose.yml`). The file is not in git, so install it on each station once.

## The file

`ip2asn-combined.tsv.gz` from **IPtoASN** (https://iptoasn.com). It is public domain (PDDL v1.0) and about 11 MB. It lists every routed IPv4 and IPv6 range with the number (ASN), country and name of the network that announces it.

## Installing or updating

1. On a machine with internet access, download https://iptoasn.com/data/ip2asn-combined.tsv.gz.
2. Copy it to the station on approved media, into this folder, keeping the name `ip2asn-combined.tsv.gz`.
3. Restart the backend: `docker compose restart backend_api`.

The backend notices the new file (by size and date) and loads it in the background in about a minute. Until then, and if the file is missing, the owner columns are empty and the IPDR Apps tab says so. The tab shows which file is loaded and when.

Ownership changes slowly; updating every few months is enough. Readable names for the networks most common in Indian IPDR (e.g. "Reliance Jio" for AS55836) are in `KNOWN_ASNS` in `backend/app/core/ip_owner.py`. Other networks show their registry name.

## Limits

- **The owner is the network, not the end customer.** An Amazon address belongs to whichever AWS customer rents it (an app's relay, a website, anything), so "Amazon AWS" alone does not name the app.
- **Mobile operator ranges identify the operator, not the subscriber.** The operator needs the IP, port and exact time to say which subscriber used the address.
