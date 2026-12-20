#!/usr/bin/env python3
"""Unpack a raster .mbtiles file into map_tiles/{z}/{x}/{y}.png for the offline map.

    python3 scripts/mbtiles_to_folder.py india.mbtiles map_tiles

Standard library only, so it runs on the air-gapped station. MBTiles stores
rows in TMS order (y counted from the south); Leaflet uses XYZ (y from the
north), so y is flipped. Only raster tiles (PNG / JPEG / WebP) work: vector
.mbtiles (PBF) need a different renderer.
"""

import os
import sqlite3
import sys

SIGNATURES = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg", b"RIFF": "webp"}


def main(src: str, dest: str) -> None:
    db = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    meta = dict(db.execute("SELECT name, value FROM metadata").fetchall())
    fmt = meta.get("format", "png")
    if fmt == "pbf":
        sys.exit("This is a vector .mbtiles (format=pbf). Use a raster one (png/jpg).")
    print(f"{src}: {meta.get('name', '?')}, format {fmt}, zoom {meta.get('minzoom')}–{meta.get('maxzoom')}")

    written = 0
    for z, x, tms_y, data in db.execute("SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles"):
        ext = next((e for sig, e in SIGNATURES.items() if data.startswith(sig)), fmt)
        if ext != "png":
            sys.exit(f"Tiles are {ext}: rebuild the frontend with VITE_TILE_URL=/tiles/{{z}}/{{x}}/{{y}}.{ext}")
        y = (1 << z) - 1 - tms_y
        folder = os.path.join(dest, str(z), str(x))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{y}.png"), "wb") as f:
            f.write(data)
        written += 1
        if written % 10000 == 0:
            print(f"  {written:,} tiles…")
    print(f"Done: {written:,} tiles in {dest}/")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
