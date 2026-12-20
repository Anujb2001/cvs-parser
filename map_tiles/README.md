# Offline map tiles

The **Cell Tower Map** tab draws its base map from this folder. Nothing is fetched from the internet. The frontend's nginx serves the folder at `/tiles/{z}/{x}/{y}.png` (see `docker-compose.yml` and `frontend/nginx.conf`).

The tiles are not in git (they are large). Install them on each station once.

If the folder is empty, the map still works: towers, trails and companions are drawn on a plain dark background, and a note at the bottom of the map says the base map is missing.

## Layout

```text
map_tiles/
└── {zoom}/{x}/{y}.png      standard XYZ ("slippy map") raster tiles, 256 × 256
```

Zoom levels: 0–10 is enough to find a city, and 11–16 shows streets around the towers. Size grows about 4× per zoom level. Cover only the circles you work in (e.g. Delhi NCR) at the higher zooms.

## Getting tiles

Prepare them on a machine with internet access, then copy them to the station on approved media.

1. **From a raster `.mbtiles` file.** You can get one from a licensed tile provider, or render your own from an OpenStreetMap extract (e.g. India from Geofabrik) with a tile renderer such as the `openstreetmap-tile-server` Docker image. Then unpack it:
   ```bash
   python3 scripts/mbtiles_to_folder.py india.mbtiles map_tiles
   ```
2. **From an existing `{z}/{x}/{y}.png` folder.** Copy it here as it is.

Do **not** bulk-download from `tile.openstreetmap.org`: its usage policy forbids it.

Tiles in JPEG or another URL layout: rebuild the frontend with `VITE_TILE_URL` (e.g. `/tiles/{z}/{x}/{y}.jpg`) and, if needed, `VITE_TILE_MAX_ZOOM`.

After adding tiles, reload the page. No rebuild is needed, because the folder is mounted into the running container. If the container was created before this mount was added, run `docker compose up -d frontend` once.
