# Offline map tiles

The **Cell Tower Map** tab draws its base map from this folder. Nothing is fetched from the internet. The frontend's nginx serves the folder at `/tiles/` (see `docker-compose.yml` and `frontend/nginx.conf`).

The tiles are not in git (they are large). Install them on each station once.

If the folder is empty, the map still works: towers, trails and companions are drawn on a plain dark background, and a note at the bottom of the map says the base map is missing.

## Recommended: one street map file

`map_tiles/base.pmtiles` is a vector street map (roads, towns, place names) of all India, built from OpenStreetMap. It is used whenever the file exists; otherwise the map falls back to the PNG tiles below.

On a machine with internet access, get the `pmtiles` tool from the [go-pmtiles releases](https://github.com/protomaps/go-pmtiles/releases), pick a recent build date from <https://maps.protomaps.com/builds/>, and run:

```bash
pmtiles extract https://build.protomaps.com/YYYYMMDD.pmtiles base.pmtiles \
  --bbox=68,6,97.5,37.3 --maxzoom=14
pmtiles verify base.pmtiles
```

This is about 2.6 GB (5.5 GB with `--maxzoom=15`). Always extract the whole country: a smaller box would tell the download server which area you are interested in. Copy the file to `map_tiles/base.pmtiles` on each station and reload the page.

Boundaries are drawn as OpenStreetMap has them and may differ from the official Survey of India boundaries.

## Alternative: PNG tiles

```text
map_tiles/
└── {zoom}/{x}/{y}.png      standard XYZ ("slippy map") raster tiles, 256 × 256
```

Zoom levels: 0–10 is enough to find a city, and 11–16 shows streets around the towers. Size grows about 4× per zoom level. Cover only the circles you work in (e.g. Delhi NCR) at the higher zooms.

### Getting PNG tiles

Prepare them on a machine with internet access, then copy them to the station on approved media.

1. **From a raster `.mbtiles` file.** You can get one from a licensed tile provider, or render your own from an OpenStreetMap extract (e.g. India from Geofabrik) with a tile renderer such as the `openstreetmap-tile-server` Docker image. Then unpack it:
   ```bash
   python3 scripts/mbtiles_to_folder.py india.mbtiles map_tiles
   ```
2. **From an existing `{z}/{x}/{y}.png` folder.** Copy it here as it is.

Do **not** bulk-download from `tile.openstreetmap.org`: its usage policy forbids it.

Tiles in JPEG or another URL layout: rebuild the frontend with `VITE_TILE_URL` (e.g. `/tiles/{z}/{x}/{y}.jpg`) and, if needed, `VITE_TILE_MAX_ZOOM`.

After adding tiles, reload the page. No rebuild is needed, because the folder is mounted into the running container. If the container was created before this mount was added, run `docker compose up -d frontend` once.
